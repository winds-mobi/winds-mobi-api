import asyncio
import logging
import math
from datetime import datetime
from typing import Annotated

import numpy as np
import pymongo
from aiocache import cached
from fastapi import APIRouter, Depends, Header, HTTPException, Path, Query
from fastapi.responses import ORJSONResponse
from motor.motor_asyncio import AsyncIOMotorDatabase
from scipy.stats import linregress
from stop_words import StopWordError, get_stop_words

from winds_mobi_api import diacritics
from winds_mobi_api.database import mongodb
from winds_mobi_api.language import negotiate_language
from winds_mobi_api.models import (
    Measure,
    MeasureKey,
    Station,
    StationKey,
    StationsHistoric,
    Status,
    measure_key_defaults,
    station_key_defaults,
)
from winds_mobi_api.mongo_utils import generate_box_geometry
from winds_mobi_api.settings import settings

log = logging.getLogger(__name__)
router = APIRouter()


@cached(ttl=10 * 60)
async def get_collection_names(mongodb):
    return await mongodb.list_collection_names()


@cached(ttl=10 * 60)
async def get_save_clusters(mongodb):
    return await mongodb.stations_clusters.find_one("save_clusters")


def response(data):
    if settings.response_schema_validation:
        return data
    else:
        return ORJSONResponse(data, 200)


def check_latitude_longitude(latitude: float, longitude: float):
    if not -90 <= latitude <= 90:
        message = f"latitude is out of bounds (>=-90,<=90), latitude: {latitude}"
        log.warning(message)
        raise HTTPException(status_code=400, detail=message)
    if not -180 <= longitude <= 180:
        message = f"longitude is out of bounds (>=-180,<=180), longitude: {longitude}"
        log.warning(message)
        raise HTTPException(status_code=400, detail=message)


error_detail_doc = {"application/json": {"schema": {"type": "object", "properties": {"detail": {"type": "string"}}}}}


MAX_HISTORIC_DURATION = 7 * 24 * 3600
# One calendar day (25 hours when daylight saving ends) plus an hour before it.
MAX_HISTORIC_MAP_DURATION = 26 * 3600
MAX_HISTORIC_STATIONS = 1000
MIN_HISTORIC_INTERVAL = 60
# Only what a map arrow needs: direction, average and max wind.
HISTORIC_MAP_KEYS = ["w-dir", "w-avg", "w-max"]
# Aggregations run at once for one request, so a request for 1000 stations doesn't take every connection of the
# MongoDB pool (100 by default) and leaves room for the other requests.
HISTORIC_MAP_CONCURRENCY = 20


def historic_window(now: float, before: int | None, duration: int, interval: int) -> tuple[float, float, int, int]:
    """The measures to read, [start_time, end_time], and the steps they fall into: `count` steps from step `first`.

    The window ends at `before` (at most now) and starts `duration` earlier, but never more than 7 days ago. Step `n`
    holds the measures in ((n - 1) * interval, n * interval], so steps end on multiples of `interval`.
    """
    end_time = min(before, now) if before is not None else now
    start_time = max(end_time - duration, now - MAX_HISTORIC_DURATION)
    first = math.ceil(start_time / interval)
    count = max(0, math.ceil(end_time / interval) - first + 1)
    return start_time, end_time, first, count


def historic_value(value) -> int | None:
    # Rounded to an integer; null where there is no number (missing, or NaN/infinity, which JSON can't carry).
    if isinstance(value, int | float) and math.isfinite(value):
        return round(value)
    return None


# Declared before "/stations/{station_id}/" so that "historic" isn't read as a station id.
@router.get(
    "/stations/historic/",
    status_code=200,
    response_model=StationsHistoric,
    summary="Get the wind history of several stations at once, compactly",
    response_class=ORJSONResponse,
    description="""
For replaying the map one day at a time: the wind of every given station over the `duration` seconds before `before`
(default: now), as one value per `interval` seconds. `duration` is at most 26 hours: a calendar day (25 hours when
daylight saving ends) plus an hour before it. Measures older than 7 days are never returned: a window reaching further
back is cut there, as is one reaching past now.

Compact, column-wise: all stations share one time axis, so no timestamps are sent. For each station, one array per
key in `keys` (`w-dir` [°], `w-avg` and `w-max` [km/h, rounded]); value `i` is the station's last measure in the
interval ending at `start + i * interval`, or `null` if it had none then. `start` and `interval` are unix
timestamps/seconds; intervals end on multiples of `interval`. IDs that aren't a station with measures are left out.

Example:

- Le Suchet and Chasseral, last 3 hours, every 10 minutes:
[stations/historic/?ids=holfuy-1636&ids=holfuy-1293&duration=10800&interval=600](stations/historic/?ids=holfuy-1636&ids=holfuy-1293&duration=10800&interval=600)
""",  # noqa: E501
    responses={400: {"description": "Bad request", "content": {**error_detail_doc}}},
)
async def get_stations_historic(
    mongodb: Annotated[AsyncIOMotorDatabase, Depends(mongodb)],
    ids: list[str] = Query(..., description=f"Station IDs (max={MAX_HISTORIC_STATIONS})"),
    duration: int = Query(3600, description="Historic duration before `before` [seconds] (max=26 hours)"),
    before: int | None = Query(None, description="End of the window [unix timestamp], default: now"),
    interval: int = Query(600, description=f"One value per interval [seconds] (min={MIN_HISTORIC_INTERVAL})"),
):
    unique_ids = list(dict.fromkeys(ids))
    if len(unique_ids) > MAX_HISTORIC_STATIONS:
        raise HTTPException(status_code=400, detail=f"More than {MAX_HISTORIC_STATIONS} ids")
    if not 0 < duration <= MAX_HISTORIC_MAP_DURATION:
        raise HTTPException(status_code=400, detail="Duration must be > 0 and <= 26 hours")
    if interval < MIN_HISTORIC_INTERVAL:
        raise HTTPException(status_code=400, detail=f"Interval must be >= {MIN_HISTORIC_INTERVAL}")

    start_time, end_time, first, count = historic_window(datetime.now().timestamp(), before, duration, interval)

    # Only real stations with a collection of measures: an id must not reach any other collection.
    collection_names = set(await get_collection_names(mongodb=mongodb, aiocache_wait_for_write=False))
    known = {station["_id"] async for station in mongodb.stations.find({"_id": {"$in": unique_ids}}, {"_id": 1})}
    station_ids = [station_id for station_id in unique_ids if station_id in known and station_id in collection_names]

    pipeline = [
        {"$match": {"_id": {"$gte": start_time, "$lte": end_time}}},
        {"$sort": {"_id": 1}},
        {"$group": {"_id": {"$ceil": {"$divide": ["$_id", interval]}}, **{
            key: {"$last": f"${key}"} for key in HISTORIC_MAP_KEYS
        }}},
    ]  # fmt: skip
    semaphore = asyncio.Semaphore(HISTORIC_MAP_CONCURRENCY)

    async def station_historic(station_id: str):
        columns: list[list[int | None]] = [[None] * count for _ in HISTORIC_MAP_KEYS]
        if count:
            async with semaphore:
                async for measure in mongodb[station_id].aggregate(pipeline):
                    index = int(measure["_id"]) - first
                    if 0 <= index < count:
                        for column, key in zip(columns, HISTORIC_MAP_KEYS, strict=True):
                            column[index] = historic_value(measure.get(key))
        return station_id, columns

    # One collection per station: one query each, run concurrently.
    stations = await asyncio.gather(*(station_historic(station_id) for station_id in station_ids))
    return response(
        {"start": first * interval, "interval": interval, "keys": HISTORIC_MAP_KEYS, "stations": dict(stations)}
    )


@router.get(
    "/stations/{station_id}/",
    status_code=200,
    response_model=Station,
    summary="Get a station",
    response_class=ORJSONResponse,
    description="""
Example:
- Le Suchet: [stations/holfuy-1636](stations/holfuy-1636)
""",  # noqa: E501
    responses={404: {"description": "Station not found", "content": {**error_detail_doc}}},
)
async def get_station(
    mongodb: Annotated[AsyncIOMotorDatabase, Depends(mongodb)],
    station_id: str = Path(..., description="The station ID to request"),
    keys: list[StationKey] = Query(station_key_defaults, description="List of keys to return"),
):
    projection_dict = {}
    for key in keys:
        projection_dict[key.value] = 1
    # last._id should be always returned
    projection_dict["last._id"] = 1

    station = await mongodb.stations.find_one({"_id": station_id}, projection_dict)
    if not station:
        raise HTTPException(status_code=404, detail=f"No station with id '{station_id}'")
    return response(station)


@router.get(
    "/stations/",
    status_code=200,
    response_model=list[Station],
    summary="Search for stations",
    response_class=ORJSONResponse,
    description="""
Examples:
- Get 5 stations from holfuy.com: [stations/?limit=5&provider=holfuy](stations/?limit=5&provider=holfuy)
- Search (ignore accents): [stations/?search=dole](stations/?search=dole)
- Search for 3 stations around Yverdon: [stations/?near-lat=46.78&near-lon=6.63&limit=3](stations/?near-lat=46.78&near-lon=6.63&limit=3)
- Search 20 km around Yverdon: [stations/?near-lat=46.78&near-lon=6.63&near-distance=20000](stations/?near-lat=46.78&near-lon=6.63&near-distance=20000)
- Return holfuy-1636 and holfuy-1293: [stations/?ids=holfuy-1636&ids=holfuy-1293](stations/?ids=holfuy-1636&ids=holfuy-1293)
- Search for 3 working mountain stations that have measures more recent than 1 hour: [stations/?status=green&limit=3&is-peak=true&last-measure=3600](stations/?status=green&limit=3&is-peak=true&last-measure=3600)
""",  # noqa: E501
    responses={
        400: {"description": "Bad request", "content": {**error_detail_doc}},
        404: {"description": "Station not found", "content": {**error_detail_doc}},
    },
)
async def find_stations(
    mongodb: Annotated[AsyncIOMotorDatabase, Depends(mongodb)],
    request_limit: int = Query(20, alias="limit", description="Nb stations to return (max=500)"),
    keys: list[StationKey] = Query(station_key_defaults, description="List of keys to return"),
    provider: str = Query(None, description="Returns only stations of the given provider id. Limit is not enforced"),
    search: str = Query(None, description="String to search (ignoring accent)"),
    search_language: str = Query(
        None, alias="search-language", description="Language of the search. Default to request language or 'en'"
    ),
    near_latitude: float = Query(None, alias="near-lat", description="Geo search near: latitude ie 46.78"),
    near_longitude: float = Query(None, alias="near-lon", description="Geo search near: longitude ie 6.63"),
    near_distance: int = Query(
        None, alias="near-distance", description="Geo search near: distance from lat,lon [meters]"
    ),
    within_pt1_latitude: float = Query(
        None, alias="within-pt1-lat", description="Geo search within rectangle: pt1 latitude"
    ),
    within_pt1_longitude: float = Query(
        None, alias="within-pt1-lon", description="Geo search within rectangle: pt1 longitude"
    ),
    within_pt2_latitude: float = Query(
        None, alias="within-pt2-lat", description="Geo search within rectangle: pt2 latitude"
    ),
    within_pt2_longitude: float = Query(
        None, alias="within-pt2-lon", description="Geo search within rectangle: pt2 longitude"
    ),
    is_peak: bool = Query(
        None, alias="is-peak", description="Return only the stations that are located on top of a peak"
    ),
    status: Status = Query(
        None, description="Return only the stations with the given status: 'green', 'orange' or 'red'"
    ),
    last_measure: int | datetime = Query(
        None,
        alias="last-measure",
        description="Return only the stations with a measure more recent that {last-measure}. "
        "Can be a duration in seconds or a absolute datetime, for example: 2019-08-16 15:30",
    ),
    is_highest_duplicates_rating: bool = Query(
        None,
        alias="is-highest-duplicates-rating",
        description="Return only stations with the highest duplicates rating (filter stations at the same place)",
    ),
    ids: list[str] = Query(None, description="Returns stations by ids"),
    accept_language: str = Header(None),
):
    limit = request_limit if 1 <= request_limit <= 500 else 500
    use_limit = True

    projection_dict = {}
    for key in keys:
        projection_dict[key.value] = 1
    # last._id should be always returned
    projection_dict["last._id"] = 1

    now = datetime.now().timestamp()
    query = {"status": {"$ne": "hidden"}, "last._id": {"$gt": now - 30 * 24 * 3600}}

    if provider:
        use_limit = False
        query["pv-code"] = provider

    if search:
        use_limit = True
        if not search_language:
            search_language = negotiate_language(accept_language, default="en")
        try:
            stop_words = get_stop_words(search_language)
        except StopWordError:
            stop_words = get_stop_words("en")

        or_queries = []
        for word in search.split():
            if word not in stop_words:
                regexp_query = diacritics.create_regexp(diacritics.normalize(word))
                or_queries.append({"name": {"$regex": regexp_query, "$options": "i"}})
                or_queries.append({"short": {"$regex": regexp_query, "$options": "i"}})

        if or_queries:
            query["$or"] = or_queries

    if is_peak is not None:
        query["peak"] = {"$eq": is_peak}

    if status is not None:
        query["status"] = {"$eq": status}

    if last_measure is not None:
        timestamp = None
        if isinstance(last_measure, int):
            timestamp = now - last_measure
        elif isinstance(last_measure, datetime):
            timestamp = last_measure.timestamp()
        if timestamp:
            query["last._id"] = {"$gte": int(timestamp)}

    if is_highest_duplicates_rating:
        # Return stations with "duplicates.is_highest_rating" that exists and is True
        # https://www.mongodb.com/docs/v4.4/tutorial/query-for-null-fields/#non-equality-filter
        query["duplicates.is_highest_rating"] = {"$ne": False}

    if near_latitude and near_longitude:
        check_latitude_longitude(near_latitude, near_longitude)
        if near_distance:
            query["loc"] = {
                "$near": {
                    "$geometry": {"type": "Point", "coordinates": [near_longitude, near_latitude]},
                    "$maxDistance": near_distance,
                }
            }
        else:
            query["loc"] = {"$near": {"$geometry": {"type": "Point", "coordinates": [near_longitude, near_latitude]}}}
        # $near results are already sorted: return now
        cursor = mongodb.stations.find(query, projection_dict).limit(limit)
        return response(await cursor.to_list(None))

    if (
        within_pt1_latitude is not None
        and within_pt1_longitude is not None
        and within_pt2_latitude is not None
        and within_pt2_longitude is not None
    ):
        check_latitude_longitude(within_pt1_latitude, within_pt1_longitude)
        check_latitude_longitude(within_pt2_latitude, within_pt2_longitude)
        if within_pt1_latitude == within_pt2_latitude and within_pt1_longitude == within_pt2_longitude:
            # Empty box
            return response([])

        query["loc"] = {
            "$geoWithin": {
                "$geometry": generate_box_geometry(
                    (within_pt2_longitude, within_pt2_latitude), (within_pt1_longitude, within_pt1_latitude)
                )
            }
        }

        def get_cluster_query(cluster: int):
            return {**query, "clusters": {"$elemMatch": {"$lte": cluster}}}

        cluster = None
        save_cluster = await get_save_clusters(mongodb)
        if save_cluster:
            cluster_min = save_cluster["min"]
            cluster_max = save_cluster["max"]
            x = [x for x in np.linspace(cluster_min, cluster_max, 3)]
            y = [await mongodb.stations.count_documents(get_cluster_query(int(cluster))) for cluster in x]
            result = linregress(x, y)
            cluster_value = (limit - result.intercept) / result.slope
            cluster_value = max(cluster_value, cluster_min)
            cluster = int(cluster_value) if cluster_value <= cluster_max else None

        if cluster:
            cursor = mongodb.stations.find(get_cluster_query(cluster), projection_dict)
        else:
            cursor = mongodb.stations.find(query, projection_dict)
        stations = await cursor.to_list(None)
        return response(stations)

    if ids:
        query["_id"] = {"$in": ids}
        cursor = mongodb.stations.find(query, projection_dict)
        stations = await cursor.to_list(None)
        stations.sort(key=lambda station: ids.index(station["_id"]))
        return response(stations)

    cursor = mongodb.stations.find(query, projection_dict).sort("short", pymongo.ASCENDING)
    if use_limit:
        cursor.limit(limit)
    elif request_limit >= 1:
        cursor.limit(request_limit)
    return response(await cursor.to_list(None))


@router.get(
    "/stations/{station_id}/historic/",
    status_code=200,
    response_model=list[Measure],
    summary="Get historic data for a station since a duration",
    response_class=ORJSONResponse,
    description="""
Example:

- Historic Le Suchet (1 hour): [stations/holfuy-1636/historic/?duration=3600](stations/holfuy-1636/historic/?duration=3600)
""",  # noqa: E501
    responses={
        400: {"description": "Bad request", "content": {**error_detail_doc}},
        404: {"description": "Station not found", "content": {**error_detail_doc}},
    },
)
async def get_station_historic(
    mongodb: Annotated[AsyncIOMotorDatabase, Depends(mongodb)],
    station_id: str = Path(..., description="The station ID to request"),
    duration: int = Query(3600, description="Historic duration"),
    keys: list[MeasureKey] = Query(measure_key_defaults, description="List of keys to return"),
):
    projection_dict = {}
    for key in keys:
        projection_dict[key.value] = 1

    if duration > 7 * 24 * 3600:
        raise HTTPException(status_code=400, detail="Duration > 7 days")

    station = await mongodb.stations.find_one({"_id": station_id})
    if not station:
        raise HTTPException(status_code=404, detail=f"No station with id '{station_id}'")

    if "last" not in station or station_id not in await get_collection_names(
        mongodb=mongodb, aiocache_wait_for_write=False
    ):
        raise HTTPException(status_code=404, detail=f"No historic data for station id '{station_id}'")
    last_time = station["last"]["_id"]
    start_time = last_time - duration
    cursor = mongodb[station_id].find({"_id": {"$gte": start_time}}, projection_dict, sort=(("_id", -1),))
    return response(await cursor.to_list(None))

"""Fill a local MongoDB with a slice of real winds.mobi data, for running the API locally.

Copies the stations in a bounding box and their recent measures from the public API
(https://winds.mobi/api/2.3) into the same layout winds-mobi-providers writes: a `stations` collection plus one
collection of measures per station. The target database is dropped first, so point it at a database of its own.

    uv run python scripts/seed_local_db.py --mongodb-url mongodb://localhost:8011/winds_timeline

Then compute the map clusters with winds-mobi-providers' own job (the map query needs them):

    cd ../winds-mobi-providers
    MONGODB_URL=mongodb://localhost:8011/winds_timeline uv run python -m admin_jobs.save_clusters --min 200 --num 60

This makes one request per station (several hundred), a few at a time: run it once, not in a loop.
"""

import argparse
import json
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import pymongo
from pymongo import MongoClient

API = "https://winds.mobi/api/2.3"
USER_AGENT = "winds-mobi-api local seed script"
STATION_KEYS = [
    "pv-id", "pv-code", "pv-name", "short", "name", "alt", "peak", "status", "tz", "loc", "url",
    "last._id", "last.w-dir", "last.w-avg", "last.w-max", "last.temp", "last.hum", "last.rain", "last.pres",
]  # fmt: skip


def get(path: str, params: list[tuple[str, str]]):
    url = f"{API}{path}?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def frange(start: float, stop: float, step: float):
    while start < stop:
        yield start, min(start + step, stop)
        start += step


def stations_in_box(west: float, south: float, east: float, north: float) -> dict[str, dict]:
    # The API thins a large box out to cluster representatives, so ask tile by tile to get every station.
    stations = {}
    for lon1, lon2 in frange(west, east, 1.0):
        for lat1, lat2 in frange(south, north, 0.5):
            params = [
                ("within-pt1-lat", str(lat2)),
                ("within-pt1-lon", str(lon2)),
                ("within-pt2-lat", str(lat1)),
                ("within-pt2-lon", str(lon1)),
                ("limit", "500"),
                ("is-highest-duplicates-rating", "true"),
            ] + [("keys", key) for key in STATION_KEYS]
            for station in get("/stations/", params):
                stations[station["_id"]] = station
    return stations


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mongodb-url", required=True, help="Target database, dropped first")
    parser.add_argument("--box", default="5.8,45.7,10.6,47.9", help="west,south,east,north (default: Switzerland)")
    parser.add_argument("--hours", type=int, default=48, help="Hours of measures per station (max 168)")
    args = parser.parse_args()

    west, south, east, north = (float(value) for value in args.box.split(","))
    database = MongoClient(args.mongodb_url).get_database()

    stations = stations_in_box(west, south, east, north)
    print(f"{len(stations)} stations")

    def historic(station_id: str):
        return station_id, get(f"/stations/{station_id}/historic/", [("duration", str(args.hours * 3600))])

    with ThreadPoolExecutor(max_workers=6) as pool:
        measures = dict(pool.map(historic, stations))
    print(f"{sum(len(rows) for rows in measures.values())} measures")

    database.client.drop_database(database.name)
    database.stations.insert_many(list(stations.values()))
    database.stations.create_index([("loc", pymongo.GEOSPHERE)])
    for station_id, rows in measures.items():
        if rows:
            database[station_id].insert_many(rows)
    print(f"Seeded {database.name}")


if __name__ == "__main__":
    main()

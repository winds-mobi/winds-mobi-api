"""`/stations/historic/`: the window and value helpers, the request checks, and (with a MongoDB) the data itself.

The tests that read data need a MongoDB they may write to, given as TEST_MONGODB_URL, e.g.
`docker run --rm -p 27017:27017 mongo:4.4` and `TEST_MONGODB_URL=mongodb://localhost:27017/winds-tests uv run pytest`.
Without it, they are skipped. CI runs them against the same MongoDB version as production.
"""

import math
import os
import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import MongoClient

from winds_mobi_api import views
from winds_mobi_api.database import mongodb

TEST_MONGODB_URL = os.environ.get("TEST_MONGODB_URL")
INTERVAL = 600


def make_client(mongodb_url: str) -> TestClient:
    app = FastAPI()
    app.include_router(views.router)
    # A client per request: Motor binds to the event loop it first runs in, and TestClient runs each request in its own.
    app.dependency_overrides[mongodb] = lambda: AsyncIOMotorClient(mongodb_url).get_database()
    return TestClient(app)


# Without a MongoDB: requests that are refused before reading anything.
offline = make_client("mongodb://localhost:1/never-connected")


class TestHistoricWindow:
    def test_ends_at_before_and_starts_duration_earlier(self):
        start_time, end_time, first, count = views.historic_window(
            now=1_000_000_000, before=999_996_000, duration=3600, interval=600
        )
        assert (start_time, end_time) == (999_992_400, 999_996_000)
        # Steps end on multiples of the interval: the first step ends at the window's start.
        assert first * 600 == 999_992_400
        assert count == 7

    def test_never_reaches_past_now(self):
        _, end_time, _, _ = views.historic_window(now=1_000_000_000, before=1_000_090_000, duration=3600, interval=600)
        assert end_time == 1_000_000_000

    def test_defaults_to_now(self):
        _, end_time, _, _ = views.historic_window(now=1_000_000_000, before=None, duration=3600, interval=600)
        assert end_time == 1_000_000_000

    def test_never_reaches_further_back_than_7_days(self):
        now = 1_000_000_000
        start_time, _, _, _ = views.historic_window(
            now=now, before=now - 7 * 24 * 3600 + 1800, duration=3600, interval=600
        )
        assert start_time == now - 7 * 24 * 3600

    def test_is_empty_entirely_before_the_7_days(self):
        now = 1_000_000_000
        *_, count = views.historic_window(now=now, before=now - 8 * 24 * 3600, duration=3600, interval=600)
        assert count == 0

    def test_a_window_not_on_step_boundaries_covers_every_measure(self):
        start_time, end_time, first, count = views.historic_window(
            now=1_000_000_000, before=999_996_100, duration=1000, interval=600
        )
        # The last step ends at or after the window's end, the first one at or after its start.
        assert (first + count - 1) * 600 >= end_time > (first + count - 2) * 600
        assert first * 600 >= start_time > (first - 1) * 600


class TestHistoricValue:
    @pytest.mark.parametrize(
        ("value", "expected"),
        [(12.4, 12), (12.6, 13), (0, 0), (359.9, 360), (None, None), (math.nan, None), (math.inf, None), ("12", None)],
    )
    def test_rounds_numbers_and_drops_the_rest(self, value, expected):
        assert views.historic_value(value) == expected


class TestRequestChecks:
    def test_needs_ids(self):
        assert offline.get("/stations/historic/").status_code == 422

    def test_refuses_more_than_1000_stations(self):
        params = [("ids", f"station-{i}") for i in range(1001)]
        response = offline.get("/stations/historic/", params=params)
        assert response.status_code == 400
        assert "1000" in response.json()["detail"]

    @pytest.mark.parametrize("duration", [0, -1, 26 * 3600 + 1])
    def test_refuses_a_duration_outside_26_hours(self, duration):
        response = offline.get("/stations/historic/", params={"ids": "a", "duration": duration})
        assert response.status_code == 400

    def test_refuses_an_interval_under_a_minute(self):
        response = offline.get("/stations/historic/", params={"ids": "a", "interval": 59})
        assert response.status_code == 400

    def test_is_not_read_as_a_station_id(self):
        # "/stations/historic/" must not be taken by "/stations/{station_id}/".
        response = offline.get("/stations/historic/", params={"ids": "a", "interval": 59})
        assert response.json()["detail"] == "Interval must be >= 60"


@pytest.mark.skipif(not TEST_MONGODB_URL, reason="needs TEST_MONGODB_URL, a MongoDB the tests may write to")
class TestHistoricData:
    @pytest.fixture(autouse=True)
    def database(self):
        sync = MongoClient(TEST_MONGODB_URL)
        db = sync.get_database()
        sync.drop_database(db.name)
        views.get_collection_names.cache.clear()
        # The end of a step two hours ago: steps are (end - 600, end].
        self.end = (int(time.time()) // INTERVAL) * INTERVAL - 2 * 3600
        db.stations.insert_many([{"_id": "alpha"}, {"_id": "bravo"}, {"_id": "no-measures"}])
        db.alpha.insert_many(
            [
                # Step (end - 1800, end - 1200].
                {"_id": self.end - 1210, "w-dir": 10, "w-avg": 5.2, "w-max": 9.0},
                # Step (end - 1200, end - 600], twice: the last measure wins.
                {"_id": self.end - 610, "w-dir": 20, "w-avg": 6.4, "w-max": 10.0},
                {"_id": self.end - 600, "w-dir": 30, "w-avg": 7.6, "w-max": 11.5},
                # Step (end - 600, end], without gusts.
                {"_id": self.end, "w-dir": 40, "w-avg": 8.0},
            ]
        )
        db.bravo.insert_many([{"_id": self.end - 5, "w-dir": 200, "w-avg": math.nan, "w-max": 3}])
        # Collections that aren't stations, and a station's measures outside the window.
        db.stations_clusters.insert_one({"_id": self.end - 300, "w-dir": 1, "w-avg": 1, "w-max": 1})
        db.alpha.insert_one({"_id": self.end + INTERVAL + 1, "w-dir": 99, "w-avg": 99, "w-max": 99})
        self.client = make_client(TEST_MONGODB_URL)
        yield
        sync.drop_database(db.name)
        sync.close()

    def get(self, **params):
        params = {"before": self.end, "duration": 1800, "interval": INTERVAL, **params}
        response = self.client.get("/stations/historic/", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    def test_one_array_per_key_on_one_time_axis(self):
        data = self.get(ids=["alpha", "bravo"])

        # 1800 s before `before`: steps ending at end - 1800 (no measure), end - 1200, end - 600 and end.
        assert data["start"] == self.end - 1800
        assert data["interval"] == INTERVAL
        assert data["keys"] == ["w-dir", "w-avg", "w-max"]
        assert data["stations"]["alpha"] == [
            [None, 10, 30, 40],
            [None, 5, 8, 8],
            [None, 9, 12, None],
        ]

    def test_a_value_that_is_not_a_number_is_null(self):
        data = self.get(ids=["bravo"])
        assert data["stations"]["bravo"] == [[None, None, None, 200], [None, None, None, None], [None, None, None, 3]]

    def test_leaves_out_ids_that_are_not_stations_with_measures(self):
        data = self.get(ids=["alpha", "missing", "no-measures", "stations", "stations_clusters", "alpha"])
        assert list(data["stations"]) == ["alpha"]

    def test_keeps_the_order_of_the_ids(self):
        data = self.get(ids=["bravo", "alpha"])
        assert list(data["stations"]) == ["bravo", "alpha"]

    def test_a_window_before_the_7_days_is_empty(self):
        data = self.get(ids=["alpha"], before=self.end - 8 * 24 * 3600)
        assert data["stations"]["alpha"] == [[], [], []]

    def test_a_window_reaching_past_now_ends_now(self):
        data = self.get(ids=["alpha"], before=int(time.time()) + 24 * 3600, duration=26 * 3600)
        # The latest step ends at or after now, and none ends a whole step later.
        last_step_end = data["start"] + (len(data["stations"]["alpha"][0]) - 1) * INTERVAL
        assert -5 <= last_step_end - time.time() < INTERVAL

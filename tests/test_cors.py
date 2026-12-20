from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.middleware.cors import CORSMiddleware

from winds_mobi_api.cors import API_CLIENT_HEADER, CORS_OPTIONS


def client():
    # A bare app with the API's CORS options: importing winds_mobi_api.main would
    # need its log config, settings and Sentry.
    app = FastAPI()
    app.add_middleware(CORSMiddleware, **CORS_OPTIONS)

    @app.get("/stations/")
    def stations():
        return []

    return TestClient(app)


def preflight(headers):
    return client().options(
        "/stations/",
        headers={
            "Origin": "https://club-xy.ch",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": headers,
        },
    )


def test_preflight_allows_the_client_header_from_any_website():
    response = preflight(API_CLIENT_HEADER.lower())

    assert response.status_code == 200
    assert API_CLIENT_HEADER.lower() in response.headers["access-control-allow-headers"].lower()
    assert response.headers["access-control-allow-origin"] == "*"
    assert response.headers["access-control-max-age"] == "7200"


def test_preflight_refuses_other_custom_headers():
    response = preflight("x-something-else")

    assert response.status_code == 400


def test_a_request_with_the_client_header_gets_its_data():
    response = client().get(
        "/stations/",
        headers={"Origin": "https://club-xy.ch", API_CLIENT_HEADER: "https://club-xy.ch"},
    )

    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"

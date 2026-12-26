# winds-mobi-api

[![Uptime](https://img.shields.io/uptimerobot/ratio/m792621614-9a09b39a1095a00ab7aac360?label=API%202.3)](https://stats.uptimerobot.com/O7N31cA8n)

Standalone asynchronous Python API providing endpoints to retrieve weather data from the winds.mobi MongoDB database.

Deployed API versions:
- [winds.mobi/api/2/](https://winds.mobi/api/2/) — rewrites to the latest 2.x version
- [winds.mobi/api/2.3/](https://winds.mobi/api/2.3/)
- [winds.mobi/api/2.2/](https://winds.mobi/api/2.2/) — deprecated, permanently redirects to 2.3

OpenAPI documentation:
- `/doc`
- `/redoc`

## Run with Docker Compose (easiest)

### Prerequisites
- [Docker](https://docs.docker.com/get-docker/)

Create a `.env` file from `.env.template` (used by Docker Compose):

```bash
cp .env.template .env
```

Start the API:

```bash
docker compose --profile=application up --build
```

The OpenAPI client is available at <http://localhost:8000/api/2.3/>.

## Run in a Dev Container

Create a `.env` file from `.env.template` (used by Docker Compose):

```bash
cp .env.template .env
```

Open the project in a Dev Container from your IDE, then start the API:

```bash
uvicorn --log-config=winds_mobi_api/logging.yaml --proxy-headers --root-path="$ROOT_PATH" --host=0.0.0.0 --port="$PORT" winds_mobi_api.main:app
```

The OpenAPI client is available at <http://localhost:8000/api/2.3/>.

## Run locally

### Prerequisites
- Python 3.11
- [uv](https://github.com/astral-sh/uv)

Create a `.env.localhost` file from `.env.localhost.template` (loaded by `dotenv` for local commands):

```bash
cp .env.localhost.template .env.localhost
```

### Set up the virtual environment

Create the Python virtual environment and install dependencies:

```bash
uv sync
```

Activate the virtual environment (or prefix commands with `uv run`):

```bash
source .venv/bin/activate
```

### Run the server

```bash
dotenv -f .env.localhost run \
uvicorn --log-config=config/local/logging.yaml --proxy-headers --root-path="$ROOT_PATH" --port 8001 winds_mobi_api.main:app
```

Or with OpenTelemetry instrumentation:

```bash
dotenv -f .env.localhost run \
opentelemetry-instrument --service_name=winds-mobi-api --metrics_exporter=none \
uvicorn --log-config=config/local/logging.yaml --proxy-headers --root-path="$ROOT_PATH" --port 8001 winds_mobi_api.main:app
```

The OpenAPI client is available at <http://localhost:8001/doc>.

### Run the tests

```bash
uv run pytest
```

Data-reading tests require a writable MongoDB instance (the target database is dropped during the run) and are skipped otherwise:

```bash
docker run --rm -p 27017:27017 mongo:4.4.25
TEST_MONGODB_URL=mongodb://localhost:27017/winds-tests uv run pytest
```

## License

winds.mobi is licensed under the AGPL License, Version 3.0. See [LICENSE.txt](LICENSE.txt).

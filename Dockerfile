FROM python:3.11.15-slim-bookworm AS base

RUN apt-get update && \
    apt-get --yes --no-install-recommends install  \
        python3-scipy && \
    rm -rf /var/lib/apt/lists/*

FROM base AS python-dependencies

RUN apt-get update && \
    apt-get --yes --no-install-recommends install  \
        build-essential \
        curl && \
    rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/
COPY pyproject.toml uv.lock ./
RUN uv sync --no-dev --locked

FROM base AS runtime

COPY --from=python-dependencies /.venv /.venv
ENV PATH=/.venv/bin:$PATH

COPY . /opt/project/
WORKDIR /opt/project/
CMD ["./docker-cmd.sh"]

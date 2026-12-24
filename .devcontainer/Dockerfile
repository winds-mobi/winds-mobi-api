FROM python:3.11.15-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

RUN apt-get update && \
    apt-get --yes --no-install-recommends install \
        build-essential \
        curl \
        git \
        python3-scipy && \
    rm -rf /var/lib/apt/lists/*

ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"

WORKDIR /workspaces/winds-mobi-api

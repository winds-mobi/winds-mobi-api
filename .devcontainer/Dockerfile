FROM python:3.11.15-slim-bookworm

RUN apt-get update && \
    apt-get --yes --no-install-recommends install \
        build-essential \
        git \
        curl \
        python3-scipy && \
    rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /uvx /bin/

WORKDIR /workspaces/winds-mobi-api

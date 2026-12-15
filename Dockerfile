# syntax=docker/dockerfile:1
# One image for every server, one server per container. See docker/README.md.
ARG PYTHON_IMAGE=python:3.14.10-slim@sha256:f57c4c23b985d95deea5bc5249e2f9c8a512b4cc9d5d3fd31900cbd2f5f0a604

FROM ${PYTHON_IMAGE} AS base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore
WORKDIR /app
COPY constraints.txt ./
COPY packages/localauth ./packages/localauth
COPY packages/mcp-common ./packages/mcp-common
COPY servers/stocks ./servers/stocks
COPY servers/lostark ./servers/lostark
RUN pip install -c constraints.txt \
        -e ./packages/localauth \
        -e ./packages/mcp-common \
        -e ./servers/stocks \
        -e ./servers/lostark \
 && ln -s /secrets/.env ./servers/stocks/.env \
 && ln -s /secrets/.env ./servers/lostark/.env

FROM base AS test
COPY scripts ./scripts
RUN python scripts/check_oauth.py \
 && python scripts/check_security.py \
 && python servers/stocks/check_parsing.py \
 && python servers/lostark/check_parsing.py

FROM base AS runtime
RUN useradd --uid 1000 --user-group --no-create-home --shell /usr/sbin/nologin app
USER app
CMD ["gg-mcp-stocks"]

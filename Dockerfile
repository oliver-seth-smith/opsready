# syntax=docker/dockerfile:1.7

FROM python:3.13.14-slim-bookworm AS builder

ENV PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /build

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:${PATH}"

COPY pyproject.toml README.md ./
COPY src ./src
RUN python -m pip install --upgrade pip==26.1.2 \
    && python -m pip install .


FROM python:3.13.14-slim-bookworm AS runtime

ARG APP_UID=10001
ARG APP_GID=10001
ARG VERSION=1.0.0

LABEL org.opencontainers.image.title="OpsReady" \
      org.opencontainers.image.description="A production-minded DevOps portfolio service" \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="MIT"

ENV PATH="/opt/venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OPSREADY_HOST=0.0.0.0 \
    OPSREADY_PORT=8080 \
    OPSREADY_VERSION=${VERSION}

RUN groupadd --gid "${APP_GID}" opsready \
    && useradd --uid "${APP_UID}" --gid "${APP_GID}" \
        --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin opsready

COPY --from=builder /opt/venv /opt/venv

WORKDIR /app
USER ${APP_UID}:${APP_GID}

EXPOSE 8080
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=10s --timeout=3s --start-period=5s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health/live', timeout=2).read()"]

CMD ["python", "-m", "opsready"]

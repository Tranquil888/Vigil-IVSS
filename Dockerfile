# Vigil headless server image. No Qt, no Node toolchain, no bundled model weights.
# Base image is CPU-only; install optional extras at build time if needed:
#   docker build --build-arg VIGIL_EXTRAS='[record]' -t vigil:record .
FROM python:3.12-slim-bookworm

ARG VIGIL_EXTRAS=""
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    VIGIL_CONFIG=/config/config.toml \
    VIGIL_DATA_DIR=/data \
    VIGIL__API__ENABLED=true \
    VIGIL__API__LISTEN=0.0.0.0:8080

RUN groupadd --system --gid 10001 vigil \
    && useradd --system --uid 10001 --gid vigil --home-dir /data --shell /usr/sbin/nologin vigil \
    && mkdir -p /config /data /media /app \
    && chown -R vigil:vigil /config /data /media /app

WORKDIR /app
COPY pyproject.toml README.MD LICENSE THIRD_PARTY_LICENSES.md ./
COPY src ./src
COPY scripts ./scripts
RUN python -m pip install --no-cache-dir ".${VIGIL_EXTRAS}" \
    && chown -R vigil:vigil /app

USER vigil
VOLUME ["/config", "/data", "/media"]
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3)"

CMD ["vigil", "serve"]

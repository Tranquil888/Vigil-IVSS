# Vigil headless server image. No Qt, no Node toolchain, no bundled model weights.
# Debian's FFmpeg package plus PyAV/ONNX Runtime/MQTT extras are installed by
# default so fresh recordings use H.264 stream copy, not mp4v re-encoding:
#   docker build --build-arg VIGIL_EXTRAS='[record,onnx,mqtt]' -t vigil:local .
# Optional InsightFace backend (no weights bundled):
#   --build-arg VIGIL_EXTRAS='[record,onnx,mqtt,insightface]'
FROM python:3.12-slim-bookworm

ARG VIGIL_EXTRAS="[record,onnx,mqtt]"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    VIGIL_CONFIG=/config/config.toml \
    VIGIL_DATA_DIR=/data \
    VIGIL__API__ENABLED=true \
    VIGIL__API__LISTEN=0.0.0.0:8080

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates ffmpeg \
    && rm -rf /var/lib/apt/lists/*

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

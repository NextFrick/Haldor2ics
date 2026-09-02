FROM python:3.13-slim

LABEL org.opencontainers.image.title="Haldor2ics" \
      org.opencontainers.image.description="Unofficial Haldor guardian schedule to iCalendar bridge" \
      org.opencontainers.image.version="0.2.0" \
      org.opencontainers.image.licenses="MIT"

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN useradd --create-home --uid 10001 haldor \
    && mkdir -p /data \
    && chown haldor:haldor /data

COPY --chown=haldor:haldor haldor2ics.py /app/haldor2ics.py

USER haldor
EXPOSE 8080
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3)"]

CMD ["python", "/app/haldor2ics.py"]

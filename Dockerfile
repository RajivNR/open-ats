# The production image: the API, the background worker and the built web app in
# one process, as `python -m ats` runs them. deploy/compose.yml runs it beside
# PostgreSQL, ClamAV and Caddy; docs/deployment.md walks through it.

FROM node:22-bookworm-slim AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build


FROM python:3.12-slim-bookworm AS python
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
RUN python -m venv /opt/venv
WORKDIR /build
COPY pyproject.toml constraints.txt ./
COPY src/ src/
RUN /opt/venv/bin/pip install . -c constraints.txt


FROM python:3.12-slim-bookworm
# DejaVu covers the characters offer letters need beyond Latin-1, such as ₹ and
# €. ffmpeg lets interview recordings of any length be transcribed.
RUN apt-get update \
 && apt-get install -y --no-install-recommends fonts-dejavu-core ffmpeg \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin ats \
 && mkdir -p /data/documents \
 && chown -R ats:ats /data

COPY --from=python /opt/venv /opt/venv
COPY --from=web /src/web/dist /app/web
COPY db/migrate.py db/bootstrap.py db/seed_dev.py db/seed_demo_people.py /app/db/
COPY db/migrations /app/db/migrations
COPY deploy/entrypoint.sh /app/entrypoint.sh
COPY LICENSE /app/LICENSE

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    WEB_DIST=/app/web \
    MIGRATIONS_DIR=/app/db/migrations \
    STORAGE_BACKEND=filesystem \
    STORAGE_ROOT=/data/documents \
    SECRET_KEY_FILE=/data/secret.key

WORKDIR /app
USER ats
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/ready', timeout=6)"]
ENTRYPOINT ["/bin/sh", "/app/entrypoint.sh"]
CMD ["serve"]

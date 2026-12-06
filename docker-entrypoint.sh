#!/bin/sh
# Starts everything Mingly needs inside one container - no manual steps.
set -e

DATA_DIR="${DATA_DIR:-/app/data}"
mkdir -p "$DATA_DIR/uploads/selfies" "$DATA_DIR/uploads/gallery" "$DATA_DIR/chat_files"

# Run as an unprivileged user once the folders are ready.
AS_APP=""
if [ "$(id -u)" = "0" ]; then
  chown -R mingly:mingly "$DATA_DIR" /app/static /app/data 2>/dev/null || true
  AS_APP="runuser -u mingly --"
fi

# User photos + encrypted chat files live in DATA_DIR so a persistent disk
# mounted there (Render "Disk") keeps them across deploys.
if [ ! -L /app/static/uploads ]; then
  if [ -d /app/static/uploads ]; then cp -rn /app/static/uploads/. "$DATA_DIR/uploads/" 2>/dev/null || true; fi
  rm -rf /app/static/uploads
  ln -s "$DATA_DIR/uploads" /app/static/uploads
  [ "$(id -u)" = "0" ] && chown -h mingly:mingly /app/static/uploads || true
fi
if [ "$DATA_DIR" != "/app/data" ] && [ ! -L /app/data/chat_files ]; then
  rm -rf /app/data/chat_files
  ln -s "$DATA_DIR/chat_files" /app/data/chat_files
fi

echo "[entrypoint] starting Mingly on port ${PORT:-8000} (${WEB_CONCURRENCY:-1} workers)"
exec $AS_APP uvicorn src.main:app \
  --host 0.0.0.0 --port "${PORT:-8000}" \
  --workers "${WEB_CONCURRENCY:-1}" \
  --proxy-headers --forwarded-allow-ips="*" \
  --timeout-keep-alive 30

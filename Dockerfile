# Mingly - production image (Render / any Docker host)
#
# One container runs:
#   - the FastAPI app (uvicorn, behind the host's HTTPS proxy)
# Nothing to install or configure by hand: set the secrets from .env.example
# as environment variables and deploy.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PORT=8000 \
    DATA_DIR=/app/data \
    WEB_CONCURRENCY=1

# tini (clean signal handling / no zombie processes)
RUN apt-get update \
 && apt-get install -y --no-install-recommends tini ca-certificates \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Dependencies first (cached layer)
COPY requirements.txt .
RUN pip install -r requirements.txt

# App code
COPY src ./src
COPY static ./static
COPY templates ./templates
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN sed -i 's/\r$//' /usr/local/bin/docker-entrypoint.sh \
 && chmod +x /usr/local/bin/docker-entrypoint.sh \
 && useradd --create-home --uid 10001 mingly \
 && mkdir -p /app/data \
 && chown -R mingly:mingly /app

# The entrypoint starts as root only to prepare the data folder (a mounted
# disk may be root-owned), then runs the app as the 'mingly' user.
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import os,urllib.request;urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\",\"8000\")}/api/health',timeout=4)" || exit 1

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/docker-entrypoint.sh"]

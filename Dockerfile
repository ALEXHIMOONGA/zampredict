FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    APP_ENV=production

WORKDIR /app

# Build dependencies for psycopg2, scipy/scikit-learn wheels and Prophet's
# cmdstan backend. Removed from the final image layer where possible.
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libpq-dev curl \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .

RUN mkdir -p var/uploads var/exports var/models var/logs

EXPOSE 5000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
    CMD curl -fsS http://localhost:5000/healthz || exit 1

CMD ["gunicorn", "--workers", "4", "--threads", "2", "--timeout", "180", \
     "--bind", "0.0.0.0:5000", "--access-logfile", "-", "wsgi:application"]

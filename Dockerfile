FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq-dev gcc \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Tailwind CSS standalone CLI (no Node.js needed).
ARG TAILWIND_VERSION=v4.3.5
RUN python -c "import platform, urllib.request; arch = {'x86_64': 'x64', 'aarch64': 'arm64'}[platform.machine()]; urllib.request.urlretrieve('https://github.com/tailwindlabs/tailwindcss/releases/download/${TAILWIND_VERSION}/tailwindcss-linux-' + arch, '/usr/local/bin/tailwindcss')"     && chmod +x /usr/local/bin/tailwindcss

COPY . .

# Build the stylesheet from assets/tailwind.css into static/css/app.css.
RUN tailwindcss -i assets/tailwind.css -o static/css/app.css --minify

# Collect + compress static files at build time rather than on every container
# start (it took ~20s per start, paid again on every free-tier wake-up).
# Settings require these env vars; collectstatic never touches the database.
RUN SECRET_KEY=collectstatic-build DATABASE_URL=sqlite:////tmp/build.sqlite3     python manage.py collectstatic --noinput

RUN adduser --disabled-password --gecos "" appuser \
    && mkdir -p /app/staticfiles \
    && chown -R appuser:appuser /app
USER appuser
ENV HOME=/home/appuser

EXPOSE 8000

# gthread: each worker serves several requests at once, so one slow request
# (an AI call can take 10s+) doesn't block every other user. Workers come from
# WEB_CONCURRENCY (Render sets it). Timeout covers slow receipt scans.
CMD ["sh", "-c", "python manage.py migrate --noinput && exec gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-8000} --worker-class gthread --threads 4 --timeout 120 --access-logfile -"]

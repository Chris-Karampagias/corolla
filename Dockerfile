# --- CSS (Tailwind) and the browser scripts (htmx, Alpine, Basecoat) ---------
FROM node:22-slim AS assets
WORKDIR /build
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY assets ./assets
COPY scripts ./scripts
# Tailwind reads the templates to find the classes in use.
COPY src ./src
RUN npm run build

# --- Python and the packages from uv.lock -----------------------------------
FROM python:3.13-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /usr/local/bin/uv
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/opt/venv \
    PATH="/opt/venv/bin:$PATH"
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project \
    && useradd --system --uid 1000 --no-create-home app

# --- Local development (compose.yaml): the code is mounted from the host ----
FROM base AS dev
WORKDIR /app/src
CMD ["sh", "-c", "python manage.py migrate --noinput && exec python manage.py runserver 0.0.0.0:8000"]

# --- Server (compose.prod.yaml) ---------------------------------------------
FROM base AS prod
COPY src ./src
COPY --from=assets /build/src/static ./src/static
COPY deploy/scheduler.sh ./deploy/scheduler.sh
RUN chmod -R a+rX /app \
    && DJANGO_SECRET_KEY=build-only python src/manage.py collectstatic --noinput -v 0
USER app
WORKDIR /app/src
EXPOSE 8000
CMD ["gunicorn", "config.wsgi", "--workers", "1", "--threads", "2", "--timeout", "120", \
     "--bind", "0.0.0.0:8000", "--access-logfile", "-"]

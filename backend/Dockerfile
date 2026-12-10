# Build context: repository root (needs ../common).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN useradd --system --uid 10001 app
WORKDIR /srv

COPY common /srv/common
COPY backend/pyproject.toml /srv/backend/pyproject.toml
COPY backend/app /srv/backend/app
# Extras: "azure" (default) bundles Entra/Service Bus/managed identity/Azure Monitor support.
ARG BACKEND_EXTRAS=azure
RUN pip install /srv/common "/srv/backend[${BACKEND_EXTRAS}]"

COPY backend/alembic.ini /srv/backend/alembic.ini
COPY backend/alembic /srv/backend/alembic
WORKDIR /srv/backend
USER app

EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8000/health/ready').status==200 else 1)"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

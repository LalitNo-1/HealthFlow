# Build context: repository root (needs ../common).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN useradd --system --uid 10001 app
WORKDIR /srv

COPY common /srv/common
COPY mock_systems /srv/mock_systems
RUN pip install /srv/common /srv/mock_systems
USER app

EXPOSE 8100
HEALTHCHECK --interval=10s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://localhost:8100/health').status==200 else 1)"
CMD ["uvicorn", "mock_systems.main:app", "--host", "0.0.0.0", "--port", "8100"]

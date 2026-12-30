# The interface and the server in one image, on one port. Works without keys.
FROM node:22-slim AS interface
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /usr/local/bin/uv
ENV PYTHONUNBUFFERED=1 UV_PYTHON_DOWNLOADS=never
WORKDIR /srv/backend
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev --no-cache
COPY backend/app/ app/
COPY backend/help/ help/
COPY --from=interface /build/dist/ /srv/frontend/dist/
ENV PATH="/srv/backend/.venv/bin:$PATH"

# The database lies beside the code and is written while the server runs.
RUN useradd --system portal && chown portal /srv/backend
USER portal
RUN python -m app.seed

EXPOSE 8000
HEALTHCHECK CMD ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8000/api/health')"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

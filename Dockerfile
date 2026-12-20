# Dockerfile for micro-allocator: FastAPI backend + React frontend

FROM node:20-alpine AS frontend-build

WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y \
    build-essential \
    cron \
    ghostscript \
    qpdf \
    tesseract-ocr \
    tesseract-ocr-eng \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Add current directory to Python path for proper module resolution
ENV PYTHONPATH="/app:${PYTHONPATH}"

COPY . .
COPY --from=frontend-build /app/frontend/dist /app/frontend/dist

RUN mkdir -p data

EXPOSE 8000

CMD ["uvicorn", "api.main:app", "--host", "0.0.0.0", "--port", "8000"]

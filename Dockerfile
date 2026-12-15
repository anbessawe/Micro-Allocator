# Dockerfile for micro-allocator

FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y \
    build-essential \
    cron \
    tzdata \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Add current directory to Python path for proper module resolution
ENV PYTHONPATH="/app:${PYTHONPATH}"

COPY . .

RUN mkdir -p data

EXPOSE 8501

# Bind to all interfaces inside the container; publishing to the host is
# handled by docker-compose and fronted by either Tailscale Serve or the
# Cloudflare Tunnel.
CMD ["streamlit", "run", "ui/app.py", "--server.port=8501", "--server.address=0.0.0.0"]

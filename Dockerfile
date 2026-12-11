# Dockerfile for micro-allocator

FROM python:3.12-slim

# Set working directory
WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get install -y \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# Copy requirements first (for better caching)
COPY requirements.txt .

# Install Python dependencies
RUN pip install --no-cache-dir -r requirements.txt

# Install additional dependencies needed for the system
RUN pip install streamlit pydantic ollama

# Copy application code
COPY . .

# Create data directory
RUN mkdir -p data

# Expose port for Streamlit (will be bound to 100.70.66.15:8501 in docker-compose)
EXPOSE 8501

# Default command - run Streamlit bound to the Tailscale IP
CMD ["streamlit", "run", "ui/app.py", "--server.port=8501", "--server.address=100.70.66.15"]
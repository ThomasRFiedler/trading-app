FROM python:3.11-slim

# System deps (needed for some pandas/numpy wheels on ARM)
RUN apt-get update && apt-get install -y --no-install-recommends \
        gcc \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# IB Gateway host is typically the host machine when running in Docker
# Override IB_HOST in .env or via -e IB_HOST=host.docker.internal
ENV IB_HOST=host.docker.internal

CMD ["python", "run.py"]

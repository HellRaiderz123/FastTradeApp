# syntax=docker/dockerfile:1
FROM python:3.11-slim

WORKDIR /app

# Cache apt packages on host — never re-downloads on rebuild
RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \
    --mount=type=cache,target=/var/lib/apt,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ libgomp1 curl \
    libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
    libxkbcommon0 libxcomposite1 libxdamage1 libxfixes3 libxrandr2 \
    libgbm1 libasound2 libpango-1.0-0 libcairo2

# Layer 1: heavy ML deps — cached on host, skipped entirely on rebuild if file unchanged
COPY requirements-ml.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --timeout=300 --retries=5 \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    -r requirements-ml.txt

# Layer 2: app deps — fast install, also cached
COPY requirements-app.txt .
RUN --mount=type=cache,target=/root/.cache/pip \
    pip install --timeout=120 --retries=3 \
    -i https://pypi.tuna.tsinghua.edu.cn/simple \
    -r requirements-app.txt

COPY app/ ./app/
COPY scripts/ ./scripts/
COPY .env* ./

ENV SCHEDULERS_ENABLED=true \
    LOG_LEVEL=INFO

EXPOSE 8000

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

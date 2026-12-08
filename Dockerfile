# zLo — Dual-Channel Bot Server (Zalo Web + Telegram) for Render Cloud
FROM python:3.11-slim

# Cài đặt Node.js 20 LTS cho Zalo Web Bridge (zca-js) & font tiếng Việt cho ảnh KQXS
RUN apt-get update && apt-get install -y --no-install-recommends \
    curl ca-certificates gnupg fonts-dejavu-core \
    && curl -fsSL https://deb.nodesource.com/setup_20.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 1. Cài đặt thư viện Python
COPY telegram_bot/requirements.txt /app/telegram_bot/requirements.txt
RUN pip install --no-cache-dir -r /app/telegram_bot/requirements.txt

# 2. Cài đặt thư viện Node.js cho Zalo Web Bridge
COPY zalo_bridge/package.json /app/zalo_bridge/package.json
RUN cd /app/zalo_bridge && npm install --omit=dev --no-audit --no-fund

# 3. Copy toàn bộ mã nguồn dự án zLo
COPY . /app

ENV PYTHONUNBUFFERED=1
ENV PORT=5005
ENV ZALO_BRIDGE_PORT=5007

EXPOSE 5005

WORKDIR /app/telegram_bot
CMD ["python", "app.py"]

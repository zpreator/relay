FROM python:3.12-slim
WORKDIR /app
COPY server/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY server/relay ./relay
COPY config ./config
ENV PYTHONUNBUFFERED=1

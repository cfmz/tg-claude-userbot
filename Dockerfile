FROM python:3.12-slim
WORKDIR /srv
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd -u 1000 -m bot && mkdir -p /data /srv/.state && chown bot /data /srv/.state
COPY app ./app
USER bot
CMD ["python","-m","app"]

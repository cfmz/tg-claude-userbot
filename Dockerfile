FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
RUN useradd -u 1000 -m bot && mkdir /data && chown bot /data
COPY app ./app
USER bot
CMD ["python","-m","app"]

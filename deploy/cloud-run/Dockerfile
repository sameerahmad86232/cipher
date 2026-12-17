FROM python:3.11-slim AS model
COPY Cipher-Kashmiri-FP16.zip /tmp/model.zip
RUN python -m zipfile -e /tmp/model.zip /model
FROM python:3.11-slim
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg libgomp1 && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir numpy==2.2.6 onnxruntime==1.22.0 Flask==3.1.2 gunicorn==23.0.0
WORKDIR /app
COPY --from=model /model /model
COPY app.py .
USER 65534
CMD ["gunicorn","--bind","0.0.0.0:8080","--workers","1","--timeout","120","app:app"]

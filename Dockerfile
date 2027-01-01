# To update: docker buildx imagetools inspect python:3.14-slim
FROM python:3.14-slim@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0

ENV TZ=Europe/Stockholm PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# dialout gives access to the serial port
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin --groups dialout appuser

COPY systemairvtr200b.py registers.py ./
COPY templates/ ./templates/
COPY static/ ./static/

USER appuser

EXPOSE 8080

# Slow interval as starting Python is heavy on a Pi 3
HEALTHCHECK --interval=60s --timeout=15s --start-period=90s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/ready', timeout=10)"]

CMD ["python", "systemairvtr200b.py"]

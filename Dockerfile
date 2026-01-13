FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt /app/
COPY systemairvtr200b.py /app/

ENV TZ=Europe/Stockholm PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DEBIAN_FRONTEND=noninteractive
ENV PYTHONUNBUFFERED=1

RUN apt-get update && apt-get install -y tzdata && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir --upgrade pip && pip install --no-cache-dir -r requirements.txt

RUN useradd --create-home appuser && usermod -aG dialout appuser
USER appuser

EXPOSE 8080

CMD ["python", "systemairvtr200b.py"]


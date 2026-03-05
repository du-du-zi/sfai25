FROM python:3.11-slim

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY config/ ./config/

EXPOSE 502 8080

ENV CONFIG_DIR=/app/config

CMD ["python", "src/main.py"]

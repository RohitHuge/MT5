FROM python:3.12-slim

WORKDIR /app

# Dependencies first (cached layer)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# /data is the shared volume for oco.db
VOLUME ["/data"]

CMD ["python", "-u", "-m", "main"]

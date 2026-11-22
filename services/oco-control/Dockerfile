FROM python:3.12-slim
WORKDIR /app

COPY services/oco-control/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY services/oco-control/ .

ENV PYTHONPATH=/app
CMD ["python", "main.py"]

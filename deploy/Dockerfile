FROM python:3.13-slim
WORKDIR /app
COPY backend/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt gunicorn==23.0.0 && useradd -m shuttle
COPY backend backend
COPY database/schema.sql database/schema.sql
COPY database/migrations/009_shuttle_utilization.sql database/migrations/009_shuttle_utilization.sql
COPY deploy/start.py deploy/start.py
USER shuttle
ENV PYTHONDONTWRITEBYTECODE=1
CMD ["python", "deploy/start.py"]

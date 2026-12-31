FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
RUN pip install --no-cache-dir boto3==1.42.9 'Telethon>=1.40,<2'
COPY guardian.py dashboard.py /app/
CMD ["python", "guardian.py"]

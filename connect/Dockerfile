FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DATA_DIR=/data
WORKDIR /app
RUN pip install --no-cache-dir boto3==1.42.9
COPY connect.py /app/connect.py
CMD ["python", "connect.py"]

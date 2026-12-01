FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY pyproject.toml README.md ./
COPY beacon ./beacon
COPY bench ./bench
COPY config ./config

RUN useradd --create-home beacon && chown -R beacon /app
USER beacon

EXPOSE 8000
CMD ["python", "-m", "beacon", "serve", "--host", "0.0.0.0", "--port", "8000"]

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/web/backend \
    REQUIRE_ENV_SECRET=1

WORKDIR /app

# Install web runtime dependencies
COPY requirements-web.txt /app/requirements-web.txt
RUN pip install --no-cache-dir -r /app/requirements-web.txt

# Copy application source
COPY beep.mp3 /app/beep.mp3
COPY web /app/web

# Ensure uploads directory exists
RUN mkdir -p /app/web/backend/uploads

EXPOSE 8000

HEALTHCHECK --interval=15s --timeout=5s --start-period=15s --retries=5 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)" || exit 1

# Single worker is required for in-memory WebSocket ProctorHub & LoginRateLimiter
CMD ["uvicorn", "main:app", "--app-dir", "/app/web/backend", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--proxy-headers", "--forwarded-allow-ips", "*"]

FROM python:3.11-slim

WORKDIR /app

# Fixed runtime UID/GID so Linux bind mounts can be prepared predictably.
RUN groupadd --gid 10001 prahari \
    && useradd --uid 10001 --gid 10001 --no-create-home --home-dir /app --shell /usr/sbin/nologin prahari

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Optional AI packages (insightface, torch, transformers, easyocr):
# COPY requirements-ai.txt .
# RUN pip install --no-cache-dir -r requirements-ai.txt

COPY --chown=prahari:prahari . .
RUN mkdir -p uploads results reports \
    && chown -R prahari:prahari uploads results reports

USER prahari

EXPOSE 8000

HEALTHCHECK --interval=10s --timeout=5s --start-period=5s --retries=3 \
  CMD python -c "import urllib.request; response = urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=5); response.read(); response.close()" || exit 1

CMD ["sh", "-c", "uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}"]

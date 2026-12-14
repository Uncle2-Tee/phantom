# Backend (FastAPI). Build from the repository root: the API imports the shared `quant` package.
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
COPY quant /srv/quant
COPY backend /srv/backend
WORKDIR /srv/backend
RUN pip install -r requirements.txt            # "-e ../quant" resolves to /srv/quant
RUN useradd -r -u 10001 app && chown -R app /srv
USER app
EXPOSE 8000
# --proxy-headers: the host's load balancer terminates TLS in front of this process
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]

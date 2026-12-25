# One image for the API, the MCP server, the migration task and the dev IdP (different CMDs).
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app
COPY pyproject.toml ./
COPY supportpilot ./supportpilot
COPY devidp ./devidp
# CA bundle for DB_SSLMODE=verify-full against Amazon RDS (path set by DB_SSLROOTCERT in Terraform).
ADD --chmod=644 https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem /etc/ssl/certs/rds-global-bundle.pem
RUN pip install . && useradd --uid 10001 --no-create-home app
USER 10001
EXPOSE 8104 8204
HEALTHCHECK --interval=15s --timeout=3s --retries=5 CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:'+os.getenv('PORT','8104')+'/healthz')"
CMD ["sh", "-c", "uvicorn supportpilot.api:app --host 0.0.0.0 --port ${PORT:-8104}"]

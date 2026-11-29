# ---- Stage 1: Build ----
FROM python:3.11-slim AS builder

WORKDIR /build

COPY pyproject.toml README.md ./
COPY libs/ libs/
COPY services/sales_agent_service/ services/sales_agent_service/

# Lightweight pure-Python install (NO PyTorch / OpenCV / MediaPipe).
RUN pip install --no-cache-dir --prefix=/install .

# ---- Stage 2: Runtime ----
FROM python:3.11-slim

WORKDIR /app

COPY --from=builder /install /usr/local

COPY libs/ libs/
COPY services/sales_agent_service/ services/sales_agent_service/
COPY services/sales_agent_service/alembic/ alembic/
COPY services/sales_agent_service/alembic.ini .

EXPOSE 8019

CMD ["uvicorn", "services.sales_agent_service.app.main:app", "--host", "0.0.0.0", "--port", "8019", "--proxy-headers", "--forwarded-allow-ips=*"]

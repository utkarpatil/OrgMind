FROM node:26-slim AS dashboard
WORKDIR /dashboard
COPY dashboard/package.json dashboard/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY dashboard/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app

# Keep in step with [project.dependencies] and the dev extra in pyproject.toml.
RUN pip install --no-cache-dir "psycopg[binary]>=3.2,<4" "mcp>=2.4,<3" "langgraph>=1.3,<2" \
    "openai>=3.70,<4" "pydantic>=2.10,<3" "pyyaml>=6,<7" "a2a-sdk[http-server]>=1.4,<2" \
    "fastapi>=0.169,<1" "uvicorn[standard]>=0.58,<1" "pytest>=8,<9"

COPY . .
COPY --from=dashboard /dashboard/dist dashboard/dist
USER nobody
CMD ["python", "-m", "sim.run", "--help"]

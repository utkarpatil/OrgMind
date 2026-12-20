FROM python:3.12-slim

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app

# Keep in step with [project.dependencies] and the dev extra in pyproject.toml.
RUN pip install --no-cache-dir "psycopg[binary]>=3.2,<4" "pytest>=8,<9"

COPY . .
CMD ["python", "-m", "sim.run", "--help"]

#!/bin/bash
# Applies the re-runnable database scripts to an existing database, keeping its data.
set -euo pipefail
cd "$(dirname "$0")/.."
pw="$(grep '^MESH_DB_PASSWORD=' .env | cut -d= -f2)"
docker compose exec -T -e MESH_DB_PASSWORD="$pw" db bash /docker-entrypoint-initdb.d/40_mesh.sh > /dev/null
echo "Database is up to date."

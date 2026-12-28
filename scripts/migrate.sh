#!/bin/bash
# Brings every OrgMind database up to date, keeping its data, and creates the two side
# databases if missing: orgmind_test (pytest) and orgmind_eval (the benchmark), so that
# neither ever touches the live company in orgmind.
set -euo pipefail
cd "$(dirname "$0")/.."
pw="$(grep '^MESH_DB_PASSWORD=' .env | cut -d= -f2)"
sql() { docker compose exec -T db psql -v ON_ERROR_STOP=1 -qtA -U postgres -d "$1" -c "$2"; }

for name in orgmind orgmind_test orgmind_eval; do
  if [ -z "$(sql postgres "SELECT 1 FROM pg_database WHERE datname = '$name'")" ]; then
    sql postgres "CREATE DATABASE $name"
    # schema only, from the live database: no data is copied except the fixed lookup tables
    docker compose exec -T db bash -c "pg_dump -U postgres --schema-only orgmind | psql -v ON_ERROR_STOP=1 -q -U postgres -d $name >/dev/null
      pg_dump -U postgres --data-only -t meta.departments -t meta.field_classes orgmind | psql -v ON_ERROR_STOP=1 -q -U postgres -d $name >/dev/null"
    sql postgres "REVOKE ALL ON DATABASE $name FROM PUBLIC; GRANT CONNECT, CREATE ON DATABASE $name TO orgmind_owner;
      GRANT CONNECT ON DATABASE $name TO sim_writer, dept_agents, evaluator, dashboard;"
  fi
  docker compose exec -T -e MESH_DB_PASSWORD="$pw" -e POSTGRES_DB="$name" db \
    bash /docker-entrypoint-initdb.d/40_mesh.sh > /dev/null 2>&1 || { echo "migration of $name failed"; exit 1; }
done
echo "Databases are up to date."

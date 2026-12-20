#!/bin/bash
# Creates .env from .env.example, replacing every "change-me" with a random password.
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then echo ".env already exists; leaving it alone."; exit 0; fi
while IFS= read -r line; do
  if [[ "$line" == *"=change-me"* ]]; then
    key="${line%%=*}"
    echo "$key=$(openssl rand -hex 16)"
  else
    echo "$line"
  fi
done < .env.example > .env
chmod 600 .env
echo "Wrote .env with fresh random passwords."

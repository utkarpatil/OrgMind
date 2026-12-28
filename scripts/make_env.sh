#!/bin/bash
# Creates .env from .env.example, replacing every "change-me" with a random password.
# If .env exists, only adds settings it is missing; existing values are never changed.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
touch .env
added=0
while IFS= read -r line; do
  key="${line%%=*}"
  if [[ "$line" == \#* || -z "$line" || "$line" != *=* ]]; then
    [ -s .env ] && [ "$added" = 0 ] && continue
    continue
  fi
  grep -q "^$key=" .env && continue
  if [[ "$line" == *"=change-me"* ]]; then echo "$key=$(openssl rand -hex 16)" >> .env
  else echo "$line" >> .env; fi
  added=$((added + 1))
done < .env.example
chmod 600 .env
echo ".env ready ($added setting(s) added)."

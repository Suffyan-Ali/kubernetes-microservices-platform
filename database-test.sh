#!/usr/bin/env bash
# Only the disposable database container receives these credentials.
set -euo pipefail
cd "$(dirname "$0")"
password=$(python3 -c 'import secrets; print(secrets.token_hex(20))')
export PGPASSWORD="$password"
export POSTGRES_PASSWORD="$password" API_PASSWORD="$password" WORKER_PASSWORD="$password" SCALER_PASSWORD="$password"
image=$(python3 -c 'import yaml; print(yaml.safe_load(open("values.yaml"))["postgresImage"])')
id=$(docker run -d --rm -p 127.0.0.1::5432 -e POSTGRES_DB=parcel -e POSTGRES_PASSWORD \
  -e API_PASSWORD -e WORKER_PASSWORD -e SCALER_PASSWORD \
  -v "$PWD/init.sql:/docker-entrypoint-initdb.d/init.sql:ro" "$image")
trap 'docker stop "$id" >/dev/null' EXIT
port=$(docker port "$id" 5432/tcp | cut -d: -f2)
for i in {1..60}; do
  if docker exec "$id" pg_isready -h 127.0.0.1 -U postgres -d parcel >/dev/null; then break; fi
  sleep 1
done
export PARCEL_TEST_DB="host=127.0.0.1 port=$port dbname=parcel sslmode=disable"
go test -count=1 -race -v -run '^TestQueueIntegration$' .

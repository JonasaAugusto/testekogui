#!/bin/sh
# Aplica as migrations (idempotente: Alembic só roda o que falta) e sobe a API.
set -eu

echo "Aplicando migrations..."
alembic upgrade head

echo "Subindo a API..."
exec uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000 --no-access-log

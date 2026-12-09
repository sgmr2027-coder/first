#!/usr/bin/env bash
set -o errexit

pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py migrate --noinput
# Mantiene la programación de preventivos al día (idempotente).
python manage.py generar_programacion

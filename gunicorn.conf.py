"""Configuración de gunicorn (se carga sola desde la carpeta del proyecto).

Antes corría un solo proceso con límite de 30 s: una petición pesada (por
ejemplo, la programación masiva) lo ocupaba y el sitio entero quedaba sin
responder (502) hasta que se reiniciaba. Con varios procesos e hilos, el resto
de usuarios sigue entrando mientras otra petición trabaja.
La dirección y el puerto los toma de la variable PORT de Render.
"""
import os

workers = int(os.environ.get('WEB_CONCURRENCY', 2))
worker_class = 'gthread'
threads = int(os.environ.get('GUNICORN_THREADS', 4))
timeout = int(os.environ.get('GUNICORN_TIMEOUT', 120))
graceful_timeout = 30
keepalive = 5
# Recicla procesos de vez en cuando para que no crezca la memoria.
max_requests = 1000
max_requests_jitter = 100
accesslog = '-'
errorlog = '-'

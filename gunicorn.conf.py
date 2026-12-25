"""
Configuración de Gunicorn. Se carga sola desde la carpeta del proyecto, sea
cual sea el comando de arranque (Procfile, Dockerfile o el Start Command de
Render); lo que venga en ese comando (--workers, --timeout...) manda sobre esto.

Cada proceso atiende varias consultas a la vez (hilos): casi todo el tiempo de
una consulta pesada es esperar a Alegra, y con un solo hilo por proceso dos
estadísticas lentas dejaban sin servicio al cierre y al login (2026-12-24).
"""
import os

# GUNICORN_THREADS=1 en Render vuelve al comportamiento anterior sin tocar código.
threads = max(1, int(os.getenv('GUNICORN_THREADS') or 4))

if threads > 1:
    worker_class = 'gunicorn_worker.BalancedThreadWorker'
    # Una conexión por consulta, como antes: una conexión abierta sin uso
    # ocuparía el puesto de una consulta.
    keepalive = 0

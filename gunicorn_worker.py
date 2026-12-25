"""Proceso de Gunicorn con hilos que no acapara consultas (ver gunicorn.conf.py)."""
import time

from gunicorn.workers.gthread import ThreadWorker


class BalancedThreadWorker(ThreadWorker):
    """
    Con todos los hilos ocupados no recibe más consultas: las toma el otro
    proceso. El ThreadWorker normal las recibe igual y las deja en su propia
    fila aunque el otro esté libre. No usar `worker_connections` = hilos para
    esto: al llegar al tope deja de mirar las conexiones ya recibidas y pueden
    quedar esperando hasta que termine otra consulta (visto en la prueba).
    """

    def accept(self, server, listener):
        if self.nr_conns >= self.cfg.threads:
            time.sleep(0.02)  # la conexión sigue en la entrada común; sin gastar CPU
            return
        super().accept(server, listener)

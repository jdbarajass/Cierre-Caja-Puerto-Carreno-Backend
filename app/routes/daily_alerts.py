"""
Alertas diarias (Fase D4), por tienda vía X-Store. Ver app/services/daily_alerts.py.

- GET  /api/analytics/alerts: alertas sin descartar de los últimos 7 días (admin).
- POST /api/analytics/alerts/generate: calcula las alertas de un día (por
  defecto hoy si ya son las 8 pm en Colombia, si no ayer). Admin o el cron
  de las 10 pm / 5 am (X-Sync-Token; con `only_if_pending` solo si no se
  calcularon ya, ver app/services/nightly_run.py).
- POST /api/analytics/alerts/<id>/dismiss: descarta una alerta (admin).
"""
import logging
from datetime import datetime

from flask import Blueprint, jsonify, request

from app.exceptions import ConfigurationError
from app.middlewares.auth import get_current_user, role_required, token_required
from app.models.daily_alert import DailyAlert
from app.models.user import db
from app.routes.accounts import sync_token_or_admin_required
from app.services import daily_alerts as svc
from app.services import nightly_run
from app.stores import get_alegra_client, get_alegra_direct_client, get_current_store
from app.utils.timezone import get_colombia_now

logger = logging.getLogger(__name__)

bp = Blueprint('daily_alerts', __name__)

# La tienda vende hasta ~8 pm (última venta vista 7:38 pm): desde esa hora el
# día ya cerró. La regla vive en app/services/nightly_run.py (due_day).
DAY_CLOSED_HOUR = nightly_run.DAY_CLOSED_HOUR


@bp.route('/api/analytics/alerts', methods=['GET', 'OPTIONS'])
@token_required
@role_required('admin')
def list_alerts():
    """
    Alertas sin descartar de los últimos 7 días de la tienda activa.
    ---
    tags:
      - Analytics
    responses:
      200:
        description: Lista de alertas (las de advertencia primero en cada día)
    """
    if request.method == 'OPTIONS':
        return '', 204
    today = get_colombia_now().date()
    return jsonify({'success': True, 'store': get_current_store(),
                    'data': svc.active_alerts(get_current_store(), today)}), 200


@bp.route('/api/analytics/alerts/generate', methods=['POST', 'OPTIONS'])
@sync_token_or_admin_required
def generate_alerts():
    """
    Calcula las alertas de un día ya cerrado (body opcional {"date": "YYYY-MM-DD"}).
    ---
    tags:
      - Analytics
    responses:
      200:
        description: Alertas creadas y las que no se pudieron calcular
      400:
        description: Fecha inválida
      503:
        description: La tienda no tiene cuenta de Alegra configurada
    """
    if request.method == 'OPTIONS':
        return '', 204
    now = get_colombia_now()
    body = request.get_json(silent=True) or {}
    try:
        day = (datetime.strptime(body['date'], '%Y-%m-%d').date() if body.get('date')
               else nightly_run.due_day(now))
    except ValueError:
        return jsonify({'success': False, 'message': 'Fecha inválida (use YYYY-MM-DD)'}), 400
    if day > now.date():
        return jsonify({'success': False, 'message': 'No se puede analizar un día futuro'}), 400

    store = get_current_store()
    # Cron de las 10 pm / 5 am: solo si las alertas del día no se calcularon
    # ya (app/services/nightly_run.py).
    if body.get('only_if_pending') and not nightly_run.is_pending(store, nightly_run.ALERTS, day):
        return jsonify({'success': True, 'store': store, 'skipped': True,
                        'message': f'Las alertas del {day.isoformat()} ya estaban calculadas.'}), 200
    try:
        result = generate_for_day(store, day)
    except ConfigurationError as e:
        return jsonify({'success': False, 'message': e.message, 'code': 'alegra_not_configured'}), 503
    return jsonify({'success': True, 'store': store, 'result': result}), 200


def generate_for_day(store, day):
    """
    Calcula y guarda las alertas de `day`. Si la copia de facturas de ese día
    ya está cargada después del cierre, deja la marca de la corrida completa.
    Lanza ConfigurationError si la tienda no tiene Alegra.
    """
    client = get_alegra_client(store)
    direct = get_alegra_direct_client(store)

    from app.services.seller_goals import SellerGoalsService
    result = svc.generate(
        store, day,
        items_loader=client.get_active_items,
        goals_loader=lambda: SellerGoalsService(store, day, direct, client).summary(day.replace(day=1)),
    )
    logger.info(f'[{store}] Alertas del {day}: {result}')
    if not nightly_run.is_pending(store, nightly_run.FACTS, day):
        nightly_run.mark_done(store, nightly_run.ALERTS, day)
    return result


@bp.route('/api/analytics/alerts/<int:alert_id>/dismiss', methods=['POST', 'OPTIONS'])
@token_required
@role_required('admin')
def dismiss_alert(alert_id):
    """
    Descarta una alerta (deja de mostrarse).
    ---
    tags:
      - Analytics
    responses:
      200:
        description: Alerta descartada
      404:
        description: No existe en esta tienda
    """
    if request.method == 'OPTIONS':
        return '', 204
    row = DailyAlert.query.filter_by(id=alert_id, store_code=get_current_store()).first()
    if row is None:
        return jsonify({'success': False, 'message': 'Alerta no encontrada'}), 404
    row.dismissed_at = datetime.utcnow()
    row.dismissed_by = (get_current_user() or {}).get('email')
    db.session.commit()
    return jsonify({'success': True}), 200

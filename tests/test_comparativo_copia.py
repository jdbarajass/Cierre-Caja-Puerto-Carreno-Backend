"""
Comparativo de tiendas con la copia de facturas (app/services/comparison_sales.py):
debe dar lo mismo que Alegra en vivo, y pedirle a Alegra solo lo que la copia
no puede responder con seguridad.
"""
from datetime import date, datetime

import pytest

from app.config import TestingConfig
from app.exceptions import AlegraConnectionError
from app.models.invoice_fact import InvoiceSyncDay
from app.models.month_sheet import PaymentFact
from app.models.user import db
from app.services.alegra_client import AlegraClient
from app.services.invoice_facts import sync_day
from app.services.payment_facts import sync_payments
from app.utils.formatters import ensure_invoice_payments

TODAY = date(2026, 12, 25)
URL = '/api/stores/comparison?start_date=2026-12-22&end_date=2026-12-25'


def _inv(id_, day, total, form='CASH', status='closed', paid=None):
    return {'id': str(id_), 'date': day, 'datetime': f'{day} 15:00:00', 'status': status, 'total': total,
            'totalPaid': (0 if status == 'void' else total) if paid is None else paid, 'paymentForm': form,
            'seller': {'id': '1', 'name': 'RITA'}, 'client': {'id': '1', 'name': 'CF', 'identification': '2'},
            'numberTemplate': {'fullNumber': f'KPC{id_}'},
            'items': [{'id': '9', 'name': 'BLUSA 10 / 1', 'price': total, 'quantity': 1, 'discount': 0, 'total': total}]}


def _receipt(id_, inv, amount, method):
    return {'id': str(id_), 'date': inv['date'], 'type': 'in', 'status': 'open', 'paymentMethod': method,
            'bankAccount': {'name': 'X'}, 'invoices': [{'id': inv['id'], 'date': inv['date'], 'amount': amount}]}


class FakeAlegra:
    """Alegra de mentira: facturas y recibos por día, y registro de qué días se bajaron."""

    def __init__(self):
        a, b = _inv(1, '2026-12-22', 100_000), _inv(2, '2026-12-22', 170_100, 'DEBIT_TRANSFER')
        void = _inv(3, '2026-12-22', 999_999, status='void')
        c, d = _inv(4, '2026-12-23', 80_000, 'DEBIT_CARD'), _inv(5, '2026-12-24', 50_000, 'CREDIT_CARD')
        today = _inv(6, '2026-12-25', 30_000)
        unpaid = _inv(7, '2026-12-23', 20_000, paid=0)
        self.days = {'2026-12-22': [a, b, void], '2026-12-23': [c, unpaid], '2026-12-24': [d], '2026-12-25': [today]}
        self.receipts = [_receipt(10, today, 30_000, 'cash'), _receipt(11, d, 50_000, 'credit-card'),
                         _receipt(12, c, 80_000, 'debit-card'), _receipt(13, b, 60_100, 'cash'),
                         _receipt(14, b, 110_000, 'transfer'), _receipt(15, a, 100_000, 'cash')]
        self.fetched, self.counted, self.fail = [], [], set()

    def by_date(self, day):
        day = str(day)
        self.fetched.append(day)
        if day in self.fail:
            raise AlegraConnectionError('HTTP 503')
        by_inv = {}
        for r in self.receipts:
            for i in r['invoices']:
                by_inv.setdefault(i['id'], []).append({'amount': i['amount'], 'paymentMethod': r['paymentMethod']})
        return ensure_invoice_payments([dict(i) for i in self.days.get(day, [])], by_inv)

    def count(self, day):
        self.counted.append(day)
        return len(self.days.get(day, []))


@pytest.fixture
def alegra(monkeypatch):
    fake = FakeAlegra()
    monkeypatch.setattr(AlegraClient, 'get_invoices_by_date', lambda self, day: fake.by_date(day))
    monkeypatch.setattr(AlegraClient, 'count_invoices', lambda self, day: fake.count(day))
    monkeypatch.setattr(AlegraClient, 'get_payments_page', lambda self, start, limit=30: fake.receipts[start:start + limit])
    monkeypatch.setattr('app.routes.stores.get_colombia_now', lambda: datetime(2026, 12, 25, 15, 0))
    monkeypatch.setattr('app.routes.cash_closing.get_colombia_now', lambda: datetime(2026, 12, 25, 15, 0))
    return fake


@pytest.fixture
def app(tmp_path, monkeypatch, alegra):
    monkeypatch.setenv('ALEGRA_USER_CARRENO', 'carreno@test.com')
    monkeypatch.setenv('ALEGRA_PASS_CARRENO', 'tok')
    monkeypatch.delenv('ALEGRA_USER_PRIMAVERA', raising=False)
    monkeypatch.delenv('ALEGRA_PASS_PRIMAVERA', raising=False)

    class Config(TestingConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{(tmp_path / 'cmp.db').as_posix()}"
        SQLALCHEMY_ENGINE_OPTIONS = {}

    from app import create_app
    return create_app(Config)


def _sales(app, client, url=URL):
    from app.services.jwt_service import JWTService
    with app.app_context():
        token = JWTService.generate_token(1, 'admin@test.com', 'admin', None)
    res = client.get(url, headers={'Authorization': f'Bearer {token}'})
    assert res.status_code == 200, res.get_json()
    return {s['code']: s for s in res.get_json()['stores']}['carreno']['sales']


def _load(app, alegra, synced_at=datetime(2026, 12, 25, 10, 0)):
    """Carga la copia del 22 al 24 (synced_at en UTC: por defecto, 5 am del 25)."""
    with app.app_context():
        client = AlegraClient('carreno@test.com', 'tok', 'https://x')
        for d in (22, 23, 24):
            sync_day(client, 'carreno', date(2026, 12, d))
        sync_payments(client, 'carreno', date(2026, 12, 20))
        InvoiceSyncDay.query.update({'synced_at': synced_at})
        db.session.commit()
    alegra.fetched.clear()


def test_copia_da_lo_mismo_que_alegra_y_solo_pide_hoy(app, client, alegra):
    live = _sales(app, client)
    assert alegra.fetched == ['2026-12-22', '2026-12-23', '2026-12-24', '2026-12-25'] and live['copy_days'] == 0
    _load(app, alegra)
    copy = _sales(app, client)
    assert alegra.fetched == ['2026-12-25'] and alegra.counted == [] and copy['copy_days'] == 3
    assert {k: v for k, v in copy.items() if k != 'copy_days'} == {k: v for k, v in live.items() if k != 'copy_days'}
    assert copy['total'] == 450_100 and copy['voided_invoices'] == 1
    assert {k: v['total'] for k, v in copy['payment_methods'].items()} == {
        'cash': 190_100, 'transfer': 110_000, 'debit-card': 80_000, 'credit-card': 50_000}


def test_dia_con_pagos_incompletos_se_pide_a_alegra(app, client, alegra):
    live = _sales(app, client)
    _load(app, alegra)
    with app.app_context():
        PaymentFact.query.filter_by(payment_id='14').delete()
        db.session.commit()
    sales = _sales(app, client)
    assert alegra.fetched == ['2026-12-22', '2026-12-25']
    assert sales['payment_methods'] == live['payment_methods'] and sales['total'] == live['total']


def test_cargado_la_misma_noche_se_confirma_con_alegra(app, client, alegra):
    # 10 pm del 24 en Colombia: el 22 y 23 ya habían terminado; el 24 no
    _load(app, alegra, synced_at=datetime(2026, 12, 25, 3, 0))
    assert _sales(app, client)['copy_days'] == 3
    assert alegra.counted == ['2026-12-24'] and alegra.fetched == ['2026-12-25']
    # Entró una venta después de la carga: el día se pide completo
    alegra.days['2026-12-24'].append(_inv(8, '2026-12-24', 5_000))
    alegra.fetched.clear()
    sales = _sales(app, client)
    assert alegra.fetched == ['2026-12-24', '2026-12-25'] and sales['total'] == 455_100


def test_cargado_con_la_tienda_abierta_no_se_usa(app, client, alegra):
    _load(app, alegra, synced_at=datetime(2026, 12, 24, 20, 0))   # 3 pm del 24
    assert _sales(app, client)['copy_days'] == 2
    assert alegra.fetched == ['2026-12-24', '2026-12-25']


def test_si_alegra_falla_solo_falta_ese_dia(app, client, alegra):
    _load(app, alegra)
    alegra.fail = {'2026-12-25'}
    sales = _sales(app, client)
    assert sales['available'] is True and sales['failed_days'] == ['2026-12-25'] and sales['total'] == 420_100
    # Si lo único pedido es ese día, la tienda queda no disponible (como siempre)
    assert _sales(app, client, '/api/stores/comparison?start_date=2026-12-25&end_date=2026-12-25')['available'] is False


# ─── Ventas Mensuales (GET /api/monthly_sales) ───────────────────────────────

def _monthly(app, client, start='2026-12-22', end='2026-12-25'):
    from app.services.jwt_service import JWTService
    with app.app_context():
        token = JWTService.generate_token(1, 'admin@test.com', 'admin', None)
    res = client.get(f'/api/monthly_sales?start_date={start}&end_date={end}',
                     headers={'Authorization': f'Bearer {token}'})
    data = res.get_json()
    data.pop('server_timestamp', None)
    return res, data


def test_ventas_mensuales_igual_que_alegra_con_detalle_de_anuladas(app, client, alegra):
    alegra.days['2026-12-22'][2]['client']['name'] = 'CLIENTE ANULADA'
    _, live = _monthly(app, client)
    _load(app, alegra)
    _, copy = _monthly(app, client)
    assert alegra.fetched == ['2026-12-25']
    assert copy == live
    assert copy['total_vendido']['total'] == 450_100
    row = copy['voided_invoices']['voided_summary'][0]
    assert (row['number'], row['client_name'], row['total']) == ('KPC3', 'CLIENTE ANULADA', 999_999)


def test_ventas_mensuales_avisa_el_dia_que_alegra_no_entrego(app, client, alegra):
    _load(app, alegra)
    alegra.fail = {'2026-12-25'}
    res, data = _monthly(app, client)
    assert res.status_code == 200 and data['total_vendido']['total'] == 420_100
    assert res.headers['X-Alegra-Failed-Days'] == '2026-12-25'
    # Si solo se pidió ese día, el error de siempre
    assert _monthly(app, client, '2026-12-25', '2026-12-25')[0].status_code == 502


def test_ventas_mensuales_si_la_copia_falla_usa_alegra(app, client, alegra, monkeypatch):
    _, live = _monthly(app, client)
    _load(app, alegra)
    monkeypatch.setattr('app.services.comparison_sales.stored_days',
                        lambda *a: (_ for _ in ()).throw(RuntimeError('base caída')))
    _, data = _monthly(app, client)
    assert data == live and len(alegra.fetched) == 4

"""
Tests del pago de facturas de recompra (Cuentas Recompras → "Facturas por
pagar", app/services/repurchase_bills.py): ver las facturas de proveedor
pendientes con sus prendas, pagarlas en Alegra (un egreso por factura desde
la cuenta de efectivo de la tienda) sin pagar dos veces, y guardar el lote.

Facturas con el formato REAL de /api/v1/bills (Carreño 617-620 del 16-nov y
611 pagada con el egreso 1835 desde "EFECTIVO" id 12; Primavera 6-10 del
15-nov, pagadas antes desde "Efectivo POS - Terminal Terminal 1").
Base SQLite temporal, sin red.
"""
import copy
from datetime import date

import pytest

from app.config import TestingConfig
from app.exceptions import AlegraConnectionError

TODAY = date(2026, 11, 22)
KOAJ = {'id': '2', 'name': 'KOAJ'}
CONSUMIDOR = {'id': '1', 'name': 'Consumidor Final'}


@pytest.fixture
def app(tmp_path):
    class RepurchaseBillsTestConfig(TestingConfig):
        SQLALCHEMY_DATABASE_URI = f"sqlite:///{(tmp_path / 'repurchase_bills.db').as_posix()}"
        SQLALCHEMY_ENGINE_OPTIONS = {}

    from app import create_app
    return create_app(RepurchaseBillsTestConfig)


def _headers(app, user_id, role, store=None):
    from app.services.jwt_service import JWTService
    with app.app_context():
        token = JWTService.generate_token(user_id, f'{role}{user_id}@test.com', role, None)
    return {'Authorization': f'Bearer {token}', **({'X-Store': store} if store else {})}


def bitem(item_id, name, price, qty):
    return {'id': item_id, 'name': name, 'price': price, 'discount': 0, 'observations': '', 'description': '',
            'tax': None, 'quantity': qty, 'subtotal': price * qty, 'total': price * qty}


def bill(id_, day, items, status='open', provider=KOAJ, paid=0):
    total = sum(i['price'] * i['quantity'] for i in items)
    return {'id': str(id_), 'date': day, 'dueDate': day, 'status': status, 'provider': provider,
            'numberTemplate': {'number': str(id_), 'fullNumber': str(id_)},
            'total': total, 'totalPaid': paid, 'balance': total - paid, 'decimalPrecision': 0,
            'warehouse': {'id': '1', 'name': 'Principal'}, 'type': 'bill', 'payments': [],
            'purchases': {'items': items}}


CARRENO_BILLS = [
    bill(611, '2026-09-29', [bitem('825', 'GORRA 39900 / 105039900', 39900, 23)], status='closed', paid=917700),
    bill(616, '2026-10-26', [bitem('900', 'JEAN 119900 / 105224119908', 119900, 10)]),        # fuera del periodo
    bill(617, '2026-11-16', [bitem('825', 'GORRA 39900 / 105039900', 39900, 20),
                             bitem('829', 'MEDIAS 7900 / 10487900', 7900, 100)]),
    bill(618, '2026-11-16', [bitem('1820', 'JEAN MUJER 119900 / 105224119908', 119900, 5)]),
    bill(619, '2026-11-16', [bitem('1749', 'MEDIAS 10000 / 104810000', 10000, 0),             # renglón vacío
                             bitem('1643', 'CAMISETA NIÑA 39900 / 1054399004', 39900, 3)]),
]
CARRENO_ACCOUNTS = [
    {'id': '12', 'name': 'EFECTIVO', 'type': 'bank', 'status': 'active'},
    {'id': '9', 'name': 'Efectivo POS - Terminal Terminal 1', 'type': 'cash', 'status': 'active'},
    {'id': '1', 'name': 'Caja chica', 'type': 'cash', 'status': 'active'},
]
PRIMAVERA_BILLS = [bill(6, '2026-11-15', [bitem('50', 'BUZO 59900 / 105485992', 59900, 4)], provider=CONSUMIDOR)]
PRIMAVERA_ACCOUNTS = [
    {'id': '3', 'name': 'Efectivo POS - Terminal Terminal 1', 'type': 'cash', 'status': 'active'},
    {'id': '1', 'name': 'Caja chica', 'type': 'cash', 'status': 'active'},
]


class FakeAlegra:
    def __init__(self, bills, accounts):
        self.bills = {b['id']: copy.deepcopy(b) for b in bills}
        self.accounts = accounts
        self.payments = []
        self.fail = {}     # bill_id -> 'timeout_created' | 'timeout' | 'rejected'

    def get_open_bills(self, start, end):
        return [copy.deepcopy(b) for b in self.bills.values()
                if b['status'] == 'open' and start <= b['date'] <= end]

    def get_bill(self, bill_id):
        return copy.deepcopy(self.bills[str(bill_id)])

    def get_bank_accounts(self):
        return self.accounts

    def _apply(self, payload):
        n = 1835 + len(self.payments) + 1
        self.payments.append(payload)
        for line in payload['bills']:
            b = self.bills[line['id']]
            b['totalPaid'] += line['amount']
            b['balance'] = b['total'] - b['totalPaid']
            b['payments'].append({'id': str(16342 + n), 'number': str(n), 'amount': line['amount'], 'status': 'open'})
            if b['balance'] <= 0:
                b['status'] = 'closed'
        return {'id': str(16342 + n), 'number': str(n), 'type': 'out',
                'numberTemplate': {'number': str(n), 'fullNumber': str(n)}}

    def create_payment(self, payload):
        bill_id = payload['bills'][0]['id']
        mode = self.fail.pop(bill_id, None)
        if mode == 'timeout_created':
            self._apply(payload)      # Alegra sí lo creó, pero no respondió
            raise AlegraConnectionError('No se pudo conectar con Alegra: timeout')
        if mode == 'timeout':
            raise AlegraConnectionError('No se pudo conectar con Alegra: timeout')
        if mode == 'rejected':
            raise AlegraConnectionError('Alegra no aceptó el pago (HTTP 400)',
                                        details={'status_code': 400, 'response': {'message': 'cuenta inválida'}})
        return self._apply(payload)


@pytest.fixture
def fakes(monkeypatch):
    from app.routes import repurchase_bills as routes
    stores = {'carreno': FakeAlegra(CARRENO_BILLS, CARRENO_ACCOUNTS),
              'primavera': FakeAlegra(PRIMAVERA_BILLS, PRIMAVERA_ACCOUNTS)}
    monkeypatch.setattr(routes, 'get_alegra_client', lambda code=None: stores[code])
    monkeypatch.setattr(routes, '_today', lambda: TODAY)
    return stores


def _open(client, app, store=None, **params):
    return client.get('/api/repurchase-bills/open', query_string=params, headers=_headers(app, 1, 'admin', store))


def _pay(client, app, ids, store=None, **extra):
    return client.post('/api/repurchase-bills/pay', headers=_headers(app, 1, 'admin', store),
                       json={'bill_ids': ids, **extra})


def test_lista_las_pendientes_del_mes_con_prendas_y_total(app, client, fakes):
    res = _open(client, app)
    assert res.status_code == 200, res.get_json()
    data = res.get_json()
    assert data['period'] == {'start': '2026-11-01', 'end': '2026-11-22'}   # por defecto: el mes a hoy
    assert data['payment_account'] == 'EFECTIVO'
    assert [(b['number'], b['units'], b['total'], b['balance']) for b in data['bills']] == [
        ('617', 120, 1588000, 1588000), ('618', 5, 599500, 599500), ('619', 3, 119700, 119700)]
    assert data['totals'] == {'bills': 3, 'units': 128, 'amount': 2307200, 'balance': 2307200}
    assert data['bills'][0]['items'][1] == {'name': 'MEDIAS 7900 / 10487900', 'quantity': 100, 'price': 7900, 'total': 790000}
    # Con el periodo ampliado aparece la de octubre (las cerradas nunca)
    wide = _open(client, app, start='2026-09-01', end='2026-11-22').get_json()
    assert [b['number'] for b in wide['bills']] == ['616', '617', '618', '619']
    assert _open(client, app, start='2026-11-30', end='2026-11-01').status_code == 400
    assert fakes['carreno'].payments == []


def test_pagar_un_egreso_por_factura_desde_efectivo_y_guardar_el_lote(app, client, fakes):
    res = _pay(client, app, ['617', '618', '619'], counted_units=126, notes='Llegó la caja')
    assert res.status_code == 200, res.get_json()
    batch = res.get_json()['batch']
    assert res.get_json()['success'] is True
    assert batch['status'] == 'pagado' and batch['bank_account_name'] == 'EFECTIVO'
    assert (batch['paid_bills'], batch['total_units'], batch['total_amount'], batch['paid_amount']) == (3, 128, 2307200, 2307200)
    assert (batch['counted_units'], batch['units_difference'], batch['notes']) == (126, -2, 'Llegó la caja')
    assert [(b['number'], b['status'], b['payment_number']) for b in batch['bills']] == [
        ('617', 'pagada', '1836'), ('618', 'pagada', '1837'), ('619', 'pagada', '1838')]

    sent = fakes['carreno'].payments
    assert len(sent) == 3
    assert {k: v for k, v in sent[0].items() if k != 'observations'} == {
        'date': '2026-11-22', 'type': 'out', 'paymentMethod': 'cash', 'bankAccount': {'id': '12'},
        'client': {'id': '2'}, 'bills': [{'id': '617', 'amount': 1588000}]}
    assert sent[0]['observations'].startswith(f"[KOAJ-RB-{batch['id']}]")
    # Quedan en cero: la lista ya no las muestra
    assert _open(client, app).get_json()['bills'] == []
    hist = client.get('/api/repurchase-bills/batches?year=2026&month=11', headers=_headers(app, 1, 'admin')).get_json()
    assert hist['totals'] == {'bills': 3, 'units': 128, 'amount': 2307200}


def test_no_paga_dos_veces_ni_facturas_fuera_del_periodo(app, client, fakes):
    assert _pay(client, app, ['617']).get_json()['batch']['status'] == 'pagado'
    res = _pay(client, app, ['617', '618', '616'])            # 617 ya pagada, 616 es de octubre
    batch = res.get_json()['batch']
    assert [(b['number'], b['status']) for b in batch['bills']] == [('617', 'ya_pagada'), ('618', 'pagada'), ('616', 'error')]
    assert 'periodo' in batch['bills'][2]['error']
    assert batch['status'] == 'parcial' and batch['paid_bills'] == 1 and batch['total_units'] == 5
    assert res.get_json()['success'] is False
    assert [p['bills'][0]['id'] for p in fakes['carreno'].payments] == ['617', '618']
    assert _pay(client, app, []).status_code == 400


def test_alegra_no_responde_pero_si_pago_no_duplica(app, client, fakes):
    fakes['carreno'].fail = {'617': 'timeout_created', '618': 'timeout', '619': 'rejected'}
    batch = _pay(client, app, ['617', '618', '619']).get_json()['batch']
    assert [(b['number'], b['status']) for b in batch['bills']] == [('617', 'pagada'), ('618', 'error'), ('619', 'error')]
    assert 'cuenta inválida' in batch['bills'][2]['error']
    assert batch['status'] == 'parcial' and batch['total_units'] == 120
    # Reintento: 617 ya está en cero (no se paga otra vez), las otras dos sí
    retry = _pay(client, app, ['617', '618', '619']).get_json()['batch']
    assert [b['status'] for b in retry['bills']] == ['ya_pagada', 'pagada', 'pagada']
    assert sorted(p['bills'][0]['id'] for p in fakes['carreno'].payments) == ['617', '618', '619']


def test_primavera_paga_desde_su_caja_y_cada_tienda_ve_lo_suyo(app, client, fakes):
    data = _open(client, app, 'primavera').get_json()
    assert data['payment_account'] == 'Efectivo POS - Terminal Terminal 1'
    assert [(b['number'], b['provider_name'], b['units']) for b in data['bills']] == [('6', 'Consumidor Final', 4)]
    batch = _pay(client, app, ['6'], 'primavera').get_json()['batch']
    assert batch['status'] == 'pagado' and batch['bank_account_name'] == 'Efectivo POS - Terminal Terminal 1'
    assert fakes['primavera'].payments[0]['bankAccount'] == {'id': '3'}
    assert fakes['primavera'].payments[0]['client'] == {'id': '1'}
    assert fakes['carreno'].payments == []
    carreno_hist = client.get('/api/repurchase-bills/batches', headers=_headers(app, 1, 'admin')).get_json()
    assert carreno_hist['batches'] == []


def test_sin_la_cuenta_de_efectivo_no_paga_nada(app, client, fakes):
    fakes['carreno'].accounts = [{'id': '1', 'name': 'Caja chica', 'status': 'active'}]
    res = _pay(client, app, ['617'])
    assert res.status_code == 400 and 'EFECTIVO' in res.get_json()['message']
    assert fakes['carreno'].payments == []
    assert client.get('/api/repurchase-bills/batches', headers=_headers(app, 1, 'admin')).get_json()['batches'] == []


def test_permisos_y_conteo_de_la_tienda(app, client, fakes):
    assert client.get('/api/repurchase-bills/open', headers=_headers(app, 2, 'sales')).status_code == 403
    assert client.get('/api/repurchase-bills/open', headers=_headers(app, 3, 'viewer')).status_code == 200
    assert client.post('/api/repurchase-bills/pay', headers=_headers(app, 3, 'viewer'),
                       json={'bill_ids': ['617']}).status_code == 403
    assert fakes['carreno'].payments == []

    batch = _pay(client, app, ['618']).get_json()['batch']
    assert batch['counted_units'] is None and batch['units_difference'] is None
    url = f"/api/repurchase-bills/batches/{batch['id']}"
    res = client.put(url, headers=_headers(app, 1, 'admin'), json={'counted_units': 5, 'notes': 'Completo'})
    assert res.get_json()['batch']['units_difference'] == 0
    assert client.put(url, headers=_headers(app, 1, 'admin'), json={'counted_units': -1}).status_code == 400
    assert client.put(url, headers=_headers(app, 1, 'admin', 'primavera'), json={'counted_units': 1}).status_code == 404


def test_cliente_alegra_filtra_abiertas_del_periodo():
    from app.services.alegra_client import AlegraClient
    c = AlegraClient('u', 'p', 'https://alegra.test/api/v1')
    pages = [[bill(620, '2026-11-16', []), bill(612, '2026-10-26', []),
              bill(611, '2026-11-01', [], status='closed'), bill(213, '2024-12-29', [])]]
    calls = []

    def fake_get_json(url, params=None, what=''):
        calls.append(params)
        return pages[0] if params['start'] == 0 else []

    c._get_json = fake_get_json
    assert [b['id'] for b in c.get_open_bills('2026-11-01', '2026-11-22')] == ['620']
    assert calls[0]['status'] == 'open' and calls[0]['limit'] == 30

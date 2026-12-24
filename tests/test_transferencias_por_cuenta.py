"""
Transferencias separadas por cuenta en la preconsulta del cierre. Alegra pone
DEBIT_TRANSFER en la factura sea QR, Nequi o Addi; la cuenta solo viene en el
recibo. Ventas reales por transferencia de Carreño del 9-dic-2026.
"""
import inspect

import pytest

from app.routes import cash_closing
from app.services import invoice_receipts
from app.services.alegra_client import AlegraClient
from app.services.cash_calculator import calcular_totales_metodos_pago, validar_cierre
from app.services.payment_facts import transfer_breakdown
from app.utils.formatters import ensure_invoice_payments

DAY = '2026-12-09'
# (id, número, cuenta del recibo, valor)
SALES = [('13668', 'KPC5096', 'QR', 129900), ('13667', 'KPC5095', 'NEQUI', 44900),
         ('13665', '8572', 'QR', 119900), ('13660', '8569', 'NEQUI', 109900),
         ('13658', '8567', 'NEQUI', 36900), ('13656', '8565', 'QR', 49900)]


def _inv(inv_id, number, paid, form='DEBIT_TRANSFER', status='closed'):
    return {'id': inv_id, 'numberTemplate': {'fullNumber': number}, 'date': DAY, 'status': status,
            'paymentForm': form, 'total': paid, 'totalPaid': paid, 'balance': 0}


def _receipt(inv_id, bank, amount, method='transfer'):
    return {'id': f'r{inv_id}{method}', 'date': DAY, 'type': 'in', 'status': 'open', 'paymentMethod': method,
            'bankAccount': bank, 'invoices': [{'id': inv_id, 'date': DAY, 'amount': amount}]}


INVOICES = [_inv(i, n, v) for i, n, _, v in SALES]
RECEIPTS = [_receipt(i, {'id': '1', 'name': b}, v) for i, _, b, v in SALES]


def _load(invoices, receipts):
    invoice_receipts.clear_cache()
    got = invoice_receipts.receipts_by_invoice_for_date(
        lambda start, limit: receipts[start:start + limit], 'carreno', DAY, DAY)
    return ensure_invoice_payments([dict(i) for i in invoices], got)


def _by_key(invoices):
    return {d['key']: d['total'] for d in transfer_breakdown(invoices)}


def _transfer_total(invoices):
    return AlegraClient('x', 'y', 'https://api.alegra.com/api/v1').process_invoices(invoices)['totals']['transfer']


def test_separa_qr_y_nequi_y_suma_igual_que_el_total():
    invoices = _load(INVOICES, RECEIPTS)
    assert _by_key(invoices) == {'qr': 299700, 'nequi': 191700}
    assert _transfer_total(invoices) == 299700 + 191700


def test_pago_mixto_solo_cuenta_la_parte_por_transferencia():
    invoices = _load([_inv('1', 'K1', 170100)], [
        _receipt('1', {'name': 'Efectivo POS - Terminal Terminal 1'}, 60100, 'cash'),
        _receipt('1', {'name': 'ADDI'}, 110000)])
    assert _by_key(invoices) == {'addi': 110000}


def test_lo_que_no_trae_cuenta_no_se_adivina():
    # Sin recibos (Alegra falló o día viejo) y una transferencia registrada en una caja
    assert _by_key(ensure_invoice_payments([dict(i) for i in INVOICES])) == {'sin_identificar': 491400}
    invoices = _load([_inv('1', 'K1', 5000), _inv('2', 'K2', 7000)],
                     [_receipt('1', {'name': 'Caja general'}, 5000), _receipt('2', None, 7000)])
    assert _by_key(invoices) == {'sin_identificar': 12000}
    assert transfer_breakdown([]) == []


@pytest.fixture
def preconsulta(app, monkeypatch):
    def run(invoices):
        class Fake(AlegraClient):
            def get_invoices_by_date(self, date):
                return invoices
        monkeypatch.setattr(cash_closing, 'get_alegra_client', lambda *a: Fake('x', 'y', 'https://x'))
        monkeypatch.setattr(cash_closing, 'get_alegra_credentials', lambda *a: ('x', 'y'))
        monkeypatch.setattr(cash_closing, 'get_current_store', lambda: 'carreno')
        with app.test_request_context(f'/api/preconsulta?date={DAY}'):
            response, status = inspect.unwrap(cash_closing.preconsulta_alegra)()
            assert status == 200
            return response.get_json()
    return run


def test_preconsulta_trae_el_detalle_sin_anuladas(preconsulta):
    void = _inv('9', 'K9', 999000, status='void')
    void['payments'] = [{'amount': 999000, 'paymentMethod': 'transfer', 'bankAccount': 'NEQUI'}]
    t = preconsulta(_load(INVOICES, RECEIPTS) + [void])['totales']['transferencia']
    assert t['total'] == 491400
    assert t['detalle'] == [
        {'key': 'qr', 'label': 'QR', 'total': 299700, 'formatted': '$299.700'},
        {'key': 'nequi', 'label': 'Nequi', 'total': 191700, 'formatted': '$191.700'}]


# --- Aviso por cuenta al enviar el cierre ---

def _validate(monkeypatch, registered, invoices=None):
    """Cierre completo por transferencias: resumen de Alegra + validación."""
    client = AlegraClient('x', 'y', 'https://x')
    loaded = _load(INVOICES, RECEIPTS) if invoices is None else invoices
    monkeypatch.setattr(client, 'get_invoices_by_date', lambda date: loaded)
    return validar_cierre(client.get_sales_summary(DAY), calcular_totales_metodos_pago(registered))


def test_nequi_escrito_en_qr_avisa_pero_no_bloquea(monkeypatch):
    v = _validate(monkeypatch, {'qr_julieth': 491400})          # la suma cuadra, el reparto no
    t = v['transferencias_por_cuenta']
    assert v['validation_status'] == 'success' and v['cierre_validado']
    assert t['avisar']
    assert {c['key']: c['diferencia'] for c in t['cuentas']} == {
        'qr': 191700, 'nequi': -191700, 'daviplata': 0, 'addi': 0}


def test_bien_registrado_no_avisa(monkeypatch):
    v = _validate(monkeypatch, {'qr_julieth': 299700, 'nequi_luz_helena': 191700})
    assert v['validation_status'] == 'success' and not v['transferencias_por_cuenta']['avisar']


def test_lo_que_alegra_deja_en_caja_general_no_dispara_el_aviso(monkeypatch):
    # Primavera: la parte QR de un pago combinado queda en "Caja general"
    invoices = _load([_inv('1', '275', 99900), _inv('2', 'KPV80', 131700)], [
        _receipt('1', {'name': 'Efectivo POS - Terminal Terminal 1'}, 39900, 'cash'),
        _receipt('1', {'name': 'Caja general'}, 60000), _receipt('2', {'name': 'NEQUI'}, 131700)])
    ok = _validate(monkeypatch, {'qr_julieth': 60000, 'nequi_luz_helena': 131700}, invoices)
    assert not ok['transferencias_por_cuenta']['avisar']
    assert ok['transferencias_por_cuenta']['sin_cuenta'] == 60000
    # Pero lo que Alegra sí ubicó en Nequi no puede faltar
    bad = _validate(monkeypatch, {'qr_julieth': 191700}, invoices)
    assert bad['transferencias_por_cuenta']['avisar']


def test_sin_recibos_no_avisa(monkeypatch):
    invoices = ensure_invoice_payments([dict(i) for i in INVOICES])
    assert not _validate(monkeypatch, {'qr_julieth': 491400}, invoices)['transferencias_por_cuenta']['avisar']


def test_datos_de_alegra_sin_detalle_no_rompen_la_validacion():
    v = validar_cierre({'results': {'transfer': {'total': 1000}}}, calcular_totales_metodos_pago({'qr_julieth': 1000}))
    assert v['transferencias_por_cuenta'] is None and v['validation_status'] == 'success'

"""
Pago de facturas de recompra (Cuentas Recompras → "Facturas por pagar"), por
tienda. Ver app/services/repurchase_bills.py.

La ropa se compra en Bogotá y se sube a Alegra como facturas de proveedor
(quedan en "Cuentas por pagar"). Con un clic el admin ve cuántas prendas y
cuánta plata suman las facturas pendientes del periodo (el dato que se le
pasa a la tienda para que cuente lo que llega) y las paga en Alegra: un
egreso por factura desde la cuenta de efectivo de la tienda
(stores.get_bill_payment_account). Cada clic queda guardado como un lote.

NO mueve las cuentas de la plataforma ni el saldo de Jhonatan: el total de
estas facturas está al precio de VENTA (no es lo que se gastó).

Estados del lote:
  pagando  -> se están creando los pagos en Alegra
  pagado   -> todas las facturas quedaron pagadas
  parcial  -> algunas se pagaron y otras no (ver `error` de cada una)
  fallido  -> no se pudo pagar ninguna
Estado de cada factura (bills[].status): pendiente, pagada, ya_pagada
(alguien la pagó antes en Alegra: no se paga otra vez), error.
"""
import json
from datetime import datetime

from app.models.user import db
from app.models.store_scoped import StoreScopedMixin

BATCH_STATUSES = ('pagando', 'pagado', 'parcial', 'fallido')


class RepurchaseBillBatch(StoreScopedMixin, db.Model):
    __tablename__ = 'repurchase_bill_batches'

    id = db.Column(db.Integer, primary_key=True)
    status = db.Column(db.String(20), nullable=False, default='pagando', index=True)
    payment_date = db.Column(db.Date, nullable=False, index=True)   # día Colombia del pago en Alegra
    period_start = db.Column(db.Date, nullable=False)               # periodo consultado
    period_end = db.Column(db.Date, nullable=False)
    bank_account_id = db.Column(db.String(30), nullable=True)
    bank_account_name = db.Column(db.String(120), nullable=True)

    # [{id, number, date, provider_id, provider_name, units, total, balance,
    #   status, payment_id, payment_number, error}]
    bills_json = db.Column(db.Text, nullable=False, default='[]')

    # Totales de las facturas pagadas en este lote
    paid_bills = db.Column(db.Integer, nullable=False, default=0)
    total_units = db.Column(db.Integer, nullable=False, default=0)
    total_amount = db.Column(db.Float, nullable=False, default=0)   # suma de los totales de las facturas
    paid_amount = db.Column(db.Float, nullable=False, default=0)    # lo que se pagó ahora (saldo pendiente)

    # Lo que contó la tienda al recibir (opcional, se puede escribir después)
    counted_units = db.Column(db.Integer, nullable=True)
    notes = db.Column(db.Text, nullable=True)

    created_by = db.Column(db.Integer, db.ForeignKey('users.id'), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)
    updated_at = db.Column(db.DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    creator = db.relationship('User', foreign_keys=[created_by], lazy='joined')

    @property
    def bills(self):
        return json.loads(self.bills_json or '[]')

    @bills.setter
    def bills(self, value):
        self.bills_json = json.dumps(value, ensure_ascii=False)

    @property
    def units_difference(self):
        """Prendas contadas en la tienda − prendas de las facturas (None si no se ha contado)."""
        if self.counted_units is None:
            return None
        return self.counted_units - self.total_units

    def to_dict(self):
        return {
            'id': self.id,
            'status': self.status,
            'payment_date': self.payment_date.isoformat() if self.payment_date else None,
            'period_start': self.period_start.isoformat() if self.period_start else None,
            'period_end': self.period_end.isoformat() if self.period_end else None,
            'bank_account_id': self.bank_account_id,
            'bank_account_name': self.bank_account_name,
            'bills': self.bills,
            'paid_bills': self.paid_bills,
            'total_units': self.total_units,
            'total_amount': self.total_amount,
            'paid_amount': self.paid_amount,
            'counted_units': self.counted_units,
            'units_difference': self.units_difference,
            'notes': self.notes,
            'created_by_name': self.creator.name if self.creator else None,
            'created_at': self.created_at.isoformat() + 'Z' if self.created_at else None,
        }

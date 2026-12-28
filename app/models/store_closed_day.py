"""
Días en que la tienda no abrió (2026-12-28), por tienda.

El aviso "No se registró el cierre de caja del <día>" (GET
/api/cash_closing/pending-dates) se quedaba para siempre en un día sin venta
(ej. 25-dic). El admin lo marca como "Ese día no se abrió" y el aviso deja de
pedirlo; si se marcó por error, se quita la marca y vuelve a pedirse.

Solo afecta el aviso: no toca cuentas, ventas ni Alegra. Si después se hace
el cierre de ese día, el cierre cuenta igual (la marca ya no importa).
"""
from datetime import datetime

from app.models.user import db
from app.models.store_scoped import StoreScopedMixin


class StoreClosedDay(StoreScopedMixin, db.Model):
    __tablename__ = 'store_closed_days'
    __table_args__ = (db.UniqueConstraint('store_code', 'day', name='uq_store_closed_day'),)

    id = db.Column(db.Integer, primary_key=True)
    day = db.Column(db.Date, nullable=False, index=True)
    created_by = db.Column(db.Integer, nullable=True)
    created_at = db.Column(db.DateTime, nullable=False, default=datetime.utcnow)

    def to_dict(self):
        return {'date': self.day.isoformat(), 'created_by': self.created_by,
                'created_at': self.created_at.isoformat() + 'Z' if self.created_at else None}

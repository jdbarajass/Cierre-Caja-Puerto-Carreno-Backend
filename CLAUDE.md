# Cierre-Caja-Puerto-Carreno-Backend

API Flask del sistema de cierre de caja KOAJ (Render, Postgres). Ver `README.md` (estructura), `QUICKSTART.md`, `TROUBLESHOOTING.md` y `CHANGELOG.md` (historia y decisiones por fase).

## Despliegue y reglas
- Render **no** despliega solo: después de cada push hay que hacer **Manual Deploy**. Las tablas nuevas las crea `db.create_all()` al arrancar; las migraciones de columnas viven en `app/__init__.py`.
- **Varias consultas a la vez** (`gunicorn.conf.py`: 2 procesos × 4 hilos, se carga con cualquier comando de arranque): nada de estado global sin candado, y todo cambio de `Account.balance` lee la cuenta con `populate_existing().with_for_update()` (ordenado por id si son varias).
- El repo es **público**: nunca escribir contraseñas, tokens ni cadenas de conexión en código ni documentación (variables de entorno, ver `.env.example`; los scripts las piden por consola).
- `tests/` solo tiene tests automáticos sin red. Los scripts que llaman a un servidor real van en `scripts/manual/` (no se llaman `test_*.py`). El `.gitignore` ignora `test_*.py`: los tests nuevos se agregan con `git add -f`.
- **Hora Colombia**: Render corre en UTC. Para "hoy" o "ahora" usar siempre `get_colombia_now()` (`app/utils/timezone.py`), nunca `datetime.now()`, `date.today()` ni `utcnow().date()` (después de las 7 pm ya serían "mañana"). `created_at` se guarda en UTC sin zona.
- **Cron** (`.github/workflows/daily-accounts-sync.yml`, GitHub lo programa en UTC = Colombia + 5 h): 10 pm Colombia (`0 3`) completo y 5 am (`0 10`) solo cierres. GitHub puede atrasar muchas horas o saltarse una corrida (dic-2026: corrió a la 1:25 pm y 6:40 pm del día siguiente): lo que dependa del día debe calcularlo el backend con la hora Colombia del momento. **Último recurso** (`app/services/closing_auto_sync.py`): en cualquier petición, desde las 6 am y como mucho cada 5 min, pasa a Cuentas los cierres exitosos de días anteriores de las dos tiendas (`AUTO_SYNC_CLOSINGS`, apagado en `TestingConfig`). **Corrida completa una vez por día** (`app/services/nightly_run.py`): copia de facturas y alertas dejan marca por tienda (`nightly_facts_day`, `nightly_alerts_day`); los cron mandan `only_if_pending` y el último recurso hace la de ayer en un hilo aparte si nadie la hizo. Cualquier paso nuevo del cron debe entrar a esa misma lógica (marca + `only_if_pending` + `start_pending_full_runs`).
- **Pasar un cierre a Cuentas** (`_credit_closing_once` en `app/routes/accounts.py`, 2026-12-28): la marca de sincronizado y los movimientos van en UN commit, con el cierre leído `FOR UPDATE` (bug del 26-dic: marcado sin sumar nada). Nunca volver a separarlos. Un cierre sincronizado sin movimientos sale en `sync-status.orphaned` y se repara con `sync-daily` + `date`. Días que no abrió la tienda: `store_closed_days` (`POST /api/cash_closing/closed-days`, solo admin), los excluye `pending-dates`.
- Correr tests: `venv/Scripts/python.exe -m pytest -q`. En el PC de la entidad (WMI de Windows colgado) Python se cuelga al importar SQLAlchemy: ver TROUBLESHOOTING.md ("Python / pytest se cuelgan al arrancar").

## Multi-tienda
`app/stores.py`: tienda activa por header `X-Store`, credenciales de Alegra por tienda (`ALEGRA_USER_<TIENDA>` / `ALEGRA_PASS_<TIENDA>`), `StoreScopedMixin` para modelos por tienda. Toda tabla o dato nuevo debe decidir si es por tienda o compartido.

## Contraseña de Cuentas (admin de solo lectura)
- `app/services/cuentas_lock.py` (2026-12-25): el rol `viewer` recibe 423 en los blueprints de `PROTECTED_BLUEPRINTS` sin el pase `X-Cuentas-Token` (`POST /auth/cuentas-unlock`, contraseña en `CUENTAS_PASSWORD`). Blueprint nuevo de Cuentas: agregarlo ahí. Dato de Cuentas mostrado en otra pantalla: revisar `is_locked_for` (ejemplo: `/api/stores/comparison`).

## Dashboard de clientes (Estadísticas → Clientes)
- `app/services/customer_insights.py` + `app/routes/customer_insights.py`: `GET /api/analytics/customers/summary` e `/inactive` (solo admin, por tienda). Documentado en `ANALYTICS_API_DOCUMENTATION.md` (sección 8).
- **Dos fuentes:**
  - `source='facts'`: si todos los días cerrados del periodo están en `invoice_facts`, se calcula con ellos + las ventas de hoy en vivo. Trae % con cliente por vendedora, descuentos (cliente, vendedora, equipo, facturas) y cédula.
  - `source='report'`: si falta algún día, reporte agregado `/api/v1/reports/sales-by-client`. **Límites verificados de /api/v1**: el monto viene en `total` (no `afterTaxes`), no trae cédula ni descuento y **no filtra por vendedora**. reports-api v2 (la web de Alegra) no acepta Basic (401).
  - Clientes nuevos/recurrentes e inactivas siempre usan el reporte (miran compras anteriores a 2026).
- **Facturas guardadas** (`app/models/invoice_fact.py`, `app/services/invoice_facts.py`, `app/routes/invoice_facts.py`): resumen de cada factura por tienda desde el 1-ene-2026, cargado con `AlegraClient.get_invoices_by_date`. Un día se reemplaza completo; si Alegra falla no se borra nada; una sola carga a la vez por tienda (`pg_try_advisory_lock` → 409). El cron de las 9 pm (`.github/workflows/daily-accounts-sync.yml`) recarga los últimos 3 días + 31 faltantes por noche.
- **Prendas guardadas** (`InvoiceItemFact`, Estadísticas → Prendas): se llenan en el mismo `sync_day`; `invoice_sync_days.items_synced` marca los días con prendas (los viejos se completan en las tandas sin afectar al dashboard de clientes, que solo mira `missing_days`). Indicadores en `app/services/garment_insights.py` (`/api/analytics/garments/summary` y `/stock`); la BOLSA PAPEL no cuenta. Plan y estado de Estadísticas: `docs/PLAN_ESTADISTICAS.md`.
- **Llegadas** (Estadísticas → Llegadas, Fase D1): `app/models/purchase_fact.py`, `app/services/purchase_facts.py`, `app/routes/arrivals.py`. Compras de mercancía (`/bills`) desde el 1-ene-2026, recargadas completas con la carga de facturas. La compra está al precio de VENTA (no costo).
- **Día y hora** (Fase D2): `app/services/sales_patterns.py`, `app/routes/sales_patterns.py`; usa `invoice_facts.hour`. `invoice_sync_days.fact_version` < `FACT_VERSION` = el día se recarga en las tandas (subir la versión cuando se agregue un dato nuevo a la copia).
- **Metas por vendedora** (Fase D3): `app/services/seller_goals.py`, `app/routes/seller_goals.py`, modelo `SellerGoal` (solo ajustes del admin). Automática = mismo mes del año anterior +15 % repartida por los 3 meses anteriores. Distinta de la meta del cierre de caja (+25 %).
- **Alertas diarias** (Fase D4): `app/services/daily_alerts.py`, `app/routes/daily_alerts.py`, modelo `DailyAlert`; las calcula el cron de las 9 pm (paso "Calcular alertas del día") y se ven en el Dashboard del admin.
- **Comparativo de tiendas y Ventas Mensuales** (`app/services/comparison_sales.py`, 2026-12-25): días cerrados desde la copia (`InvoiceFact` + `PaymentFact`), solo si los recibos de cada factura suman lo pagado; el resto en vivo. `stored_days` usa base de datos (hilo del request); `sales_invoices` corre en hilos.
- Al simular Alegra en tests, copiar el formato **real de /api/v1** (no el del conector MCP / reports-api v2): ese error dejó los montos en $0 en producción.

## Cuentas diarias (reemplazo del Excel KOAJ_CARRENO2026.xlsx)
- Plan, análisis del Excel, criterio contable y estado por fase: **`docs/PLAN_CUENTAS_DIARIAS.md`** (leerlo antes de seguir con la Fase 2).
- Fase 1 (Gastos): `app/models/expense.py`, `app/routes/expenses.py`, `tests/test_expenses.py`. `account_mode='caja'` = salió de la caja del día (el cierre ya lo descontó de EFECTIVO: no restar otra vez).
- Fase 2 (Mes): `app/models/month_sheet.py`, `app/services/payment_facts.py` (recibos de Alegra → 10 medios, festivos, llegada datáfono/Addi), `app/services/month_sheet.py`, `app/routes/month_sheet.py`, `tests/test_month_sheet.py`. Los pagos se cargan dentro de `invoice-facts/sync` (cron 9 pm).
- Fase 3 (Año): `app/models/monthly_summary.py`, `app/services/monthly_summary.py`, `app/routes/monthly_summary.py`, `tests/test_monthly_summary.py`. El inventario de fin de mes también se carga dentro de `invoice-facts/sync`.
- Fase 4 (metas e incentivos): `app/services/finance_settings.py` (config por tienda en `app_settings`), `app/models/incentive.py`, `app/routes/finance.py`, `tests/test_finance.py`; regla 70/30 en `monthly_summary.build_year`; gastos en `_operational_metrics` del comparativo.
- Guía para el usuario (sin términos técnicos): `docs/GUIA_CUENTAS_DIARIAS.md`.
- **ADDI + DATÁFONO = plata real del banco (2026-10-14)**: `app/services/card_arrivals.py` + `POST /api/accounts/card-arrivals/start`, `tests/test_card_arrivals.py`. Activado por tienda (`card_arrivals_since`): el cierre ya no suma `addi_datafono`; cada venta de datáfono/Addi/Bold entra el día que llega, neta (`card_arrival`), y la comisión del mes es `sin_mover`. Cualquier cálculo nuevo con el saldo de esa cuenta debe tener en cuenta los dos modos (sin activar: incluye lo vendido que no ha llegado). Desde 2026-10-15: Bold se maneja como el datáfono; `month_sheet.arrived` = lo que llegó en el mes (Resumen, casillas Datáfono y Addi); si Addi corre un pago, se anota en `payment_facts.ADDI_PAYMENT_OVERRIDES` (manda el Reporte de pagos de Addi).
- **Orden de las cuentas** (pedido del usuario, 2026-10-08): `sort_order` en `DEFAULT_ACCOUNTS` (EFECTIVO, QR, ADDI + DATÁFONO, NEQUI, DAVIPLATA, SisteCrédito, BBVA, AHORRO); `apply_account_order()` reordena una vez las existentes (bandera en `app_settings`, solo `sort_order`). Lo usan Gestión → Cuentas y Cuentas → Mes. Jhonatan (no es cuenta) lo ubica el frontend después de NEQUI.
- **Excedentes y sincronización (2026-10-08)**: plan y análisis del Excel de cierre en **`docs/PLAN_EXCEDENTES_Y_CARGA_EXCEL.md`**. `CashClosing.efectivo` es la plata física y ya trae `excedente_efectivo`; los demás medios no traen su excedente. Al sincronizar, ventas (`cash_closing`) y excedentes (`excedente`) van separados. Solo se sincroniza un cierre con `can_sync` (Cierre exitoso o cierre viejo sin estado). Los excedentes no son venta: nunca sumarlos a ventas/metas/incentivos. Fase 2 (subir el Excel para llenar el cierre): `app/services/closing_excel.py` + `POST /api/cash_closing/parse-excel`; busca las celdas por etiqueta, no guarda nada.

## Pagos de las facturas (Alegra sin `payments` desde 2026-11-09)
- /invoices ya no trae `payments`: `ensure_invoice_payments` (`app/utils/formatters.py`) los arma con los recibos de `/payments` (`app/services/invoice_receipts.py`, división real de los pagos mixtos) y, si no hay recibos, con `paymentForm` (la factura completa en un medio). Cualquier código nuevo que baje facturas de Alegra y sume por medio debe pasar por ahí. Caso real: KPC4934 del 15-nov (efectivo 60.100 + QR 110.000).
- QR, Nequi y Addi son todas `transfer`: solo las separa la cuenta del recibo (`bankAccount`), nunca las observaciones. `payment_facts.transfer_breakdown` (preconsulta y aviso por cuenta del cierre, que nunca bloquea; la misma regla está en `src/utils/transferSplit.js` del frontend: cambiar las dos) y `classify_payment` (Cuentas → Mes).

## Corrección de cierres por el admin (2026-11-09)
- `app/services/closing_corrections.py`, `app/routes/closing_corrections.py`, `tests/test_closing_corrections.py`. Cierre no exitoso por un error que se queda en Alegra → el admin pone la venta real por medio (debe sumar el total de Alegra del día), queda `validation_status='corrected'` (`can_sync`), correcciones de medio en Cuentas → Mes y rastro en `correction_log`. El aviso rojo de Cierre de Caja sale de `pending-dates.unsuccessful_closings`.

## Reconstrucción de 2025 (anulación masiva de POS, oct-2026)
- Plan, verificación en Alegra y reglas: **`docs/PLAN_RECONSTRUCCION_2025.md`**. Código: `app/services/history_2025.py`, `app/routes/history_2025.py`, `InvoiceVoidItem` / `VoidOverride` en `app/models/invoice_fact.py`, `tests/test_history_2025.py`.
- En 2025 **las facturas POS anuladas fueron ventas reales** (salvo las marcadas como anulación real): cualquier cálculo de 2025 debe usar `real_sales_total` / `mass_voided_ids`, no solo `voided=False` (consultas a la copia: `sale_condition`; facturas descargadas de Alegra: `revive_for_current_store`; dentro de hilos: `revive_with_ids` con los ids calculados antes). El inventario de Alegra está inflado hasta que se haga el ajuste (R3).

## Blindaje de la copia (congelar antes de una anulación masiva, 2026-10-08)
- Plan: **`docs/PLAN_BLINDAJE_COPIA.md`**. Código: `app/services/facts_freeze.py`, `app/routes/facts_freeze.py`, `tests/test_facts_freeze.py`.
- Con la copia congelada hasta una fecha, esos días **nunca** se vuelven a descargar de Alegra (ni subiendo `FACT_VERSION`) y lo que Alegra muestre anulado después cuenta como venta en las pantallas en vivo. Cualquier cálculo nuevo con facturas descargadas de Alegra debe pasar por `revive_for_current_store` (o `revive_with_ids` + `live_revive_ids` en hilos).

## Comisión de las vendedoras (2026-12-28)
- `app/services/sales_commission.py` + `GET/PUT /api/sales-commission` (en `routes/finance.py`): por tienda en `app_settings`, `pct` (0,07 al empezar) y `threshold` (tope: Carreño 120 M, Primavera 85 M). GET para todos; PUT solo admin. La cuenta (venta del mes × % si la venta SUPERA el tope) la hace el frontend (`SalesCommissionRow.jsx`) con la venta del mes que ya muestra.

## Ventas de Addi mal registradas en Alegra (2026-12-30)
- `app/services/addi_check.py` (2026-12-30): lo vendido según Addi se pregunta al confirmar el cierre porque es el único dato que NO sale de Alegra. Solo avisa (`pending-dates.addi_checks`): nunca usarlo para saldos ni para `validation_status`. `addi_revisado_at` NULL = no avisar nada.

## Excedentes de QR de Carreño: suman o no (2026-12-29)
- `app/services/qr_surplus.py` + `GET/PUT /api/qr-surplus`: interruptor del admin, solo Carreño, empieza apagado. Se aplica al ENVIAR o corregir el cierre y queda en ese cierre (`excedente_qr` = lo que suma; `excedente_qr_no_sumado` = solo dato). Todo lo demás debe seguir leyendo `excedente_qr` / `excedentes()`: nunca consultar el interruptor al sincronizar ni en reportes (cambiaría cierres viejos).

## Recordatorios del admin (2026-10-08)
- `app/services/reminders.py` (+ `app/routes/reminders.py`, `tests/test_reminders.py`): ventana emergente al entrar. Para agregar uno, escribir un `_builder(store, today)` que devuelva `{key, title, body, steps, path, action_label, done_label}` (o None) y sumarlo a `BUILDERS`. La `key` lleva el periodo (ej. `backup-2026-11`).

## Facturas de recompra: contar y pagar en Alegra (2026-11-22)
- `app/services/repurchase_bills.py`, `app/routes/repurchase_bills.py`, `app/models/repurchase_bill.py`, `tests/test_repurchase_bills.py`. Facturas de proveedor abiertas del periodo con prendas y total; con un clic, un egreso en efectivo por factura desde `stores.get_bill_payment_account` (Carreño "EFECTIVO", Primavera "Efectivo POS - Terminal Terminal 1") y queda el lote con lo que contó la tienda.
- Antes de pagar se relee cada factura en Alegra (sin saldo = no se paga otra vez). No toca cuentas, saldo de Jhonatan ni Llegadas: el total está a precio de VENTA.

## Ajustes de inventario pedidos por las vendedoras (2026-11-03)
- Plan: **`docs/PLAN_AJUSTES_INVENTARIO.md`**. Código: `app/models/inventory_request.py`, `app/services/inventory_requests.py`, `app/routes/inventory_requests.py`, `tests/test_inventory_requests.py`.
- Nada toca Alegra hasta que el admin acepta. El código de la prenda va al final del NOMBRE de la variante en Alegra ("... / 1054399004"), no en la referencia. Ítems sin código (BOLSA PAPEL): su id de Alegra hace de código; la pantalla busca por código o nombre (`search_items`, 2026-11-30). Un ajuste por solicitud con la marca `[KOAJ-AJ-<id>]` en observaciones (así un reintento tras un timeout no duplica). Tipos: conteo, tarjeta regalo y cambio de prenda. Regla de la tienda para TODO: nunca se devuelve plata (lo que sale vale igual o más que lo que entra; la diferencia es excedente).

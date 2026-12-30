# Changelog - Cierre de Caja API (Backend)

---

## [2026-12-30] Corrección de cierres: una venta de Addi pasa a Addi

- `POST /api/closing-corrections/<día>` recibe `addi` (opcional): cuánto de `datafono` fue por Addi. Antes lo que faltaba en el grupo iba siempre a datáfono débito, y la plata se esperaba al siguiente día hábil con 3,8 % en vez de a los 30 días con 7,735 %. Sin `addi` funciona como antes.
- `GET /api/closing-corrections` trae `alegra.addi` (ya incluido en `alegra.datafono`) y `addi_reportado`.

## [2026-12-30] Aviso cuando una venta de Addi queda en otra cuenta en Alegra

- Caso real (Carreño, 29-dic): la KPC5766 por $148.000 fue por Addi y en Alegra quedó en QR; el cierre salió exitoso porque se compara contra Alegra. Ahora el cierre recibe lo vendido según Addi: `addi_reportado` (o `addi_sin_revisar`) en `POST /api/sum_payments`. Los dos son opcionales: un frontend viejo sigue igual.
- `app/services/addi_check.py`. Columnas nuevas en `cash_closings` (NULL en lo ya guardado): `addi_reportado`, `addi_alegra`, `addi_revisado_at`. `GET /api/cash_closing/pending-dates` trae `addi_checks` (60 días): se calcula en vivo y se quita solo al corregir en Alegra o en Cuentas → Mes. `PUT /api/cash_closing/addi-check`: la vendedora completa un día sin revisar; el admin también corrige un valor ya guardado.
- `GET /api/preconsulta` trae `pagos_facturas` (factura, cuenta, valor) y `revisar_addi` (solo tiendas que ya han vendido por Addi).
- Solo avisa: no cambia el estado del cierre, los saldos ni la sincronización. Pruebas: `tests/test_addi_check.py`.
- El aviso lee los recibos y las correcciones de todos los días en una sola consulta de cada uno (antes, dos por día): se pide en cada cambio de página.

## [2026-12-29] Interruptor: los excedentes de QR de Carreño suman o no

- `app/services/qr_surplus.py` + `GET/PUT /api/qr-surplus` (en `routes/finance.py`). Solo Carreño y solo el excedente de QR; empieza **desactivado** (no suma). Todos lo leen; solo el admin lo cambia (vendedora y solo lectura: 403; Primavera: 400).
- La regla se aplica al enviar el cierre (`procesar_excedentes(qr_suma=...)`) o al corregirlo el admin, y queda escrita en ese cierre: si no suma, `excedente_qr` = 0 y lo reportado queda en la columna nueva `cash_closings.excedente_qr_no_sumado` (solo dato). Cambiar el interruptor no toca cierres ya enviados ni saldos. No afecta que el cierre salga exitoso (el excedente de QR nunca entró en la comparación con Alegra).
- Pruebas: `tests/test_qr_surplus.py`. 505/505 en el PC de la entidad (sin parche).

## [2026-12-28] Comisión de las vendedoras por venta del mes

- `app/services/sales_commission.py` + `GET/PUT /api/sales-commission` (en `app/routes/finance.py`): por tienda, guardado en `app_settings` ('sales_commission'). Si la venta del mes SUPERA el tope (Carreño $120.000.000, Primavera $85.000.000) ganan `pct` % de la venta del mes; al empezar 0,07 %. Todos lo leen (tarjeta "Venta del mes"); solo el admin cambia el porcentaje y el tope (`PUT` con `pct` y/o `threshold`; vendedora y admin de solo lectura: 403; tope > 0). El cálculo lo hace la pantalla con la venta del mes que ya muestra. Prueba en `tests/test_finance.py`.

## [2026-12-28] Cierre pasado a Cuentas en una sola transacción + "Ese día no se abrió"

- **Bug real (Carreño, cierre del 26-dic):** el cierre quedó marcado como sincronizado (id 168, exitoso, diferencia con Alegra $0) sin ningún movimiento: faltaron 3.011.200 en EFECTIVO y el QR del día (Alegra: 2.257.310). Saldo de EFECTIVO en la plataforma 32.459.800 en vez de 35.471.000. Causa: `_claim_and_credit_closing` marcaba el cierre en un commit y sumaba en otro; si el segundo fallaba, nadie lo reintentaba (ya figuraba como pasado). Lo más probable: un bloqueo entre cuentas en la base, que se volvió posible el 25-dic con las 8 consultas a la vez y el bloqueo de cuentas al sincronizar (fd6c83b). El 26 fue el primer día con ese cambio. Revisado contra Cuentas → Mes de oct a dic en las dos tiendas: es el único caso (los días 25-28 oct de Primavera se cargaron a mano a propósito).
- `_claim_and_credit_closing` → `_credit_closing_once`: lee el cierre con `SELECT ... FOR UPDATE`, suma y lo marca en UN commit. Si algo falla no queda nada y el cierre sigue pendiente (lo reintentan el cron o el último recurso). Si la base cancela por bloqueo (`OperationalError`), reintenta hasta 3 veces. Orden de bloqueo: cierre y luego cuentas (por id); nada bloquea cuentas y luego cierres.
- `orphaned_closings` (desde `ORPHAN_CHECK_SINCE` = 1-dic-2026): cierres sincronizados sin ningún movimiento que tenían algo que sumar. `GET /api/accounts/sync-status` los trae en `orphaned` (fecha y lo que falta por cuenta) y `POST /api/accounts/sync-daily` con `date` los vuelve a pasar, una sola vez (si ya tiene movimientos no suma nada). Los movimientos quedan como "Cierre de caja <día>", en el día del cierre en Cuentas → Mes.
- `POST /api/cash_closing/closed-days` (solo admin) marca un día pasado sin cierre como "no se abrió" y `pending-dates` deja de pedirlo; `DELETE` quita la marca. No se puede con hoy, un día futuro ni un día que ya tiene cierre. Tabla nueva `store_closed_days` (por tienda, `app/models/store_closed_day.py`). Solo afecta el aviso.
- **Arreglo del mismo día:** en producción el bloqueo del cierre daba 500 (`FOR UPDATE cannot be applied to the nullable side of an outer join`): `CashClosing.creator` es `lazy='joined'` (LEFT OUTER JOIN users). `_locked_closing_query` lo bloquea sin cargar al creador. SQLite ignora FOR UPDATE: la prueba arma la consulta con el dialecto de Postgres. Mientras estuvo el error, ningún cierre se pasaba (quedaban pendientes, sin perder nada).
- **Corregido en producción (2026-12-28, con permiso del usuario):** `sync-daily` con fecha 26-dic en Carreño: EFECTIVO 32.459.800 → 35.471.000 y QR 20.489.760 → 22.755.070; un segundo intento no duplica; sin pendientes ni cierres sin movimientos en las dos tiendas.
- Pruebas: `tests/test_cierre_sync_atomico.py`; `tests/test_concurrency.py` mira el bloqueo en `_credit_closing_once`. 496/496 en el PC de la entidad (sin parche).

## [2026-12-26] BERMUDA MUJER 109900 en Alegra (ambas tiendas)

- Creada en Carreño (id 2685) y Primavera (id 1700), copia de BERMUDA MUJER 119900: prenda `74`, tallas 4, 5, 6, 8, 10 a 18 (`105274109904` ... `1052741099018`), costo 109900 y cantidad 0.
- Alegra dejó el costo en 0 al crearla por API con `unitCost` solo en las variantes. Se fijó editando el ítem en la web, que lo envía en el padre (`inventory.unitCost`). `crear_items_alegra.py` ahora hace lo mismo: después de crear revisa el costo, si no quedó lo fija por el padre y vuelve a revisar (si aún falla, avisa `REVISAR`). Probado con un Alegra simulado, falta la primera creación real.
- `scripts/manual/crear_items_alegra.py`: prenda agregada a `ITEMS`; `code_price` (opcional) para códigos que no llevan el precio completo.

## [2026-12-25] Contraseña de Cuentas para el admin de solo lectura

- Pedido del usuario: el rol `viewer` solo ve los datos de Cuentas si escribe una contraseña. El admin y las vendedoras siguen igual.
- `app/services/cuentas_lock.py`: contraseña en la variable `CUENTAS_PASSWORD` (sin ella, el viewer no entra a Cuentas). `POST /auth/cuentas-unlock` entrega un pase firmado (header `X-Cuentas-Token`) que dura lo de la sesión, es de ese usuario y se anula si cambia la contraseña. 5 errores = 15 minutos de espera.
- `token_required` responde 423 en los blueprints de Cuentas (`PROTECTED_BLUEPRINTS`). El Comparativo de tiendas le quita al viewer sin pase los saldos, gastos, recompras y cuotas (`cuentas_locked`).
- Pruebas: `tests/test_cuentas_lock.py`.

## [2026-12-25] Ventas Mensuales con la copia de facturas

- Problema: `GET /api/monthly_sales` pedía todo a Alegra; en producción un solo día (27-nov) o 4 días de diciembre no respondían en 100 s.
- Usa el mismo mecanismo del Comparativo (`comparison_sales.invoices_in_range`): días cerrados desde la copia, el resto en vivo. La respuesta no cambia (incluye el detalle de anuladas).
- `GET /api/sales_comparison_yoy` (metas de Totales) sigue pidiendo todo a Alegra.
- Pruebas en `tests/test_comparativo_copia.py`.

## [2026-12-25] Comparativo de tiendas con la copia de facturas

- Problema: el Comparativo bajaba de Alegra todas las facturas del rango, día por día; con el mes completo pasó de 170 s (la pantalla se rinde a los 180).
- `app/services/comparison_sales.py`: los días cerrados salen de `InvoiceFact` + `PaymentFact` y solo el resto se pide a Alegra. Un día se toma de la copia si se cargó después de cerrar la tienda y los recibos de cada factura activa suman lo pagado; si se cargó la misma noche, se confirma el número de facturas con Alegra (`AlegraClient.count_invoices`). Si algo no cumple, ese día va en vivo. Mismo cálculo de siempre (`build_sales_summary`); la respuesta trae además `copy_days`.
- Antes de septiembre de 2026 no hay recibos guardados: esos días siguen en vivo.
- Límite: una factura anulada en Alegra más de 3 días después sigue contando hasta recargar su día (igual que Clientes, Prendas y Metas).
- Verificado con datos reales del 1 al 24-dic (copia vs. Alegra): Carreño $99.860.980 y Primavera $53.732.965, iguales al peso. Pruebas: `tests/test_comparativo_copia.py`.

## [2026-12-25] Servidor: 8 consultas a la vez y saldos protegidos

- Problema (24-dic): con 2 procesos de un solo hilo, dos estadísticas lentas (esperando a Alegra) dejaban sin servicio al login y al cierre; la plataforma estuvo unos minutos sin responder.
- `gunicorn.conf.py` (nuevo): 4 hilos por proceso. Gunicorn lo carga solo desde la carpeta del proyecto, así que vale para el Procfile, el Dockerfile o el Start Command de Render (que no necesariamente usa el Procfile: se había visto un corte a los 120 s). `gunicorn_worker.py`: un proceso con sus 4 hilos ocupados no recibe más consultas, las toma el otro (se probó `worker_connections` = hilos y dejaba consultas atascadas). `GUNICORN_THREADS=1` (variable de entorno) vuelve al comportamiento anterior. Con hilos, `--timeout` ya no corta una consulta lenta: solo reinicia un proceso colgado.
- Saldos con registros simultáneos (error anterior a este cambio, reproducido también con 1 hilo): gastos y recompras bloqueaban las cuentas pero usaban el saldo leído antes del bloqueo, y la sincronización del cierre no las bloqueaba; dos registros en el mismo instante podían dejar el saldo distinto a la suma de sus movimientos. Ahora toda lectura para cambiar el saldo usa `populate_existing().with_for_update()`.
- Verificado en Docker (Linux, Postgres 15, Alegra simulado, 512 MB): con 4 consultas lentas de 12 s abiertas, login y cuentas pasaron de 10-11 s a menos de 0,4 s; con 6 consultas lentas y 100 rápidas, ninguna rápida pasó de 1 s (con el `gthread` normal, 39). 144 registros con 16 a la vez: antes descuadraba, ahora saldo = movimientos y ningún cierre pasa dos veces; 200 consultas alternando tiendas sin mezclar datos. Pruebas: `tests/test_concurrency.py`.

## [2026-12-24] Preconsulta: transferencias separadas por cuenta (QR, Nequi, Addi...)

- Pregunta del usuario: el Reporte diario de Alegra junta QR, Nequi y Addi en "Transferencia". Verificado en Alegra (Carreño, solo lectura): la factura solo dice `paymentForm: DEBIT_TRANSFER` en los tres casos, pero el recibo (`/payments`) trae la cuenta en `bankAccount` (QR, NEQUI, ADDI). Las observaciones no sirven para separar: "nequi luz", "neq luz", "nous" o vacías.
- `invoice_receipts` conserva `bankAccount`; `payment_facts.transfer_breakdown` suma las transferencias por cuenta con la misma regla de Cuentas → Mes (`classify_payment`). `GET /api/preconsulta` trae `totales.transferencia.detalle` (`[{key, label, total, formatted}]`). Los totales y la validación del cierre no cambian.
- Aviso por cuenta al enviar el cierre: `validation.transferencias_por_cuenta` (`comparar_transferencias_por_cuenta` en `cash_calculator.py`) compara QR, Nequi, Daviplata y Addi con los recibos (`transfer_breakdown` de `get_sales_summary`). Antes solo se comparaba la suma y una venta de Nequi escrita en QR salía exitosa. Es solo aviso: no cambia `validation_status` ni la sincronización. Lo que Alegra deja sin cuenta (en Primavera, los pagos combinados quedan en "Caja general") no dispara el aviso.
- Sin recibo (más de 62 días atrás o si falla Alegra) o registrada en una caja: "Sin cuenta identificada", no se adivina.

## [2026-12-09] Préstamos: seguro aparte del interés

- Revisión de los préstamos de don Miguel con el usuario (pantallazos de la app del BBVA). El 20M es en realidad de $20.238.000 (20M + Fondo de Garantías), 21,2 % E.A. = 1,6152 % al mes, 60 meses, cuota $553.280,51 que trae $24.032,63 de seguro de vida. El 37M es de una cooperativa (sin app): 1,1 % al mes a 60 meses (estaba a 72 y 1,91 % estimado); con cuota pagada de $951.000 la parte que no es cuota francesa ($845.657) se toma como seguro/otros cobros: $105.343 (ESTIMADO).
- `Loan.monthly_insurance` (columna nueva, migración en `app/__init__.py`): seguro fijo al mes. cuota = cuota francesa + seguro. En `schedule` cada mes el pago cubre primero el interés, luego el seguro y el resto baja la deuda; filas con `insurance`, totales `insurance_total` (préstamo y tarjeta). La tasa que sale de la cuota descuenta el seguro; cambiar el seguro recalcula la cuota; la cuota debe ser mayor que el seguro.
- `finance_cost_by_expense` (interés y seguro por separado); `interest_by_expense` = interés + seguro, así que Año, comparativo y Radiografía siguen contando el seguro como gasto financiero (no como baja de la deuda). Flujo de caja: "Interés y seguro de: …" cuando hay seguro.
- Pruebas `test_seguro_aparte_del_interes` y `test_seguro_cuenta_como_gasto_financiero_de_la_cuota`.
- Datos corregidos en producción tras el deploy (Primavera, por API con permiso del usuario, con nota "Ajuste del 9-dic" en el historial de cada préstamo): 20M = 20.238.000, 1,6152 %, 60 meses, seguro 24.032,63, cuota 553.281; 37M = 1,1 %, 60 meses, seguro 105.343 (estimado), cuota 951.000; 10M = 1,98 % confirmada. Luego "Ajustar saldo" (solo el préstamo, no mueve cuentas) al saldo de la app BBVA del 9-dic: 20M = 19.979.457,93 y 10M = 9.441.174,70; 37M queda en 36.117.861 (cooperativa, sin app). Cuentas sin cambios (EFECTIVO 3.518.400, QR 2.233.606). Radiografía de diciembre: "Interés y seguro de…" 37M 507.518 (antes 703.457) y 20M 347.627 (antes 366.544).
- Auditoría final en producción 2026-12-09 (solo lectura): en las dos tiendas cada saldo = suma de sus movimientos (Carreño EFECTIVO 2.544.800, QR 1.707.642, ADDI + DATÁFONO 1.401.197, NEQUI 134.800; Primavera EFECTIVO 3.518.400, QR 2.233.606); 141 gastos de oct-dic cuadran con sus movimientos, sin huérfanos; fijos con varios pagos solo los legítimos (sueldo por empleada, cuota por préstamo); préstamos como arriba; Año, Radiografía (Mes, Año, Flujo de caja, Comparativo), comparativo de tiendas, gastos y recordatorios responden 200; sin cierres faltantes, no exitosos ni sin sincronizar.

## [2026-12-09] Gastos fijos: el pago de cada mes y el del mes anterior

- Caso real (Carreño): la luz de noviembre se anotó con un estimado de 360.000 (gasto #122) y al llegar el recibo de 317.000 se tocó "Registrar pago" en diciembre, que anota un pago NUEVO (#148): la luz quedó restada dos veces (677.000) del EFECTIVO. Corregido en producción por API con permiso del usuario: #122 = 317.000 con nota "Ajuste del 9-dic…" y #148 borrado; EFECTIVO 2.184.800 → 2.544.800 (verificado).
- `GET /api/expenses/fixed`: cada gasto fijo trae `payments` (los pagos del mes, completos, para que el lápiz de la tabla los corrija) y `previous_payment` (el último pago del mes anterior; enero mira a diciembre del año anterior) para el aviso de "Registrar pago". Sin cambios de base de datos.
- Prueba `test_gasto_fijo_trae_pagos_del_mes_y_el_del_mes_anterior`. 434/434 pruebas (PC de la entidad, sin parche).
- Auditoría en producción el mismo día (tras el deploy, solo lectura): en las dos tiendas cada saldo = suma de sus movimientos, los 141 gastos de oct-dic cuadran con sus movimientos, sin movimientos huérfanos; préstamos (`ff46e11`, del otro PC) responden con sus anotaciones; el rebase no cambió nada de préstamos. Los fijos con varios pagos en el mes son a propósito (sueldo por empleada, cuota por préstamo): ahora también `previous_payments` (todos los del mes anterior, en orden); `previous_payment` sigue siendo el último. Prueba `test_gasto_fijo_con_varios_pagos_en_el_mes`.


## [2026-12-05] - Préstamos: anotaciones de la tarjeta y nota de los pagos

Pedido del usuario: un solo recuadro de anotaciones unido a la tarjeta de don Miguel (y de cualquier tarjeta de préstamos) para ir escribiendo lo que se paga.
- Modelo `LoanGroupNote` (`app/models/loan.py`, tabla nueva `loan_group_notes`, por tienda, única por `store_code` + `group_name`; la crea `db.create_all()` al arrancar). Texto libre: no mueve cuentas ni la deuda.
- `PUT /api/loans/group-notes` `{group_name, notes}` (admin; solo lectura 403; tarjeta inexistente u otra tienda 400; vacío lo borra). `GET /api/loans` trae en cada tarjeta `notes`, `notes_updated_at`, `notes_updated_by`.
- Corrección: la tabla de pagos del préstamo mostraba siempre el concepto del gasto ("Cuota Don Miguel (BBVA) · Préstamo de…") y no la nota escrita al registrar el pago. Ahora `sync_from_expense` guarda las Observaciones del gasto (o el concepto si no hay) y `groups()` las lee del gasto, así también se ven en los pagos ya registrados.
- Tests en `tests/test_loans.py`.

## [2026-12-03] (2) - Corrida completa una sola vez por día, la haga quien la haga

- Pedido del usuario: cualquiera de las tres (cron de las 10 pm, cron de las 5 am o alguien que entra) hace la corrida completa que antes solo hacía el cron de la noche (cierres + copia de facturas con pagos por medio, llegadas de datáfono/Addi, compras e inventario + alertas del día) si todavía no se hizo, sin duplicar nada.
- `app/services/nightly_run.py`: `due_day` (hoy desde las 8 pm, si no ayer; antes vivía en `routes/daily_alerts.py`) y marcas por tienda en `app_settings`: `nightly_facts_day` (la deja cualquier carga de facturas que traiga ese día bien, también el botón) y `nightly_alerts_day` (solo si la copia de ese día ya está: si la copia falló, las alertas se recalculan cuando quede).
- `POST /api/analytics/invoice-facts/sync` y `/alerts/generate` aceptan `only_if_pending`: si el día ya está hecho responden 200 `skipped`. Con `only_if_pending` y otra carga en curso, 200 `skipped` (no 409). Refactor: `run_facts_sync` (devuelve cuerpo y código, sin candado) y `generate_for_day` para llamarlos fuera de una petición.
- Workflow: las dos corridas hacen los tres pasos; las programadas mandan `only_if_pending: true`, la manual (`workflow_dispatch`) corre completa siempre.
- Último recurso al entrar (`closing_auto_sync.start_pending_full_runs`): desde las 6 am, si la corrida completa de AYER de una tienda con Alegra está pendiente, la arranca en un hilo aparte (nadie espera), con el mismo candado de la carga de facturas (`store_sync_lock`) y una petición simulada de esa tienda. Una a la vez por tienda y proceso; si falla, reintenta a los 30 min. Solo ayer: la de hoy le toca al cron de las 10 pm. `AUTO_SYNC_BACKGROUND = False` en pruebas (corre en la misma petición).
- Nada se duplicaba de todas formas (la copia reemplaza el día, las llegadas dejan la cuenta con lo que llegó, las alertas se recalculan, cada cierre se pasa una vez); la marca evita repetir trabajo pesado.
- `tests/test_nightly_run.py` (11 pruebas). 433/433 pruebas (PC de la entidad, sin parche).

## [2026-12-03] - Cron a las 10 pm y 5 am + último recurso al entrar a la plataforma

- Caso: el 3-dic a las 9 am las dos tiendas seguían con "1 cierre sin sincronizar" (el del 2-dic). No era la zona horaria (la conversión UTC → Colombia estaba bien): GitHub corre los cron programados cuando puede. Historial real del workflow (API pública de GitHub): en nov la corrida de las 9 pm (02:00 UTC) llegaba entre las 2 y las 6 am; el 1-dic corrió a la 1:25 pm y el 2-dic a las 6:40 pm (antes de que se enviaran los cierres del día), una sola vez al día; la de las 5:30 am nunca alcanzó a correr. Ninguna corrida falló (no hubo aviso rojo): simplemente no corrieron a tiempo. Corrección al registro del 2-dic: la sincronización de Carreño del 1-dic a las 10:37 pm no la hizo el cron (no hubo corrida a esa hora).
- `.github/workflows/daily-accounts-sync.yml` (horas pedidas por el usuario): `'0 3 * * *'` = 10 pm Colombia (completa) y `'0 10 * * *'` = 5 am Colombia (solo cierres). El aviso de fallo dice "10pm", "5am" o "manual".
- Último recurso (`app/services/closing_auto_sync.py`, hook `auto_sync_pending_closings` en `app/__init__.py`): en cualquier petición (admin, solo lectura o vendedora), como mucho una revisión cada 5 min por proceso, desde las 6 am hora Colombia, pasa a Cuentas los cierres exitosos (`can_sync`) de días ANTERIORES a hoy que sigan pendientes, de las dos tiendas sin importar la tienda de quien entró. Usa el mismo `_claim_and_credit_closing` del botón y el cron (UPDATE atómico: nunca suma dos veces). El cierre de hoy sigue esperando al cron de las 10 pm; un cierre no exitoso sigue bloqueado. Si falla, solo se loguea (nunca tumba la petición). Se apaga con `AUTO_SYNC_CLOSINGS = False` (apagado en `TestingConfig`; `tests/test_closing_auto_sync.py` lo prende, 9 pruebas).
- Textos "9 pm" → "10 pm": mensaje de `closing_corrections`, `docs/GUIA_CUENTAS_DIARIAS.md` y comentarios.
- 422/422 pruebas (PC de la entidad, sin parche).

## [2026-12-02] - Segunda corrida del cron (5:30 am) y hora Colombia en todo el backend

- Caso: el cierre del 1-dic de Primavera se envió después de que corrió el cron de las 9 pm (corrió a las 10:37 pm) y quedó "1 cierre sin sincronizar" hasta que el admin lo sincronizó a mano el 2-dic a las 11:22 am. No hubo daño: los movimientos de un cierre llevan la fecha del cierre (`month_sheet._effective_dates`, `monthly_summary`), no la del clic, y un cierre sincronizado no se vuelve a sumar.
- `.github/workflows/daily-accounts-sync.yml`: segunda corrida `'30 10 * * *'` = 5:30 am Colombia que SOLO sincroniza cierres (facturas y alertas siguen solo en la de las 9 pm o manual). El aviso de fallo dice cuál corrida falló. Comentario con la conversión UTC → Colombia (UTC-5 todo el año) y la advertencia de que GitHub atrasa las corridas programadas (se ha visto la de las 9 pm correr entre 3 y 5 am).
- Render corre en UTC (sin `TZ`): `datetime.now()` / `date.today()` daban la hora UTC, 5 h adelante (después de las 7 pm ya es "mañana"). Cambiados a `get_colombia_now()`: el día por defecto de los endpoints de Productos (`routes/products.py`, 8), `routes/analytics.py` y `routes/direct_api.py`; "no puede ser futura" de `DateRangeRequest` (`models/requests.py`) y `validate_date_params`; `sales_analytics` (sin facturas); el respaldo de `month_sheet._effective_dates`; y la hora "Generado el" de los PDF/Excel (Radiografía, productos, respaldo de facturas, reconstrucción 2025, `product_analytics`). El cierre de caja, las alertas y la carga de facturas ya usaban la hora Colombia.

## [2026-11-30] - Ajustes de inventario: buscar la prenda por nombre (ítems sin código)

- Caso: la BOLSA PAPEL (Carreño, id 2165) no tiene código al final del nombre y la búsqueda solo aceptaba números: no se podía pedir un conteo de bolsas.
- `inventory_requests.search_items` (lo usa `GET /api/inventory-requests/lookup?code=`): código o nombre. Solo números = primero el código; si no hay, el id de Alegra de los ítems sin código propio (`lookup_code`, el "Código" de la ficha en la web de Alegra); si tampoco, o si trae letras, busca por palabras en el nombre sin tildes ni mayúsculas. Una sola = `item`; varias = `candidates` (máx. 20) + `total`. Nunca devuelve ítems padre de tallas (`variantParent`) ni sin bodega.
- Los ítems sin código se guardan en la solicitud con su id como código; `find_item`, `build_lines` y el ajuste en Alegra no cambian (el ajuste siempre va por `item_id`). Las dos tiendas.
- Pruebas: `test_buscar_por_nombre_y_items_sin_codigo` (conteo de la bolsa de punta a punta). 413/413.

## [2026-11-27] - Datáfono y Addi entran al saldo a las 18:30 del día que llegan

- Caso: el banco recibe el datáfono y Addi hacia las 6 pm del día de llegada, pero la plataforma los sumaba a ADDI + DATÁFONO desde las 00:00; en la mañana el saldo decía más que el banco.
- `card_arrivals.arrival_cutoff` (`ARRIVAL_TIME` = 18:30 hora Colombia): para hoy, antes de las 18:30 el último día de llegada que cuenta es ayer; para cualquier otro día (meses pasados, cerrar mes) no depende de la hora. Mismo corte en los 4 sitios: el saldo (`credit_arrivals`), "Por llegar" (`month_sheet.transit`, nuevo parámetro `arrived_until`; las ventas de hoy siguen saliendo en Por llegar), "Llegó en <mes>" (`arrived` en `build_sheet`) y el flujo de caja de la Radiografía (`radiografia_cashflow._today`). La plata pasa de "Por llegar" al saldo a las 18:30, sin hueco ni doble.
- Una llegada de hoy que ya se había sumado (antes del deploy) se quita hasta las 18:30 y vuelve a entrar sola. Días de llegada, festivos, comisiones y la regla de Addi no cambian. Las dos tiendas.
- Pruebas: `tests/test_card_arrivals.py` (18:29 / 18:30, día 1 del mes, venta de hoy en Por llegar, llegada sumada temprano).

## [2026-11-22] - Recompras: contar y pagar en Alegra las facturas de proveedor

Pedido del usuario: las facturas de la ropa comprada en Bogotá quedan en "Cuentas por pagar" de Alegra; se entraba a cada una a contar prendas y sumar el total (es lo que debe llegar a la tienda, que cuenta y confirma) y luego se pagaba a mano una por una. Ahora es un clic.
- `app/services/repurchase_bills.py`, `app/routes/repurchase_bills.py`, modelo `RepurchaseBillBatch` (`app/models/repurchase_bill.py`, tabla nueva `repurchase_bill_batches`, por tienda), `tests/test_repurchase_bills.py`.
- `GET /api/repurchase-bills/open?start&end` (por defecto del 1 del mes a hoy, como el reporte de Alegra): facturas de proveedor abiertas del periodo con prendas y total de cada una y la suma. Las de periodos anteriores no salen (las viejas de Carreño se tratan aparte).
- `POST /api/repurchase-bills/pay`: un egreso por factura (`POST /payments`, `type: out`, `paymentMethod: cash`, `bankAccount {id}`, `client {id}`, `bills [{id, amount}]`, marca `[KOAJ-RB-<lote>]`), igual a como se pagaban a mano. Cuenta por tienda en `stores.bill_payment_account`: Carreño "EFECTIVO" (id 12, ej. factura 611 → egreso 1835), Primavera "Efectivo POS - Terminal Terminal 1" (no tiene cuenta EFECTIVO; así pagó sus compras 1-5 del 7-nov). Antes de pagar se relee cada factura: sin saldo → `ya_pagada` (no se paga otra vez); fuera del periodo o anulada → error; si Alegra no responde se relee para saber si quedó pagada. Avance guardado factura por factura; un pago a la vez por tienda (`pg_try_advisory_lock` → 409).
- `GET /api/repurchase-bills/batches` (registro) y `PUT .../batches/<id>` (prendas que contó la tienda y nota → diferencia).
- `AlegraClient`: `get_open_bills`, `get_bill`, `get_bank_accounts`, `create_payment` (escribe en Alegra, sin reintentos).
- No mueve las cuentas de la plataforma ni el saldo de Jhonatan (el total de estas facturas está al precio de VENTA) ni Llegadas (las prendas no cambian). Ninguna otra parte lee los egresos de Alegra.
- Verificado en Alegra (solo lectura, 22-nov): Carreño 617-620 del 16-nov = $15.565.400; Primavera 6-10 del 15-nov = $11.916.800.

## [2026-11-18] - Recompras: el efectivo no paga 4x1000

- Caso: recompra de Jhonatan del 18-nov por $2.009.900 en efectivo dejó EFECTIVO en -$8.040 (el 4x1000 se cobraba sobre todo lo enviado, también el efectivo). En Gastos el efectivo ya estaba exento.
- `RepurchaseEntry.fee_4mil` calcula el 4x1000 solo sobre lo enviado por bancos (`fee_base`) y `_sync_entry_account_movements` reparte la comisión solo entre los medios de banco (si todo es efectivo y hay comisión escrita a mano, sale del efectivo). Aplica a las dos tiendas.
- Solo para envíos creados desde `CASH_FEE_EXEMPT_SINCE` (18-nov-2026 00:00 hora Colombia; `cash_fee_exempt` en `to_dict`): los anteriores conservan su comisión, así no cambian meses cerrados ni saldos (también al editarlos). Lo usan solos Año, Radiografía, comparativo y Flujo de caja (todos leen `fee_4mil`).
- Pruebas: `tests/test_repurchase_fee.py`; ajustadas las que daban por hecho 4x1000 en recompras en efectivo.

## [2026-11-16] - Pagos mixtos: el cierre no cuadraba efectivo y transferencia con Alegra

- Síntoma (cierre del 15-nov de Carreño): la preconsulta decía efectivo $282.800 / transferencia $320.100 y el Reporte diario de Alegra (y el Excel del cierre) efectivo $342.900 / transferencia $260.000; la tarjeta ($40.000) y el total ($642.900) sí coincidían. Diferencia exacta: $60.100.
- Causa (verificada en Alegra): la factura KPC4934 ($170.100, nota "EFECTIVO 60100 QR 110.000") se pagó con dos medios. Desde el 9-nov /invoices no trae `payments` y `ensure_invoice_payments` la ponía completa en su `paymentForm` (DEBIT_TRANSFER). Era el límite anotado el 9-nov: cualquier día con una factura de pago mixto salía descuadrado (y el cierre "no exitoso").
- Arreglo: `app/services/invoice_receipts.py` lee los recibos de pago (`/payments`, del más nuevo al más viejo hasta pasar el día; hoy = 1 página; caché por día pasado y por usuario de Alegra) y arma {factura: [monto, medio]}. `ensure_invoice_payments(invoices, receipts_by_invoice)` usa esa división (`source: 'receipts'`); lo que falte va al medio de paymentForm; si los recibos suman más que `totalPaid`, o Alegra falla, o el día tiene más de 62 días, se sigue con paymentForm como antes. Se aplica en `AlegraClient.get_invoices_by_date` (cierre, preconsulta, validación, Estadísticas por rango) y `AlegraDirectClient.get_all_invoices_for_date_range`. Solo se piden recibos si alguna factura activa llegó sin `payments`. Pruebas con los datos reales del 15-nov: `tests/test_alegra_sin_payments.py`.
- Cierres ya guardados del 9 al 15-nov con una factura de pago mixto quedaron con la división de paymentForm: revisarlos (corrección del admin) si salieron "no exitosos" por esto.

## [2026-11-12] (continuación) - Fecha de negocio de un ajuste manual hecho tarde

- Caso: en Carreño el 5-oct se descontaron dos veces cuota, internet y YouTube (ajuste manual + gastos) y el ajuste de +1.342.728 que lo compensa se hizo el 9-oct; el QR se veía negativo del 6 al 8-oct aunque el saldo final estaba bien.
- `AccountMovement.business_date` (columna nueva, migración en `app/__init__.py`): día al que corresponde un **ajuste manual**. `month_sheet._effective_dates` lo usa (Cuentas → Mes, Flujo de caja de la Radiografía). No cambia montos ni el saldo. `POST /api/accounts/manual-adjustment` acepta `business_date` opcional y `PATCH /api/accounts/movements/<id>/business-date` lo pone o quita (solo ajustes manuales, no futura, no en un mes cerrado en Cuentas → Mes; deja rastro en la descripción). Pruebas: `tests/test_ajuste_con_fecha.py`.
- Datos corregidos en producción el mismo día (por API, saldos de hoy idénticos antes y después): las 7 preguntas de octubre y las fechas reales de las ganancias pagadas el 4/5-nov (Carreño #54, #55, #58; Primavera #50, #51, #60), gastos de antes del saldo inicial de Primavera al 28-oct. Cada registro tocado lleva la nota "Ajuste del 12-nov: …".

## [2026-11-12] - Aviso de gasto repetido en el mes

- Pedido del usuario tras encontrar Alegra pagada dos veces en octubre de Carreño (se dejan los dos). `POST/PUT /api/expenses` responde **409** `{duplicate: true, existing: [...]}` si ya hay en el mismo mes (al que corresponde) un gasto del mismo gasto fijo o de una categoría que se paga una vez al mes (`ONCE_A_MONTH_SUBCATEGORIES`: internet, youtube, alegra, luz, arriendo, cuota de manejo). Sueldos y ganancias no avisan (van por quincena o en partes). Con `confirm_duplicate: true` se guarda igual. Al editar solo avisa si la edición lo vuelve repetido (cambia mes, categoría o gasto fijo). Pruebas: `tests/test_gasto_repetido.py`.

## [2026-11-11] - El admin no podía entrar ("El servidor no responde")

- Síntoma (desde el 10-nov en la tarde): koaj.puertocarreno@gmail.com no entra; las vendedoras sí. Verificado en producción: `/health` sano y un correo inexistente da 401, pero `/auth/login` con ese correo da **500** tanto con la contraseña que tiene el usuario como con una errada a propósito (el frontend reintenta los 500 y muestra "El servidor no responde"). El fallo está al comprobar la contraseña o el contador de intentos de esa cuenta.
- `User.increment_failed_attempts` aguanta `failed_login_attempts` en NULL (antes `None + 1` = 500); `auth.login` trata un `password_hash` dañado (no bcrypt) como contraseña incorrecta y lo deja en el log; el error inesperado hace `rollback` y queda con traza completa (`logger.exception`). Pruebas: `tests/test_login_robusto.py`.
- **Causa real (log de Render):** `Error en login: can't compare offset-naive and offset-aware datetimes`. La cuenta quedó bloqueada (5 intentos fallidos el 10-nov) y en Postgres `users.locked_until` vuelve con zona horaria; `User.is_locked()` lo comparaba con `datetime.utcnow()` (sin zona) y cada login de esa cuenta daba 500, aun pasado el bloqueo de 15 min. Ahora `is_locked` pasa la fecha a UTC sin zona antes de comparar (prueba `test_bloqueo_con_fecha_con_zona_no_revienta`).
- Bloqueo vencido = 5 intentos nuevos: antes el contador seguía en 5 tras los 15 minutos y un solo error volvía a bloquear. Ahora `auth.login` lo pone en cero al vencer el bloqueo (prueba `test_bloqueo_vencido_da_5_intentos_nuevos`). El frontend muestra el 403 de cuenta bloqueada tal cual (ver su CHANGELOG).
- Si tras el deploy responde "Credenciales incorrectas", la contraseña guardada no es la que tiene el usuario: resetearla.

## [2026-11-09] (continuación) - Prueba de llegadas de tarjeta que fallaba

- `tests/test_card_arrivals.py::test_hoja_del_mes_llegadas_aparte_y_comision_informativa` fallaba desde noviembre: el ajuste de "igualar al banco" toma su fecha del reloj real y la prueba (escrita el 15-oct) simula octubre, así que el ajuste caía fuera del mes. No era un error de la plataforma (en producción el reloj real es el correcto). Ahora la prueba fija la fecha del ajuste. Toda la suite pasa.

## [2026-11-09] (continuación) - Arreglo urgente: Alegra dejó de mandar los pagos dentro de las facturas

- Síntoma (cierre del 9-nov de Carreño): al subir el Excel, "Alegra hoy dice $ 0" y el cierre salía "no exitoso". `/api/preconsulta` encontraba las 5 facturas (KPC4886-KPC4890) pero sumaba $0 por medio; igual el 6, 7 y 8-nov. Causa verificada en producción: Alegra ya no incluye `payments` en `/invoices` (cambio de Alegra; el cierre del 8-nov todavía se validó bien). Cada factura sigue trayendo `paymentForm` (CASH, DEBIT_CARD, CREDIT_CARD, DEBIT_TRANSFER) y `totalPaid`.
- `app/utils/formatters.py`: `ensure_invoice_payments` arma el pago con `paymentForm` + `totalPaid` cuando falta el detalle (`synthesized: True`; si Alegra vuelve a mandar `payments` se usan tal cual; anuladas y sin pagar no inventan pagos) y `payment_form_method` (DEBIT_TRANSFER = transferencia, no débito). Se aplica en `AlegraClient.get_invoices_by_date` (cierre, preconsulta, validación, copia de facturas), `get_invoices_by_date_range` y `AlegraDirectClient.get_all_invoices_for_date_range` (Estadísticas). Límite: una factura pagada con dos medios queda en el de su paymentForm (Alegra ya no manda la división); Cuentas → Mes no cambia (usa los recibos de pago, `/payments`).
- Tests: `tests/test_alegra_sin_payments.py` (2, nuevo; las 5 facturas reales del 9-nov: efectivo 159.800, transferencia 301.800, débito 357.700 = 819.300). Suite: 377 pasan; solo falla la de siempre.

## [2026-11-09] (continuación) - Solo lectura puede usar Ajustes de inventario; cierre del 6-nov corregido

- Pedido del usuario: el admin de solo lectura (koaj.carreno.primavera@gmail.com) puede hacer TODO en Gestión → Ajustes de inventario (crear conteo, cambio de prenda y redimir tarjeta regalo, cancelar, aceptar —crea el ajuste en Alegra— y rechazar) y nada más. `app/middlewares/auth.py`: `READ_ONLY_ALLOWED_BLUEPRINTS = {'inventory_requests'}`. `tests/test_inventory_requests.py` actualizado (el de solo lectura crea, rechaza y acepta; en Gastos sigue con 403).
- Producción (2026-11-09, con la corrección de cierres): cierre del 6-nov de Carreño corregido (KPC4868 $59.900 en efectivo; efectivo a consignar $219.700 sin el préstamo de $3.700 ya repuesto, QR $1.173.815, datáfono $903.400, excedente de datáfono $39.800 por un cambio de prenda). Acreditado: EFECTIVO +219.700, QR +1.173.815, ADDI + DATÁFONO +39.800 (excedente); Cuentas → Mes del 6-nov con $59.900 pasados de QR a efectivo; total $2.296.915 igual a Alegra.
- El cierre del 9-nov de Carreño salió "no exitoso" aunque cuadra con Alegra (efectivo 159.800 + excedente 200, transferencias 301.800, datáfono 357.700): al enviarlo no se pudo leer Alegra y comparó contra $0. Se resuelve reenviándolo desde Cierre de Caja.

## [2026-11-09] (continuación) - Corrección de cierres por el admin + aviso de cierres no exitosos

- Pedido del usuario (cierre del 6-nov de Carreño: la factura KPC4868 de $59.900 se pagó en efectivo y quedó como transferencia en Alegra; el cierre salió "no exitoso" y no pasaba a Cuentas). Regla del usuario: no importa que Alegra quede con el medio de pago mal; el TOTAL de ventas del día debe ser igual entre Alegra y la plataforma, y en la plataforma todo debe quedar como pasó de verdad.
- `app/services/closing_corrections.py` + `app/routes/closing_corrections.py` (nuevos): `GET /api/closing-corrections` (cierres no exitosos sin sincronizar + corregidos de 90 días, con la venta de Alegra del día por medio) y `POST /api/closing-corrections/<AAAA-MM-DD>` (venta real por medio, excedentes y nota obligatoria). Solo admin (el de solo lectura no, aunque entre como admin). Valida que la venta sume el total de Alegra del día (los excedentes van aparte); efectivo a consignar = venta en efectivo + excedente en efectivo − gastos de la caja de ese día; crea las correcciones de medio del día en Cuentas → Mes (`SaleMethodCorrection` con nota "Corrección del cierre AAAA-MM-DD", una nueva reemplaza las anteriores); deja el cierre `validation_status='corrected'` (se puede sincronizar) con rastro en `cash_closings.correction_log` (quién, cuándo, nota, antes y después) y lo pasa a Cuentas enseguida. No corrige un cierre ya sincronizado ni de un mes cerrado.
- `GET /api/cash_closing/pending-dates` ahora trae también `unsuccessful_closings` (cierres guardados no exitosos sin corregir, 60 días) para el aviso rojo de Cierre de Caja.
- Columna nueva `cash_closings.correction_log` (migración en `app/__init__.py`).
- Tests: `tests/test_closing_corrections.py` (3, nuevo; el caso real del 6-nov). Suite: 375 pasan; solo falla la de siempre.

## [2026-11-09] (continuación) - Verificación completa de la Radiografía en producción

- Tras el deploy del arreglo del stock (751f893), verificado en las dos tiendas (solo lectura):
  - Inventario: Carreño 49 s la primera vez (antes 500 a los 120 s), Primavera 60 s; Estadísticas → Prendas (stock) responde en las dos (Carreño 94 s cuando le tocó cargar a otro proceso del servidor: hay que vigilarlo, ver MEJORAS_PENDIENTES).
  - Cuadre (oct y nov-2026): ventas del Mes = Año; lo que quedó = ganancia real de Cuentas → Año; flujo de caja cuadra y cada cuenta = Cuentas → Mes; puente utilidad → plata; plata de hoy = Resumen; préstamos = sus tarjetas; Comparativo = cada tienda y "Las dos" = suma; deuda entre tiendas $9.816.659. Sin diferencias.
  - Exportar: las 9 descargas (Mes, Año, Inventario, Flujo en las dos tiendas + Comparativo) en Excel y PDF, con las mismas cifras de la pantalla; botones probados en el navegador (computador y celular, sin desborde).
- Arreglo: el PDF del inventario dejaba una hoja en blanco antes de "Prendas quietas" (el título se pegaba a una tabla de 173 filas); ahora el título solo se mantiene pegado a su tabla si es corta (hasta 30 filas).

## [2026-11-09] (continuación) - Arreglo: el stock de Alegra pasaba de 120 s (Inventario y Prendas en error 500)

- Al probar la Fase 6 en producción, Radiografía → Inventario y Estadísticas → Prendas (stock) daban error 500 a los 120 s en las dos tiendas (el servidor corta ahí): `AlegraClient.get_active_items()` pedía las ~57 páginas de 30 productos una por una y hoy tardaba más de 120 s (en la Fase 3 tardaba 60-70 s). No era la exportación.
- `_fetch_all_active_items` ahora pide `ITEMS_PARALLEL = 4` páginas a la vez, las procesa en orden y para en la primera corta o repetida; si Alegra responde 429/503 la sesión reintenta con espera (Retry ya existente) y si una página falla no se devuelve una lista a medias. Lo usan todas las pantallas que leen la lista de productos (Estadísticas → Inventario y Prendas, Radiografía → Inventario, ajustes de inventario, reconstrucción 2025).
- Tests: `test_estadisticas_fase_a.py` actualizado (4 llamadas por tanda) y uno nuevo con dos tandas de páginas, en orden.
- Fase 6 verificada en producción (sin el inventario, pendiente de este arreglo): Mes, Año, Flujo de caja y Comparativo en Excel y PDF en las dos tiendas, con las mismas cifras de la pantalla.

## [2026-11-09] (continuación) - Radiografía, Fase 6: exportar a Excel y PDF

- `app/services/radiografia_export.py` (nuevo): cada vista (Mes, Año, Inventario, Flujo de caja, Comparativo) con `&format=xlsx` o `&format=pdf` devuelve el archivo armado con la MISMA respuesta de la pantalla (no recalcula). Excel (openpyxl): hoja "Radiografía" con todas las secciones (números con formato de pesos, % y miles), las listas largas en su propia hoja (detalle de salidas, por tipo de prenda, prendas quietas) y hoja "Notas" con los avisos de la pantalla, fórmulas, margen y qué es ESTIMADO. PDF (reportlab, horizontal): las mismas secciones y notas. Nombre: `radiografia_<vista>_<tienda>_<periodo>.<xlsx|pdf>` (comparativo sin tienda). `format` distinto de xlsx/pdf → 400. Admin y viewer.
- El aviso "Las cuentas se llevan en la plataforma desde el …" del Flujo de caja ahora con la fecha en dd/mm/aaaa.
- Tests: `tests/test_radiografia_export.py` (6, nuevo: cada vista en los dos formatos con las cifras de la pantalla, inventario, por tienda, viewer, mes futuro y sin gastos). Suite: 371 pasan; solo falla la de siempre (`test_card_arrivals.py::test_hoja_del_mes_llegadas_aparte_y_comision_informativa`).

## [2026-11-09] (continuación) - Radiografía, Fase 5 verificada en producción

- Verificado (oct y nov-2026, solo lectura): cada tienda igual a su Mes y su Flujo de caja; "Las dos" = suma exacta (oct: ventas $56.012.937, utilidad neta $837.210, lo que quedó $9.148.983; nov: ventas $16.316.032); hoy: plata $15.987.047, lo que debe sin la otra tienda $73.742.973, préstamo entre tiendas $9.816.659 aparte.
- Arreglo: el inventario del comparativo usa la foto de Alegra del mes elegido (o la más reciente anterior), no la última (al mirar octubre salía la del 9-nov).

## [2026-11-09] (continuación) - Radiografía, Fase 5: comparativo y consolidado

- `app/services/radiografia_compare.py` (nuevo) + `GET /api/radiografia/compare?year=&month=` (admin y viewer; 403 si el usuario no ve las dos tiendas). No recalcula: toma el Mes (Fase 1) y el Flujo de caja (Fase 4) de cada tienda (`build_cash_flow` acepta `month_data` para no calcular el mes dos veces).
- Columna "Las dos": ventas, costo estimado, gastos, utilidad, cuotas, recompras, lo que quedó, transacciones, punto de equilibrio, plata y lo de hoy sumados; los porcentajes (márgenes, ticket, descuentos, gastos y nómina ÷ ventas) salen de las sumas. Si una tienda no tiene gastos en el mes, la utilidad de las dos no se suma ("sin gastos").
- El préstamo entre tiendas no aparece en "Las dos": la deuda se quita de lo que le deben, lo que debe y los avisos; lo que una tienda le pagó a la otra y llegó a una cuenta de ella se cancela en entradas y salidas (queda solo lo que salió de las dos, como el 4x1000 o abonos en ganancias de los dueños: `inter_store_net`).
- Inventario: última foto de fin de mes de Alegra (`InventorySnapshot`) a precio de venta y a costo ESTIMADO (no pide el stock de las dos tiendas a Alegra).
- Arreglo (Fase 1): la Radiografía del mes se caía (error 500) en un mes sin ningún día cargado (el día 1 antes del cron, o una tienda sin facturas) al calcular "el mismo mes del año pasado"; también quedaba acotado el 29 de febrero.
- Tests: `tests/test_radiografia_compare.py` (3, nuevo) y uno nuevo en `test_radiografia_month.py`. Suite: 365 pasan; solo falla la de siempre (`test_card_arrivals.py::test_hoja_del_mes_llegadas_aparte_y_comision_informativa`).

## [2026-11-09] (continuación) - Radiografía, Fase 4 verificada en producción

- Verificado en las dos tiendas (oct y nov-2026, solo lectura): la plata del mes cuadra (inicial + entradas − salidas + ajustes + traslados = final) y cada cuenta da igual que Cuentas → Mes; la plata de hoy = suma de Resumen (Carreño $7.465.006, Primavera $8.522.041); deuda entre tiendas $9.816.659 y préstamos (mamá de Angie $7.500.000, don Miguel $66.242.973) iguales a sus tarjetas; Jhonatan en $0 en las dos (las compras igualan lo enviado).
- Arreglo: el interés de una cuota ahora se ve en el detalle de "Gastos financieros" ("Interés de: …") y la cuota muestra solo el capital (antes los financieros de Primavera salían sin detalle).

## [2026-11-09] (continuación) - Radiografía, Fase 4: flujo de caja

- `app/services/radiografia_cashflow.py` (nuevo) + `GET /api/radiografia/cash-flow?year=&month=` (admin y viewer, solo lee).
- La plata del mes (por fecha, las mismas cuentas y saldos de Cuentas → Mes): saldo inicial y final por cuenta, lo que entró (ventas de los cierres, llegadas de datáfono/Addi/Bold, excedentes, devoluciones, ingresos extra) y lo que salió por clase (recompras con su 4x1000, fletes, operativos, financieros con el interés de las cuotas, cuotas, inversiones, préstamos, retiros). Traslados entre cuentas propias aparte (no cuentan) y ajustes a mano en su línea. Los gastos "de la caja del día" se suman a las ventas y se restan en su clase (el cierre ya los había descontado del efectivo). Cuadra: inicial + entradas − salidas + ajustes + traslados = final.
- Utilidad contra plata: utilidad neta del mes (Fase 1) + costo estimado + comisiones sin registrar − recompras − cuotas − inversiones − préstamos − retiros + excedentes + ajustes + diferencias de fechas = cambio en la plata.
- Hoy: lo que le deben (por llegar con fecha, préstamos a empleadas, la otra tienda, plata en manos de Jhonatan) y lo que debe (préstamos de la Fase 0c, la otra tienda). "Cuánto se puede retirar" (ESTIMADO) = plata en las cuentas hoy (con AHORRO; sin lo por llegar si la cuenta ADDI + DATÁFONO todavía no es "plata real del banco"); aparte y SIN restarse solos: gastos fijos sin registrar este mes (sin cuotas ni ganancias de socios), cuotas de préstamos sin pagar este mes, falta por recomprar de lo vendido (costo estimado − recompras del mes) y la deuda con la otra tienda; "quedarían si se pagara todo" = plata − avisos (valor aproximado).
- Tests: `tests/test_radiografia_cashflow.py` (3, nuevo). Suite: 361 pasan; la única que falla es la que ya fallaba (`test_card_arrivals.py::test_hoja_del_mes_llegadas_aparte_y_comision_informativa`).

## [2026-11-09] (continuación) - Radiografía, Fase 3: el inventario

- `app/services/radiografia_inventory.py` (nuevo) + `GET /api/radiografia/inventory?quiet=60|90|180` (admin y viewer, solo lee; usa la lista de ítems de Alegra en caché, la misma de Prendas).
- Valor del stock de hoy a precio de lista y a costo ESTIMADO (sin obsoletos `*`, bolsa ni tarjetas; los negativos y sin precio no suman y se avisan), días de inventario (valor ÷ precio de lista vendido al día en los últimos 90 días con prendas cargadas), rotación al año ESTIMADA (lo vendido en hasta 365 días llevado a 12 meses ÷ inventario de HOY: las fotos de fin de mes de Carreño antes del 7-oct-2026 están infladas por la anulación de 2025).
- Prendas quietas: con stock, sin venta y sin llegada (compras guardadas) en N días, con su plata parada (stock × precio × (1 − margen)). Una tienda que abrió hace poco (primer día de ventas más de un mes después del 1-ene, Primavera) cuenta todo como llegado ese día.
- Por tipo de prenda y por departamento (`parse_garment`): vendidas, ventas, descuento %, utilidad estimada, stock, valor a costo, días de inventario y plata parada; las que más y menos rotan.
- Tests: `tests/test_radiografia_inventory.py` (4, nuevo; Alegra simulado).
- Datos: inventario de Primavera de oct-2026 vuelto a pedir a Alegra (pedido del usuario, 2026-11-09): 329.600 → 578.300 al 31-oct. Sigue bajo: en Alegra la mercancía de Primavera figura entrando en noviembre.

## [2026-11-09] (continuación) - Radiografía Año: nota del ajuste de 2025 en el inventario

- Pedido del usuario: el mes del ajuste de salida de la reconstrucción de 2025 (R3, en Carreño el 07/10/2026, $395.721.300) explica que esa baja del inventario no es mercancía vendida. `radiografia_year._adjustment_note` lee el estado guardado del ajuste (`history_2025.adjustment_state`: fecha, valor y números de Alegra) y agrega `inventario_nota`, `inventario_ajuste_2025` y `inventario_cambio_sin_ajuste`, más un aviso. Solo nota: ninguna cifra cambia. Test nuevo en `tests/test_radiografia_year.py`.

## [2026-11-09] - Radiografía, Fase 2: el año

- `app/services/radiografia_year.py` (nuevo) + `GET /api/radiografia/year?year` (admin y viewer, solo lee, 2026 hasta el año en curso).
- Por mes: ventas, vs. mismo mes del año pasado (venta real; mes en curso por los mismos días), precio de lista, descuentos, costo ESTIMADO, fletes, utilidad bruta, gastos operativos y financieros, utilidad neta, cuotas, recompras, lo que quedó, transacciones, ticket, unidades e inventario de fin de mes (precio de venta, a costo ESTIMADO y cambio).
- Parte de `monthly_summary.build_year` para cuadrar al peso con Cuentas → Año, con las cifras escritas a mano: ventas/recompras/inventario a mano mandan; gastos a mano son el total de todo (no se separan; el mes se marca y las cuotas quedan en 0, como en Año). "Lo que quedó" = ganancia real de Año.
- Un mes sin gastos no inventa utilidad neta (None). Totales: ventas y bruta de los meses con datos; gastos y neta solo de los meses con gastos; lo que quedó de los mismos meses que suma Año. Promedios solo de meses cerrados. Mejor y peor mes en ventas.
- Tests: `tests/test_radiografia_year.py` (4, nuevo).

## [2026-11-06] (continuación) - Radiografía del mes: tarjetas regalo en el costo

Encontrado verificando en producción: en Carreño los descuentos daban negativos (oct: precio de lista $41.559.000 vs ventas $44.553.030) porque las ventas de Alegra incluyen las **tarjetas regalo vendidas** (32 renglones en oct según Alegra) y el precio de lista no. Además la utilidad quedaba inflada: la tarjeta se canjea después por ropa con un ajuste de inventario, sin factura, y ese costo nunca aparecía. Ahora la tarjeta vendida se costea al venderla (valor × (1 − margen)) junto con la ropa; descuentos = ropa + tarjetas + bolsas − ventas. Las ventas no cambian (igual que Año). `statement` trae `ropa_lista`, `tarjetas_regalo`, `bolsas`. Test ajustado.

## [2026-11-06] (continuación) - Radiografía, Fase 1: el mes

- `app/services/radiografia_month.py` (nuevo) + `app/routes/radiografia.py` (`GET /api/radiografia/month?year&month&target`, admin y viewer, solo lee, desde ene-2026).
- Estado de resultados con costo ESTIMADO (precio de lista × (1 − margen)), fletes, gastos operativos, financieros (4x1000 de gastos y recompras + interés de las cuotas + comisiones calculadas si no están registradas, marcadas), utilidad bruta/operacional/neta, cuotas (capital), recompras y **"lo que quedó" = ganancia real de Cuentas → Año** (solo lo registrado; probado en el test).
- Indicadores: transacciones, ticket, unidades, prendas por factura, descuentos %, gastos/ventas y nómina/ventas (sin gastos → None, no se inventa).
- Comparaciones: mes anterior por los mismos días (mes en curso o con días sin cargar), mismo mes del año pasado con la venta real de 2025 (sin datos → None), y gastos/utilidad contra el mes anterior solo entre meses cerrados con gastos.
- Punto de equilibrio: gastos fijos que restan utilidad (de cada uno el mayor entre su valor y lo pagado; sin retiros ni cuotas) ÷ margen de contribución; diario por días calendario; versión "cubriendo también las cuotas"; avance; ritmo del mes en curso (ESTIMADO); ventas para una utilidad que se escribe (no se guarda).
- Salidas del mes por clase con "¿baja la utilidad?" y "¿se resta en lo que quedó?".
- Avisos: días sin cargar en la copia (una tienda que abrió a mitad de mes solo se avisa), días sin prendas, mes sin gastos, mes en curso.
- `utility_lines` (radiografia.py): las comisiones calculadas no registradas bajan la utilidad pero no "lo que quedó". Tests: `tests/test_radiografia_month.py` (5, nuevo).

## [2026-11-06] (continuación) - Préstamos: interés del mes repartido si la cuota se paga en partes

Encontrado al cargar los préstamos en producción: la cuota 1 del de 37M ($951.000) se pagó en dos partes ($530.000 descontados del préstamo + $421.000 en efectivo) y el interés del mes solo se cobraba al primer pago (quedaba en $530.000 en vez de ≈ $708.106) y la deuda bajaba de más. Ahora el interés del mes (saldo × tasa) se cubre con los pagos de ese mes en orden y el resto baja la deuda. Test nuevo con el caso real (9 en `tests/test_loans.py`).

**Cargado en producción 2026-11-06 (pedido del usuario):** préstamo 1 (Carreño, mamá de Angie $7.500.000), 2-4 (Primavera, don Miguel 20M/10M/37M con tasas estimadas), cuotas descontadas ($554.633 del de 20M, $530.000 del de 37M) y los gastos 63 ($527.600, préstamo 10M) y 64 ($421.000, préstamo 37M) desde EFECTIVO de Primavera (bajó de $6.626.268 a $5.677.668). Verificado: Año de Carreño oct (gastos $15.058.640, cuotas $1.506.000, ganancias iguales) y Primavera nov (la ganancia real bajó exactamente $948.600).

## [2026-11-06] (continuación) - Radiografía, Fase 0c: préstamos de cada tienda

Pedido del usuario: una tarjeta por deuda (mamá de Angie en Carreño; don Miguel BBVA en Primavera con sus 3 préstamos) que baje con cada pago, con el detalle al darle clic, y avisos.

- `app/models/loan.py` (nuevo, por tienda): `Loan` (tarjeta `group_name`, monto, fecha, plazo, tasa mensual con marca ESTIMADO, cuota o libre, día de aviso, gasto fijo, `history` con rastro) y `LoanPayment` (`pago` ligado a un gasto, `descontado` del mismo préstamo, `ajuste` de saldo con nota).
- `app/services/loans.py` (nuevo): cuota fija, tasa desde cuota y plazo (búsqueda por mitades), cuotas que faltan, tabla de pagos (interés = saldo × tasa una vez por mes; sin tasa todo baja la deuda). Al editar: cambiar plazo o tasa recalcula la cuota, cambiar la cuota recalcula la tasa (ESTIMADO); cada cambio queda en `history`.
- Pago con plata = **un solo registro**: gasto de cuota de crédito con `expenses.loan_id` (desde la tarjeta o desde Gastos) que mueve la cuenta y crea/actualiza/borra su `LoanPayment`. La cuota descontada del préstamo no mueve cuentas ni es gasto del mes.
- **Interés como gasto financiero**: en Cuentas → Año y en el comparativo la parte de interés de cada cuota (de préstamos con tasa) pasa de "cuotas" a gastos operativos (financiero); la ganancia real resta lo mismo.
- Rutas `app/routes/loans.py`: `GET /api/loans` (admin y viewer), `POST`, `PUT /api/loans/<id>`, `POST /api/loans/<id>/payments` (descontado/ajuste), `DELETE /api/loans/payments/<id>`.
- Recordatorios (`app/services/reminders.py`): `loans-AAAA-MM` desde el día de aviso (25) hasta que se registre la cuota del mes; `fixed-AAAA-MM` con los gastos fijos sin registrar desde 2 días antes de fin de mes (30 → 28, 31 → 29, febrero → 26). No restan nada solos.
- Tablas nuevas `loans`, `loan_payments` (create_all) y columna `expenses.loan_id`. Tests: `tests/test_loans.py` (8, nuevo).

## [2026-11-06] (continuación) - Radiografía, Fase 0b: deuda de Primavera con Carreño

Pedido del usuario: ver lo que Primavera le debe a Carreño ($9.816.659 al 6-nov-2026) en una tarjeta conectada a las cuentas que baje con cada pago.

- `app/services/inter_store_debt.py` (nuevo): saldo = partida (app_settings `inter_store_debt`, compartido) + préstamos de Carreño a Primavera − abonos de Primavera − devoluciones anotadas a mano en Carreño, desde la fecha de partida; lo anterior queda como historial. Cambiar la partida exige nota y queda en `history` (quién, cuándo, antes y después).
- Nueva salida `pago_prestamo_tienda` ("Pago a otra tienda (abono a la deuda)"): baja las cuentas de la que paga y la deuda; **no es gasto** (va con los préstamos en Año, clase préstamo en la Radiografía).
- Préstamos y abonos entre tiendas piden **para qué fue** (`purpose`): recompra de la otra tienda, llegó a una cuenta de la otra tienda (`arrived_method`), ganancias de los dueños (solo abonos) u otra cosa. Registros espejo que se crean, editan y borran solos y no se tocan por su lado (400): recompra en la otra tienda sin mover sus cuentas ni 4x1000, con la nota "No se movió en cuentas: lo pagó …" (`RepurchaseEntry.paid_by_store`, `linked_expense_id`), o entrada en la cuenta donde llegó (`Expense.linked_from_id`; nueva entrada `prestamo_recibido_tienda` cuando presta Carreño). El espejo no baja la deuda otra vez.
- `GET /api/inter-store-debt` (admin y viewer, mismo saldo en las dos tiendas con `perspective`) y `PUT /api/inter-store-debt/opening` (admin, con nota).
- Columnas nuevas (migración en `app/__init__.py`): `expenses.purpose`, `arrived_method`, `linked_from_id`; `repurchase_entries.paid_by_store`, `linked_expense_id`.
- Integralidad: un préstamo entre tiendas nuevo sin "para qué fue" da 400 (el frontend del mismo día lo pide); los viejos se editan sin pedirlo. Tests: `tests/test_inter_store_debt.py` (8, nuevo); ajustados `test_expenses.py` y `test_monthly_summary.py`.
- En producción (revisado 2026-11-06) no hay préstamos ni devoluciones entre tiendas registrados: el historial está vacío y el saldo arranca en $9.816.659.

## [2026-11-06] - Radiografía financiera, Fase 0: reglas comunes en un solo lugar

Plan: `docs/PLAN_RADIOGRAFIA.md` (cerrado con el usuario en 8 rondas). Sin tablas nuevas.

- `app/services/radiografia.py` (nuevo): mapa categoría → clase de cada salida (costo de mercancía, operativo, financiero, cuota de crédito, inversión, préstamo, retiro de socio; una categoría desconocida resta como operativo), costo estimado (precio de lista × (1 − margen)), estado de resultados del mes, punto de equilibrio, ventas para una utilidad, división por cero → None, mismos días del mes anterior y valor diario (las dos tiendas abren todos los días).
- **Decisión del usuario: la cuota de crédito no es gasto operativo** (es devolver un préstamo), pero la plata sale. `monthly_summary` toma las categorías de este módulo: `gastos_operativos` ya no incluye `cuota_credito`; nuevo campo `cuotas` por mes y en el total. **La ganancia neta y la real no cambian** (restan gastos + cuotas), así que la regla 70/30 tampoco. Si los gastos de un mes se escribieron a mano, se entiende que ya traen las cuotas (`cuotas_en_gastos`, no se restan dos veces).
- Comparativo de tiendas (`_operational_metrics`): nuevo `expenses_debt` (cuotas); `expenses_other` ya no las incluye.
- Tests: `tests/test_radiografia.py` (5, nuevo) + 2 en `test_monthly_summary.py` + comparativo en `test_finance.py`.
- Plantilla de gastos fijos: "Cuota Scotiabank" pasa a "Cuota banco" (valor libre, día 25) y se quita la cuota de manejo Bancolombia (pedido del usuario).
- **Verificado en producción (solo lectura, 2026-11-06):** Año de las dos tiendas igual a los pantallazos del usuario. Única cuota registrada: Carreño oct $1.506.000 (con 4x1000) → tras el deploy, gastos operativos de oct deben bajar de $16.564.640 a $15.058.640 y la ganancia neta ($27.988.390) y la real ($2.308.340) quedar iguales. Comprobación del 35 %: Carreño sep+oct recompras $49.553.722 vs llegadas a precio de venta $79.682.150 = 62 % (65 % esperado). Primavera no tiene compras en Alegra (la mercancía entra por ajustes de inventario).
- **Creados en producción (pedido del usuario):** 13 gastos fijos por tienda (ids 1-13 Carreño, 14-26 Primavera) con su lista: cuota mamá de Angie (Carreño, $0 libre) / BBVA don Miguel (Primavera, $2.033.233), día 25; sueldos empleadas (Carreño $1.500.000, Primavera $1.525.000 por quincena); sueldo Jhonatan por recompras; internet, YouTube, Alegra, luz, arriendo; ganancias de Jhonatan, Cristian y José ($1.000.000 de referencia, retiro de socio).

## [2026-11-03] (continuación) - Varias tarjetas regalo en una redención

Caso real del grupo: "Entra 15500007, 15500009, 155000010, 155000012 (4 tarjetas de $50.000) y sale 105225119908 y 1051429990034, excedente 20.000 efectivo". Solo se podía una tarjeta por solicitud.

- `tarjeta_regalo` acepta `gift_card_codes` (lista; cada código es una tarjeta que entra 1). Se sigue aceptando `gift_card_code` (uno solo) por si hay una página vieja abierta. Tarjetas repetidas o un código que no es tarjeta dan 400; la regla de nunca devolver plata usa la suma de todas las tarjetas.
- Tests: 1 nuevo con el caso real (14 en `tests/test_inventory_requests.py`).

## [2026-11-03] (continuación) - Nunca se devuelve plata, también en tarjeta regalo

Regla del usuario: nunca se devuelve dinero, en ningún caso.

- `tarjeta_regalo` valida igual que `cambio_prenda`: 400 si lo que sale vale menos que la tarjeta (debe llevar otra prenda) o si vale más y falta el excedente con su medio (`check_never_refund` en `app/services/inventory_requests.py`).
- Tests: 1 nuevo (13). Suite 319/320 con el parche de WMI (la que falla, de llegadas datáfono/Addi, ya fallaba antes).

## [2026-11-03] (continuación) - Cambio de prenda en las solicitudes de ajuste

El usuario aclaró que un cambio de prenda siempre es un ajuste (entra la que devuelven, sale la que se llevan), que lo que sale vale igual o más y que nunca se devuelve plata: no depende del contador.

- Tipo `cambio_prenda`: `in_lines` (entran) + `lines` (salen). 400 si lo que sale vale menos que lo que entra (precio de venta de Alegra) o si vale más y no viene el excedente con su medio. Una tarjeta regalo no puede ser ni la que entra (para eso está "Redimir tarjeta regalo") ni la que sale.
- Cada renglón guarda el precio; `to_dict` trae `price_difference` (tarjeta regalo y cambio). Las observaciones del ajuste llevan el excedente en los dos tipos.
- Tests: 2 nuevos (12 en `tests/test_inventory_requests.py`).

## [2026-11-03] - Solicitudes de ajuste de inventario (Fase 1, backend)

Pedido del usuario: que las vendedoras registren los ajustes (conteo de inventario y redimir tarjeta regalo) y que solo se apliquen en Alegra cuando el admin los acepte. Plan: `docs/PLAN_AJUSTES_INVENTARIO.md`. Cambios de prenda quedan fuera hasta hablar con el contador.

- Tabla nueva `inventory_requests` (por tienda; `db.create_all` la crea). Estados pendiente / aplicando / revisar / aplicada / rechazada / cancelada.
- `/api/inventory-requests`: `GET lookup?code=` (nombre y existencia de la prenda; el código se busca al final del nombre de la variante), `GET` (abiertas o `?status=all`), `POST` (sales y admin; no toca Alegra, guarda la diferencia del conteo contra Alegra), `POST <id>/cancel`; solo admin: `GET <id>/check` (existencia de hoy y avisos), `POST <id>/approve`, `POST approve-all`, `POST <id>/reject` (con motivo).
- Al aceptar: relee cada ítem en Alegra, usa su costo promedio y la bodega por defecto, no deja existencias en negativo, fecha = día de la solicitud. Marca `[KOAJ-AJ-<id>]` en observaciones: si Alegra no responde queda "revisar" y al reintentar se busca primero en los ajustes de ese día. Un "aplicando" de más de 5 min se puede retomar. Tras aplicar se borra la caché de ítems de la tienda.
- `AlegraClient.get_item`, `get_inventory_adjustments`, `invalidate_items_cache`; `TTLCache.delete`.
- Recordatorio del admin "N ajustes de inventario por aceptar" (prioridad 0; la llave cambia con cada solicitud nueva).
- Tests: `tests/test_inventory_requests.py` (10). Suite 316/317 con el parche de WMI; la que falla (`test_card_arrivals.py::test_hoja_del_mes_llegadas_aparte_y_comision_informativa`) ya fallaba antes de este cambio.

## [2026-10-30] (continuación) - Gastos operativos del cierre pasan a Cuentas → Gastos

Pedido del usuario: los gastos operativos que se sacan de la caja y se escriben en el cierre deben quedar en Gastos con su descripción.

- `POST /api/sum_payments` acepta `gastos_detalle: [{concepto, valor, subcategoria}]` (popup del frontend). Se valida antes de consultar Alegra (400 si falta concepto/valor o si no suma `gastos_operativos`). Subcategorías permitidas: operativo, flete, moto_carro, aseo, inversion.
- Después de guardar el cierre, `_sync_closing_expenses` reemplaza los gastos de ese día marcados con la nota "Gasto operativo del cierre de caja AAAA-MM-DD" por las líneas nuevas, con `account_mode='caja'` (no vuelven a descontar EFECTIVO: el cierre ya abona lo que quedó). Si el cierre ya se sincronizó con Cuentas no se tocan (se corrigen en Gastos). Sin `gastos_detalle` (página vieja en el navegador o llamada directa a la API) y con gastos > 0, igual se crea un gasto con la nota del cierre o "Gasto del cierre sin descripción" (respaldo pedido por el usuario: ningún descuento sin registro); sin gastos no se toca Gastos. Igual de aditivo que la persistencia del cierre: si falla, el cierre queda y solo se loguea.
- Tests: `tests/test_gastos_cierre.py` (4). Suite 307/307 con el parche de WMI.
- Hecho a mano en producción (Primavera): cierre del 29-oct con el Excel (exitoso, consignar 891.800) y gastos 33 "Escalera" 290.000 y 34 "Arreglo de vestieres: puerta y material" 160.000 con esa misma nota; sincronizado: EFECTIVO 3.234.000, QR 3.059.196.

## [2026-10-30] - Excel del cierre: el total de Alegra sale de la fila "Total"

Bug real (cierre del 29-oct en Primavera): la vendedora escribió la venta en "Total Alegra" y dejó "Total Facturación Electrónica" en 0, y la carga del Excel avisaba "En el Excel el total de Alegra es $ 0, pero Alegra hoy dice $ 2.094.700" aunque todo cuadraba.

- `app/services/closing_excel.py`: `excel_alegra.total` se lee de la fila "Total" (= FE + Total Alegra); si no está, se suman las dos filas. Solo afecta el aviso, no los valores del formulario.
- Test nuevo en `tests/test_closing_excel.py` (6/6 con el parche de WMI; repetir en el PC personal).

## [2026-10-29] (continuación) - Administrador de solo lectura

Pedido del usuario: un usuario que ve todo lo que ve el admin, en las dos tiendas, pero no puede modificar nada.

- Rol nuevo `viewer` (`READ_ONLY_ROLE` y `VALID_ROLES` en `app/models/user.py`); se puede crear y editar desde `/api/users`.
- `token_required` (`app/middlewares/auth.py`, `_apply_read_only`): el usuario de solo lectura queda como `role: 'admin'` con `read_only: True` en `g.current_user` (así pasa todos los chequeos de admin para VER), y cualquier método distinto de GET/HEAD se rechaza con 403 `{read_only: true}` antes de llegar a la ruta. Única excepción: `inventory.upload_inventory_file` (analiza un archivo, no guarda nada). Tampoco puede cambiar su propia contraseña (lo hace el admin).
- `stores_for_user` (`app/stores.py`): opera las dos tiendas, como el admin. El login devuelve `read_only`.
- Tests: `tests/test_read_only_user.py` (3). Suite completa 302/302 (con el parche de WMI; repetir en el PC personal).

## [2026-10-29] - Primavera: los cierres empiezan el 29-oct

Pedido del usuario: el 28-oct tampoco se pudo vender por la plataforma (se vendió a mano); esas ventas se cargaron directo en Alegra y el cierre del 28 no se pide.

- `closings_start` de Primavera pasa a 2026-10-29 (`app/stores.py`).
- En Alegra de Primavera (por API, no es código): ajuste de entrada 4 y facturas 64-76 del 28-oct (total $859.500: efectivo $289.200 en Caja general, QR $570.300), vendedora YESICA; inventario de lo vendido de nuevo en 0.
- En la plataforma (Primavera): ajuste manual EFECTIVO +289.200 y QR +570.300 (sin gastos el 28), recibos y copia de facturas recargados.
- Test ajustado: `test_cierres_pendientes_no_cuentan_antes_del_primer_cierre_de_la_tienda`.

## [2026-10-28] (continuación) - Primavera: los cierres empiezan el 28-oct

Pedido del usuario: las ventas del 25 al 27-oct (hechas a mano) se cargaron directo en Alegra, sin cierre; los cierres de Primavera arrancan el 28-oct.

- `opening_date` pasa a `closings_start` (`app/stores.py`, Primavera = 2026-10-28) y `get_opening_date` a `get_closings_start`. Solo lo usa el ancla del aviso de "cierre pendiente" (`_get_or_init_pending_closings_tracking_start`).
- Saldo de Cuentas → Resumen del 25 al 27: con ajuste manual por la plata real (sin cierres); los gastos del 27 en Cuentas → Gastos con "De la caja del día". Las ventas de Mes y Año salen de Alegra.
- En Alegra (por API, no es código): BLUSA 44900 y SHORT 105900 creados en las dos tiendas; en Carreño se desactivaron las 5 variantes de "*****" (id 2304) que repetían los códigos del Boxer 29900.
- Test ajustado: `test_cierres_pendientes_no_cuentan_antes_del_primer_cierre_de_la_tienda`. Suite completa 299/299 (con el parche de WMI; repetir en el PC personal).

## [2026-10-28] - Primavera: fecha de apertura (25-oct) y credenciales de Alegra

Pedido del usuario: Primavera abrió el 25-oct-2026; los días de cierre anteriores no cuentan.

- `opening_date` en `STORES` (`app/stores.py`, Primavera = 2026-10-25) y `get_opening_date(code)`.
- `_get_or_init_pending_closings_tracking_start` (`app/routes/cash_closing.py`): el aviso de "cierre pendiente" (y el ancla de "Última sincronización" en Cuentas) nunca empieza antes de la apertura de la tienda. Carreño no tiene fecha de apertura y sigue igual.
- La copia de facturas de Primavera sigue empezando el 1-ene (esos días están vacíos y no molestan); no se tocó para no cambiar el congelado de la copia.
- Render: el usuario puso `ALEGRA_USER_PRIMAVERA` / `ALEGRA_PASS_PRIMAVERA` (cuenta "Nous Primavera", verificada por API el 2026-10-28). Sin cambio de código.
- En Alegra de Primavera (por API, no es código): creados BERMUDA 105900 (tallas 28-38, `1051421059028`…`38`), MEDIAS 20000 (`104820000`) y MEDIAS 8900 (`10488900`) con el mismo esquema de los demás (atributo de variante "NOMBRE PRECIO" con los códigos de barras, categoría BERMUDA/MEDIAS, sin impuesto). Alegra deja el costo en 0 mientras no haya unidades; el ajuste de entrada fija el costo.
- Test: `test_cierres_pendientes_no_cuentan_antes_de_la_apertura_de_la_tienda` en `tests/test_multi_store.py`. Suite completa 299/299 (con el parche de WMI; repetir en el PC personal).

## [2026-10-15] - Lo que llegó en el mes (datáfono y Addi), Addi según su reporte y Bold como datáfono

Pedido del usuario: separar la tarjeta ADDI + DATÁFONO de Resumen en dos casillas (Datáfono y Addi) con lo que llegó y lo que falta por llegar de cada una, y ventana con los pagos que entraron.

- `month_sheet.arrived(store, start, cutoff)` (nuevo) y `arrived` en `GET /api/month-sheet`: lo que llegó en el mes por día de llegada y medio, neto, con una fila por día de venta. Se calcula desde las ventas con la misma regla de `card_arrivals`, así que cubre todo el mes aunque "plata real del banco" se active a mitad de mes. Comparte la agrupación con `transit` (`_by_arrival`).
- Addi: se revisaron los 90 Reportes de pagos de Addi (ago-2025 a oct-2026, carpeta `pagos addi` del usuario, fuera de los repos): 89 siguen la regla (30 días, siguiente día hábil, 7,735 %). Addi no paga festivos (12-ene y 20-jul -> martes), así que se quitó la excepción del 12-oct del 2026-10-07: Addi corrió ese pago (venta 11-sep, $236.844) al 15-oct. `ADDI_PAYMENT_OVERRIDES` en `payment_facts.py` guarda los pagos que Addi corrió (manda el reporte de Addi, no Alegra).
- Bold (pedido del usuario): igual que el datáfono, siguiente día hábil y −3,8 % (`FEES`, `TRANSIT_MEDIOS`, `DATAFONO_MEDIOS`); entra en tránsito, en las llegadas y en la comisión del mes. Antes entraba el mismo día y completo. Al 15-oct no hay ninguna venta por Bold (Alegra no tiene cuenta Bold).
- Tests: `test_llego_en_el_mes_por_dia_de_llegada`, fechas nuevas del reporte de Addi y Bold en `tests/test_month_sheet.py`; `test_bold_llega_como_el_datafono` en `tests/test_card_arrivals.py`. Suite completa 298/298 (con el parche de WMI; repetir en el PC personal).

## [2026-10-14] - ADDI + DATÁFONO = plata real del banco

Pedido del usuario: que el saldo de la tarjeta sea lo que hay en el banco y que lo que Addi o el datáfono todavía deben vaya aparte, para no tomarlo como disponible para recompras.

- `app/services/card_arrivals.py` (nuevo): activación por tienda (`card_arrivals_since` en app_settings). Desde el día siguiente cada venta de datáfono/Addi (y Bold, el mismo día) entra sola el día que llega, neta de comisión (`payment_facts.arrival_date`/`net_amount`), como movimiento `card_arrival` (un movimiento por día de llegada y medio, `reference_id=card-arrival-<medio>-<día>`). Se recalculan los últimos 40 días cada vez (sin duplicar; si una corrección cambia una venta, se corrige solo).
- Se acredita al consultar `GET /api/accounts` y `GET /api/month-sheet`, y después de cargar los recibos de Alegra (`run_payments_sync`, también en el cron).
- `POST /api/accounts/card-arrivals/start` `{real_balance}` (admin, una vez por tienda, 409 si ya está): ajuste para dejar la cuenta igual al banco y la comisión del mes en curso pasa a `sin_mover` antes de calcularlo.
- `_claim_and_credit_closing`: con el modo activo, el cierre ya no suma `addi_datafono` (los excedentes del datáfono siguen entrando).
- Comisiones (`POST /api/month-sheet/commissions`): desde el mes de activación quedan como gasto informativo (`account_mode='sin_mover'`).
- Cuentas → Mes: columna nueva `llegadas` en el estado por cuenta (`STATEMENT_COLUMNS`, fecha = día de llegada), `card_arrivals_since` en la hoja y en `/api/accounts`; la fila ADDI + DATÁFONO trae `in_transit_net_apart` y `estimated_available = final`.
- Tests: `tests/test_card_arrivals.py` (10).

## [2026-10-14] - Limpieza de archivos que no se usan

- Quitados del repo (siguen en el historial de git): `DESPLIEGUE_PYTHONANYWHERE.md` (el backend está en Render), `docs/archive/` (7 documentos viejos ya reemplazados) y `scripts/cargar_gastos_recompras_oct_2026.py` (carga única del 9-oct ya hecha; correrla otra vez duplicaría los gastos).
- Sin cambios de código. `Dockerfile` y `runtime.txt` se dejan hasta confirmar cómo arma Render el servicio.

## [2026-10-09] - Categorías detalladas en Gastos y notas en Cuentas

- Pedido del usuario: personalizar las categorías de Gastos con su lista (cuota banco, sueldos empleadas 1 y 2, internet, YouTube, Alegra, luz, arriendo, cuota de manejo, sueldo Jhonatan por recompras, incentivos 1 y 2, ganancias de Jhonatan/Cristian/José, préstamo empleada, préstamo a otra tienda, flete, aseo, moto carro, inversión, gasto operativo y "Otra" con texto).
- `Expense.subcategory` + `Expense.category_detail` y `FixedExpense.subcategory` (migración segura en `_migrate_employee_tables`; los gastos fijos de la plantilla toman la suya por nombre). `EXPENSE_SUBCATEGORIES` (`app/models/expense.py`) dice en qué grupo de `OUT_CATEGORIES` cae cada una: la categoría (grupo) **sale de la subcategoría**, así la ganancia, Mes, Año, Empleadas y préstamos entre tiendas siguen igual. Moto carro (aeropuerto → local) suma como flete. "otra" exige `category_detail`. Sin subcategoría todo funciona como antes (gastos viejos, 4x1000 de comisiones de Mes); las entradas no la guardan.
- Los incentivos pagados quedan con `incentivo_1` / `incentivo_2` según la meta (`app/routes/finance.py`).
- Cuentas → Resumen: `Account.note` (nota libre por tarjeta, `PATCH /api/accounts/<id>/note`) y tarjeta NOTAS IMPORTANTES por tienda (`GET|PUT /api/accounts/important-notes`, `app_settings` `accounts_important_notes` con `store_setting_key`). Solo admin; no tocan saldos.
- Tests: 8 nuevos en `tests/test_expenses.py` + subcategoría del incentivo en `tests/test_finance.py`. 71/71 en expenses, finance, monthly_summary, month_sheet y multi_store (con el parche de WMI; repetir en el PC personal).

## [2026-10-08] - Nuevo orden de las cuentas

- Pedido del usuario: EFECTIVO, QR BANCOLOMBIA, ADDI + DATÁFONO, NEQUI, DAVIPLATA, SisteCrédito, BBVA, AHORRO (Jhonatan, que no es cuenta, lo pone el frontend después de NEQUI). `DEFAULT_ACCOUNTS` con el orden nuevo y `apply_account_order()` reordena una sola vez las cuentas existentes de las dos tiendas al arrancar (bandera `accounts_order_2026_10_08_applied` en `app_settings`; solo toca `sort_order`). Aplica también al orden de Cuentas → Mes. Test en `tests/test_multi_store.py`.

## [2026-10-08] (continuación 3) - Recordatorios del administrador

- Pedido del usuario: que la plataforma le avise con una ventana qué hacer, cuándo y dónde. `app/services/reminders.py` + `app/routes/reminders.py` (`GET /api/reminders`, `POST /api/reminders/<key>/snooze|done`; solo admin, por tienda; estado en `app_settings` `reminders_state`). Se calculan solos:
  - `freeze-AAAA`: del 1-dic al 30-jun, hasta que la copia quede congelada hasta el 31-dic (docs/PLAN_BLINDAJE_COPIA.md).
  - `month-close-AAAA-MM`: días 1 a 10, si el mes anterior no está cerrado en Cuentas → Mes (desde oct-2026; se quita solo al cerrarlo).
  - `backup-AAAA-MM`: días 1 a 10 desde nov-2026, bajar el respaldo de facturas en Excel ("Ya lo descargué").
- `tests/test_reminders.py` (4). **279/279**.

## [2026-10-08] (continuación 2) - Blindaje de la copia de facturas (congelar antes de una anulación masiva)

- Pedido del usuario: el próximo año se pueden anular de forma masiva facturas de 2026 (como las POS de 2025). La plataforma debe basarse en lo que ya guardó y solo la anulación masiva debe contar como venta. Plan y detalle: `docs/PLAN_BLINDAJE_COPIA.md`.
- `app/services/facts_freeze.py` + `app/routes/facts_freeze.py` (`/api/facts-freeze/status|review|freeze|backup.xlsx`, solo admin, por tienda): repaso completo, congelar hasta una fecha (palabra `CONGELAR`, solo con la copia completa, solo extender) y respaldo en Excel.
- Con la copia congelada: `sync_day` no recarga días congelados, `pending_days` no los repasa aunque suba `FACT_VERSION`, `sync_payments` no toca sus pagos; `revive_mass_voided` / `live_revive_ids` reviven en las pantallas en vivo las que Alegra trae anuladas y la copia tenía vigentes; `real_sales_total` usa la copia; Clientes nuevos/recurrentes e inactivas toman la parte congelada de la copia. **Sin congelar no cambia nada.**
- Verificado que la carga de las 9 pm sí guarda la copia (paso "Cargar resumen de facturas" del workflow, últimos 3 días + 31 faltantes por noche).
- `tests/test_facts_freeze.py` (7).

## [2026-10-08] (continuación) - Subir el Excel del cierre para llenar el formulario

Fase 2 de `docs/PLAN_EXCEDENTES_Y_CARGA_EXCEL.md`.
- `app/services/closing_excel.py` + `POST /api/cash_closing/parse-excel`: lee el Excel "Formato Cierre Caja" (CIERRE CAJA y CIERRE ALEGRA) buscando las celdas por etiqueta y devuelve conteo, excedentes, gastos y préstamos con nota, transferencias, tarjetas, totales del Excel y avisos (fecha, excedente de transferencias, base). No guarda el archivo ni el cierre.
- Verificado con el Excel real del 7-oct y de punta a punta en local (Cierre Exitoso y sincronización cuadran con el Excel).
- Tests: `tests/test_closing_excel.py` (5). **268/268**.

## [2026-10-08] - Excedentes del cierre en Cuentas y solo un Cierre exitoso se sincroniza

Fase 1 de `docs/PLAN_EXCEDENTES_Y_CARGA_EXCEL.md` (incluye el análisis del Excel de cierre de las vendedoras).
- `CashClosing`: excedentes por medio (`excedente_efectivo/nequi/daviplata/qr/datafono`), `validation_status` y `validation_message` (migración sin DEFAULT: cierres viejos en NULL). `excedentes()` y `can_sync`.
- `POST /api/sum_payments` guarda excedentes y estado de la validación.
- Sincronización: las ventas (`cash_closing`) y los excedentes (tipo nuevo **`excedente`**) entran como movimientos separados; antes los excedentes de Nequi/Daviplata/QR/datáfono no entraban a ninguna cuenta y el de efectivo quedaba mezclado con las ventas. Solo se sincroniza un **Cierre exitoso** (`success`; NULL = cierre viejo, se permite): los demás quedan pendientes en `blocked` (sync-daily sin fecha → 200, con fecha → 409; `sync-status.blocked`).
- Cuentas → Mes: columna `excedentes` e `ingresos_cierres` (ventas + excedentes). Cuentas → Año: `excedentes` y `ventas_mas_excedentes` (no cambian ventas, ganancias ni 70/30).
- Tests: `tests/test_excedentes_cierre.py` (4); `tests/test_multi_store.py` con Alegra simulado que cuadra. **263/263** (con el parche de WMI; repetir en el PC personal).

## [2026-10-07] (continuación 10) - Addi sí paga el festivo del 12 de octubre

- Verificado en producción contra el Reporte de pagos de Addi: por llegar de Addi $3.013.125 (= suma de los "Pendiente de pago"). Única diferencia: la venta del 11-sep la paga Addi el lunes 12-oct (festivo Día de la Raza) y la plataforma decía 13-oct. `payment_facts._addi_pays_on`: Addi salta fines de semana y festivos (2-nov -> 3-nov sigue igual) salvo ese. Test de llegada con 3 fechas más del reporte.

## [2026-10-07] (continuación 9) - Plata por llegar: una fila por venta

- `month_sheet.transit`: cada grupo (día de llegada + medio) trae `by_sale` = [{date, gross, net}] por día de venta. Addi paga cada venta por separado aunque lleguen el mismo día (ej. 1-oct y 3-oct → 3-nov: $166.077 y $156.943, iguales al "Reporte de pagos" de Addi del usuario). Lo usa la ventana "lo que falta que llegue" de Cuentas → Mes.
- Comparando con ese reporte: la venta "Addi" de $169.800 del 6-oct no está en Addi (fue datáfono crédito, como dice el Excel): se corrige con el lápiz ✎.
- 1 test más en `tests/test_month_sheet.py`.

## [2026-10-07] (continuación 8) - Cuentas → Mes: corregir a mano el medio de pago de un día

- Pedido del usuario: a veces en Alegra queda un medio equivocado (se pasó por datáfono y al final pagó en efectivo). Modelo `SaleMethodCorrection` + `POST/DELETE /api/month-sheet/corrections`; `month_sheet.sale_entries` suma los recibos de Alegra y las correcciones para la tabla diaria, totales, comisiones, plata por llegar y Cuentas → Año. No toca Alegra; sobrevive a las recargas de pagos; bloqueada con el mes cerrado. Detalle en `docs/PLAN_CUENTAS_DIARIAS.md` (Fase 2).
- Verificado con Alegra (conector): el 6-oct la factura KPC4588 ($169.800) está en la cuenta ADDI con método tarjeta de crédito; el Excel la tiene en Crédito. Es el caso que esto resuelve.
- 2 tests en `tests/test_month_sheet.py`. **258/258**.

## [2026-10-07] (continuación 7) - Analytics Avanzado y Análisis de Productos: correcciones

Revisión pedida por el usuario (secciones poco usadas). Cambian números de 2026, con su aprobación:
- **Análisis de Productos** (`product_analytics.py`): "Total productos vendidos" y el **% de participación** (top, unificados, categorías) ya no cuentan la BOLSA PAPEL (casi una por factura: todos los % salían más bajos). Los ingresos sí siguen incluyendo todo lo facturado. La bolsa ya no aparece en la categoría OTROS.
- **Analytics → Vendedoras** (`sales_analytics.py`): "clientes únicos" y "% recurrentes" sin Consumidor final (antes contaba como una sola clienta que volvía siempre e inflaba la recurrencia). Recurrencia = facturas con cliente identificado de clientas que repitieron.
- **Analytics → Productos que se compran juntos**: se agrupa por prenda sin talla/código (`ProductAnalytics.normalize_product_name`), una vez por factura, y la confianza es "de las facturas con A, cuántas tienen B" (antes dividía por unidades).
- Unidades de horas pico, tendencias, vendedoras y clientes sin bolsa ni tarjetas de regalo (`garment_units`, mismo criterio que Prendas).
- Tests: `tests/test_analytics_bolsa_y_recurrencia.py` (4). **256/256**.

## [2026-10-07] (continuación 6) - Reconstrucción 2025: el resto de Estadísticas usa la venta real

- Pedido del usuario: que Clientes, Prendas, Día y hora, Comparativo de tiendas, Totales/Documentos de Venta, Analytics Avanzado y Análisis de Productos cuenten en 2025 las POS de la anulación masiva, **sin tocar 2026**.
- `app/services/history_2025.py`: `mass_ids_for_range`, `sale_condition`, `mass_voided_item_rows`, `mass_voided_client_rows`, `merge_client_rows`, `revive_mass_voided` / `revive_with_ids` / `revive_for_current_store`. Aplicado en `customer_insights`, `sales_patterns`, `garment_insights`, `seller_goals._month_sales`, `routes/stores.py`, `routes/direct_api.py` (documentos), `routes/cash_closing.py` (`/monthly_sales`), `routes/analytics.py` y `routes/products.py`. Detalle en `docs/PLAN_RECONSTRUCCION_2025.md` (R4).
- 3 tests más en `tests/test_history_2025.py`. **252/252**.

## [2026-10-07] (continuación 5) - Incentivos por empleada

- Pedido del usuario: Mónica y Rita tienen incentivos distintos ($250.000 y $150.000). `IncentiveRule.employee_name` (opcional; migración `add_column_if_missing`): al pagar un incentivo de categoría sueldo con empleada, el gasto lleva la empleada y se crea el pago en Empleadas → Pagos como **comisión** (`_sync_employee_links(..., payment_type='comision')`; los sueldos siguen como quincena).
- 1 test más en `tests/test_finance.py`. **249/249**.

## [2026-10-07] (continuación 4) - Reconstrucción 2025: el Dashboard compara con la venta real

- Visto en producción tras el ajuste: la parte de arriba del Cierre de Caja (venta del mismo día y del mes del año anterior, "Meta diaria/mensual +25 %") compara contra lo que Alegra muestra hoy de 2025 (ej. 7-oct-2025 = $99.900, ↑469 %), sin las POS de la anulación masiva. Esos números salen de `GET /api/sales/quick-summary` (hook `useSalesComparison` y Totales de Ventas), que no estaba conectado a la reconstrucción.
- `get_quick_sales_summary`: si el rango es de 2025 y está en la copia, `total_sales` = `real_sales_total` (si falla, queda lo de Alegra).
- Verificado con el conector: el ajuste sí quedó en Alegra (jean 99900 / 10519990032: 72 → 0; body U 49900: 120 → 18).
- 1 test más en `tests/test_history_2025.py`.

## [2026-10-07] (continuación 3) - Cuentas diarias, Fase 4: metas configurables, incentivos, regla 70/30 y gastos en el comparativo

- Configuración financiera por tienda (`app/services/finance_settings.py`, `GET|PUT /api/finance-settings`): % de crecimiento de la meta de la tienda (por defecto 15; el Excel usaba 25), extra de la META 2 ($300.000), % de resurtido (70) y margen (35). Metas por vendedora usa el % de la tienda.
- Incentivos por meta (`IncentiveRule`, `app/routes/finance.py`): reglas por tienda (META 1 / META 2), plantilla del Excel (Incentivo 1 $300.000, Incentivo 2 $150.000) y `POST /api/incentives/pay`, que verifica la meta del mes y registra el pago como gasto (una vez por regla y mes).
- Cuentas → Año: regla 70/30 por mes (resurtido esperado vs. recomprado, utilidad esperada vs. ganancia real, resurtido en ropa a precio de venta).
- Comparativo de tiendas: `expenses_operating` y `expenses_other`.
- `tests/test_finance.py` (nuevo, 6). **247/247**.

## [2026-10-07] (continuación 2) - Reconstrucción 2025: las POS re-facturadas cuentan como venta

- Revisión con la carga real de 2025: octubre-2025 antes de la anulación = $47.838.020 = vigentes ($7.788.300) + anulación masiva ($39.906.620) + las 2 "anulaciones reales" ($143.100). La regla "otra factura igual ≤ 60 min = anulación real" daba falsos positivos (dos clientas comprando lo mismo).
- `classify`: esas facturas ahora son 'masiva' (cuentan como venta) con `possible_real` y se listan en `summary.review` para que el usuario marque solo las que sí se anularon. Anulación real = electrónica anulada o marcada a mano. Tests actualizados (241/241).

## [2026-10-07] (continuación) - Reconstrucción 2025, R3: crear el ajuste de inventario en Alegra

- `POST /api/history-2025/inventory-adjustment` + `AlegraClient.create_inventory_adjustment` (formato verificado en developer.alegra.com y contra el ajuste real n.º 1712). Ajuste de SALIDA en la bodega Principal por partes de 200 prendas, con confirmación escrita (`AJUSTAR`), aprobación del contador marcada, 2025 completo y unidades iguales a las revisadas. Plan guardado en `app_settings` antes de enviar; reintento sin duplicar; una sola vez por tienda. `/status` trae el estado del ajuste.
- 3 tests más en `tests/test_history_2025.py`. **241/241**.

## [2026-10-07] - Reconstrucción de 2025 tras la anulación masiva de facturas POS (R1, R2, R4)

Por impuestos se anularon de forma masiva (oct-2026) las 3.525 facturas POS de 2025 (de 5.664; las vigentes son todas electrónicas). Fueron ventas reales: la venta de 2025 en Alegra quedó baja y sus prendas volvieron al inventario. Plan y verificación: `docs/PLAN_RECONSTRUCCION_2025.md`.
- Copia de facturas: `is_electronic`, `total_paid`, `issued_at` en `invoice_facts` (migración sin DEFAULT); prendas de las anuladas en `invoice_void_items` (la tabla de prendas vendidas no cambia); marca manual en `void_overrides`.
- `app/services/history_2025.py` + `app/routes/history_2025.py`: carga de 2025 por tandas, clasificación anulación masiva vs. real (electrónica anulada o POS re-facturada con las mismas prendas y total en ≤ 60 min = real), venta real de 2025, informe de inventario (existencia antes = hoy − devueltas) y Excel. No escribe en Alegra.
- Metas (total del mes del año anterior) y la comparación con el año anterior del cierre de caja usan la venta real de 2025 cuando el periodo está cargado.
- `tests/test_history_2025.py` (nuevo, 6); `test_invoice_facts.py` actualizado con los campos nuevos. **238/238**.

## [2026-10-06] (continuación 3) - Cuentas diarias, Fase 3: resumen mensual y anual

- `GET /api/monthly-summary?year`: por mes ventas (copia de facturas), recompras, gastos operativos (por mes al que corresponden, con 4x1000 de gastos y recompras), ganancia bruta/neta/real y %, inventario al cierre del mes y su variación, ganancia real + inventario, inversiones, retiros, préstamos, fletes y saldo de Jhonatan; ventas por medio del año. Desde sep-2026 (los meses anteriores se ven para comparar con el Excel, sin sumar).
- Valores escritos a mano por mes y dato (`MonthlySummaryOverride`, `PUT /api/monthly-summary/override`), mandan sobre el calculado.
- Inventario al cierre de cada mes desde `/reports/inventory-value-totals` (`InventorySnapshot`, `POST /api/monthly-summary/inventory`); el cron lo actualiza cada noche dentro de `invoice-facts/sync`.
- Bold → cuenta ADDI + DATÁFONO. Los recibos de pago se cargan desde el 1-sep-2026.
- Guía y plan actualizados (valores de septiembre del Excel ya clasificados). `tests/test_monthly_summary.py` (nuevo, 5). **232/232**.

## [2026-10-06] (continuación 2) - Cuentas diarias, Fase 2: hoja del mes

- **Ventas por medio desde los recibos de pago de Alegra** (`/payments`: `paymentMethod` + `bankAccount`): los 10 medios del Excel (efectivo, QR, ahorro/débito, crédito, Nequi, Addi, BBVA, Daviplata, SisteCrédito, Bold), por fecha de la factura. Modelo `PaymentFact`; `app/services/payment_facts.py` (clasificación, festivos de Colombia, llegada y neto del datáfono −3,8 % D+1 hábil y Addi −7,735 % a 30 días); `AlegraClient.get_payments_page`. Se cargan con el cron de las 9 pm (dentro de `invoice-facts/sync`, sin tocar el workflow) y con `POST /api/month-sheet/sync-payments`.
- **Hoja del mes** (`app/services/month_sheet.py`, `app/routes/month_sheet.py`): ventas diarias con calificación (mala/bajita/buena/alta, umbrales del Excel), estado por cuenta (saldo inicial + ventas − recompras − gastos + entradas ± ajustes/transferencias = final, día por día, con la fecha de negocio de cada movimiento), plata por llegar, comisiones del mes (botón que las registra como un gasto financiero, una vez por mes), saldo real por cuenta (`AccountReconciliation`) y cerrar/reabrir el mes (`MonthClose`, foto JSON; avisa si algo cambió después).
- Verificado: el 5-oct-2026 con recibos de formato real cuadra al peso con el Excel; las fechas de pago de Addi coinciden con el reporte de Addi.
- Guía para el usuario: `docs/GUIA_CUENTAS_DIARIAS.md`. Plan actualizado.
- `tests/test_month_sheet.py` (nuevo, 12). **227/227**.

## [2026-10-06] (continuación) - Cuentas diarias, Fase 1: Gastos (reemplazo del Excel)

Inicio del plan `docs/PLAN_CUENTAS_DIARIAS.md` (análisis completo del Excel KOAJ_CARRENO2026.xlsx, cómo opera la tienda, criterio contable y las 4 fases). Arranca el 1-oct-2026.
- **Modelos** (`app/models/expense.py`): `Expense` (`expenses`, por tienda): fecha de pago, `period` (mes al que corresponde, para la ganancia), concepto, categoría, `direction` out/in, monto por medio (efectivo, datáfono = cuenta ADDI + DATÁFONO, QR, Daviplata, Nequi, BBVA, Ahorro), 4x1000 automático sobre lo que no es efectivo (`apply_fee`, `fee_override`), `account_mode` (`cuentas` / `caja` / `sin_mover`), otra tienda, empleada y enlaces a Empleadas, gasto fijo. `FixedExpense` (`fixed_expenses`): nombre, valor de referencia, día de pago, categoría, medio por defecto, activo.
- **Rutas** (`app/routes/expenses.py`, solo admin): CRUD de gastos (mueve Resumen con movimientos `expense` / `expense_in`, revierte al editar/borrar, bloqueando cuentas como las recompras); gastos fijos con estado del mes (pagado / pendiente / vencido) y plantilla del Excel (14); préstamos entre tiendas (`/api/expenses/inter-store`: lo prestado y lo que se debe).
- **`caja`**: lo que salió de la caja del día ya no está en EFECTIVO (el cierre abona `efectivo_para_consignar_final`, después de gastos y préstamos), así que no se vuelve a descontar.
- **Empleadas**: préstamo a empleada → `EmployeeLoan`; devolución con empleada → `EmployeeLoan` negativo (abono); sueldo con empleada → `EmployeePayment`.
- `app/models/account.py`: tipos de movimiento `expense` y `expense_in`. `app/__init__.py`: modelo y blueprint registrados (tablas nuevas con `db.create_all()`, sin migración).
- `tests/test_expenses.py` (nuevo, 13 tests). **215/215**.

## [2026-10-06] - Cuentas Recompras: el balance de Jhonatan se arrastra de un mes al siguiente

El balance disponible solo miraba el mes abierto: lo que le sobró a Jhonatan en septiembre no aparecía en octubre (había que escribirlo a mano en "Sobrante mes anterior" cada mes).
- `app/routes/repurchase.py`: nueva constante `CARRYOVER_START = 2026-09-01` y `_carryover_before(month_start)` = (enviado + sobrante manual) − compras acumulado desde `CARRYOVER_START` hasta el día antes del mes, por tienda. Puede ser negativo.
- `GET /api/repurchase?year&month` devuelve además `saldo_mes_anterior`, `carryover_active` (False para sep-2026 y anteriores: ahí no hay arrastre) y `carryover_start`. `totals` no cambia.
- El campo manual `sobrante_mes_anterior` se conserva y suma aparte (ajustes puntuales); también entra en el arrastre del mes siguiente.
- No toca cuentas de Resumen ni comisión. El comparativo de tiendas (`operations`) sigue mostrando los movimientos del periodo, sin arrastre.
- `tests/test_repurchase_carryover.py` (nuevo, 4 tests): septiembre sin arrastre, octubre con el sobrante de septiembre, encadenado de meses + manual, saldo negativo, por tienda. Con `test_multi_store.py`: 27/27.

## [2026-10-03] (continuación) - Revisión en producción de la Fase D

Revisado con capturas del usuario (Carreño, 3-oct 10:00): **Totales de Ventas sep = $42.239.140 (30 días) y 1-31 ago = $51.909.564 (31 días): cuadran con Alegra** (verificación pendiente desde la Fase A cerrada). Llegadas: 131 compras cargadas desde /api/v1/bills, 18 llegadas en 90 días, 59,5 % vendido. Metas: octubre 2025 $47.838.020 → meta $55.014.000; Mónica + Rita + $324.900 sin vendedora (factura 8501) = vendido $8.090.175.
- `coverage_status.hours` trae `next_missing_day` (para el panel "Horas guardadas" del frontend).
- Metas: una vendedora **activa en Alegra sin ventas** en los 3 meses anteriores ni en el mes, y sin meta ajustada, ya no sale (Astrid salía con "Meta sin definir" y $0). Aparece en cuanto venda o el admin le ponga meta. +1 test. **198/198**.

## [2026-10-03] (continuación) - Estadísticas, Fase D4: alertas diarias en la plataforma

Decisión del usuario: dentro de la plataforma (Dashboard, admin).
- `DailyAlert` (`daily_alerts`, por tienda): una fila por (día, tipo); recalcular actualiza y **respeta las descartadas**; si la condición desaparece, se borra.
- `app/services/daily_alerts.py`: **día flojo** (< 60 % del promedio del mismo día de la semana en las 8 semanas anteriores, mínimo 4 días con venta), **más vendidos agotados** (de las 30 prendas más vendidas en 30 días, las que tienen 0 en Alegra; marca las nuevas), **meta atrasada** (más de 10 puntos por debajo del ritmo, Fase D3) y **descuentos altos** (informativa, desde 40 %: en la tienda hay descuentos del 50 % a clientas, ej. KPC4396). Cada tipo aparte: si uno falla, los demás se guardan.
- `POST /api/analytics/alerts/generate` (admin o X-Sync-Token; día por defecto: hoy desde las 8 pm de Colombia, si no ayer — la última venta suele ser ~7:40 pm), `GET /api/analytics/alerts` (sin descartar, 7 días), `POST /api/analytics/alerts/<id>/dismiss`.
- Cron de las 9 pm: paso nuevo "Calcular alertas del día" después de cargar las facturas (`continue-on-error`).
- `tests/test_estadisticas_fase_d4.py` (+7). **197/197** (parche WMI).
- Revisión visual local (backend con Alegra simulado + Chromium, escritorio y celular) de Llegadas, Día y hora, Metas y alertas del Dashboard: sin errores de consola propios ni scroll horizontal (tras el ajuste de las tarjetas en el frontend).

## [2026-10-03] (continuación) - Estadísticas, Fase D3: metas por vendedora

Decisión del usuario: reparto automático con +15 % que el admin puede ajustar.
- `app/services/seller_goals.py`: meta de la tienda = **mismo mes completo del año anterior × 1,15** (`get_all_sales_totals_by_day`); se reparte entre las vendedoras **activas** según su venta de los **3 meses completos anteriores** (sales-by-seller; sin historia = partes iguales; redondeado a miles). Meta mostrada de la tienda = suma de las de las vendedoras. Caché de 12 h para meses cerrados.
- Nuevo `SellerGoal` (`seller_goals`, por tienda): solo los montos **ajustados** por el admin (borrar = volver a la automática).
- Avance: facturas guardadas (días cerrados) + hoy en vivo → venta, facturas, ticket, prendas por factura (sin bolsa) y % de la venta con cliente; proyección al cierre al ritmo actual, cuánto necesita por día (hoy cuenta) y si va bien. Si al mes le faltan días en la copia: venta del reporte de Alegra, sin prendas ni % con cliente (`source='report'`).
- `GET /api/analytics/seller-goals?month=YYYY-MM` (2026-01 hasta el mes siguiente) y `PUT` {month, seller_id, seller_name, amount|null}; solo admin.
- `tests/test_estadisticas_fase_d3.py` (+8).
- Nota: la meta del cierre de caja (año anterior hasta el mismo día + 25 %) no se tocó; son metas distintas.

## [2026-10-03] (continuación) - Estadísticas, Fase D2: ventas por día de la semana y hora

- `invoice_facts.hour` (SMALLINT): hora de cada factura leída de `datetime` de Alegra (`invoice_hour`). `invoice_sync_days.fact_version` (INTEGER) + `FACT_VERSION = 2`: los días cargados antes (NULL) se **vuelven a cargar en las tandas** (`outdated_days` entra en `pending_days`, del más reciente al más antiguo), igual que pasó con las prendas. Clientes y Prendas no se afectan (`missing_days` / `missing_item_days` no cambian). `coverage_status` trae `hours`. Migración en `app/__init__.py` (sin DEFAULT).
- `GET /api/analytics/sales-patterns` (admin; `start_date`, `end_date`, `seller_id` opcional; 90 días por defecto): venta y facturas **promedio por día** de cada día de la semana (venta ÷ cuántos de ese día hubo), parte de la venta por hora y mapa de calor día × hora. Solo días cerrados (hoy en vivo solo si el periodo es únicamente hoy, mismo criterio que la rotación). Los días sin hora todavía no se cuentan (`coverage`).
- `tests/test_estadisticas_fase_d2.py` (+6); `test_invoice_facts` ajustado al campo nuevo. **182/182**.
- Ojo producción: tras el deploy, las noches siguientes recargan ~276 días (31 por noche) o con los botones de "Prendas guardadas"; mientras tanto Día y hora muestra solo los días listos.

## [2026-10-03] (continuación) - Estadísticas, Fase D1: llegadas de mercancía

Decisiones del usuario (ver `docs/PLAN_ESTADISTICAS.md`, Fase D): D1 llegadas, D2 día/hora, D3 metas por vendedora (reparto con +15 % ajustable), D4 alertas en la plataforma; cuentas por pagar fuera (no son deuda real).
- Nuevo `PurchaseItemFact` (`purchase_item_facts`, por tienda): prendas de cada compra de mercancía de Alegra (`/bills` → `purchases.items`) desde el 1-ene-2026. Anuladas y borradores no cuentan. Cada carga **reemplaza todas** las compras del periodo (son ~140) en una transacción; si Alegra falla no se borra nada.
- `AlegraDirectClient.get_bills_since`: pide /bills de la más nueva a la más vieja y para al pasar la fecha; si Alegra no respetara el orden, recorre todas las páginas (nunca corta antes).
- La carga va dentro de `POST /api/analytics/invoice-facts/sync` (cron de las 9 pm y botones): responde `purchases`; si las compras fallan, la carga de facturas sigue saliendo bien. Botón aparte: `POST /api/analytics/arrivals/sync` (admin).
- `GET /api/analytics/arrivals` (admin, por defecto últimos 90 días): cada llegada (misma fecha + proveedor) con prendas, vendidas desde ese día (prendas guardadas, días cerrados) y % vendido, por prenda y talla; "llegó y no se mueve" (30 días o más sin ninguna venta). Las ventas de una referencia se asignan a la llegada más antigua (aproximado: no se sabe el stock previo). Sin bolsa ni tarjetas de regalo.
- Ojo: la compra está registrada al **precio de venta**, no al costo (por eso los costos de Alegra no sirven para margen).
- `tests/test_estadisticas_fase_d1.py` (+9).
- **Verificar en producción**: que /api/v1/bills con las credenciales de la tienda responda (no probado; el conector usa otra ruta) y que la primera carga traiga ~140 compras de 2026.

## [2026-10-03] - Revisión de Estadísticas: totales rápidos y facturas repetidas

Revisión completa del módulo Estadísticas pedida por el usuario (lectura de código + conector de Alegra, solo lectura). Dos errores de robustez corregidos:
- **Totales rápidos** (`/api/sales/quick-summary`: Totales de Ventas y comparativo del Dashboard) pedían a `/invoices/sales-totals` una sola página con `limit=100`: un rango de más de 100 días (o de 31 si /api/v1 corta en 30, aún sin verificar) salía **incompleto sin aviso**. Nuevo `AlegraDirectClient.get_all_sales_totals_by_day`: pagina hasta tener todos los días del rango, cuenta cada fecha una vez y no se queda en ciclo si Alegra ignora `start`.
- **Facturas de un día** (`AlegraClient.get_invoices_by_date`, usado por el cierre de caja, Prendas, Clientes y la copia de facturas): con más de 30 facturas, si entraba una venta mientras se paginaba, una factura llegaba dos veces y **se sumaba doble** en el cierre del día. Ahora cada factura cuenta una vez. Además, un día pasado que llega con menos facturas de las que anuncia Alegra (`metadata.total`) **no se guarda en caché** (se vuelve a pedir).
- **Stock por tienda sin esperas**: el candado de la descarga de ítems activos era uno solo para todas las tiendas; ahora es uno por tienda (`_items_lock_for`), así una tienda no espera a que la otra baje su stock.
- **Rotación de Prendas sin hoy**: la venta diaria se calcula solo con días cerrados (hoy va por la mitad y contarlo como día completo la bajaba e inflaba los días de inventario). Si el periodo es solo hoy, se usa hoy. Agotados, curva de tallas y canasta siguen incluyendo hoy.
- Anuladas después de 3 días: el usuario decidió dejarlo así (2 anuladas en 2026).
- `tests/test_estadisticas_revision.py` (+11). **167/167** (con el parche de WMI en el PC de la entidad).
- Propuestas de mejora (sin implementar, esperan decisión del usuario): ver `docs/PLAN_ESTADISTICAS.md`, sección "Revisión 2026-10-03".

## [2026-10-02] (continuación) - Tallas: lectura desde el precio del nombre

Pedido del usuario tras revisar Prendas en producción ("Jean Mujer Bota Campana: SIN TALLA", zapatos con talla S/L/XS). Afecta a todo lo que lee tallas: **Prendas, Análisis de Productos e Inventario** (`SKUParser.extract_size_from_product_name`).
- Nuevo `SKUParser.parse_with_price`: el SKU es `10 + departamento (51-54, no siempre) + código de prenda (0-2 dígitos) + precio/100 + talla`. Como el código de prenda y la talla cambian de largo, se ubica la talla **a partir del precio que trae el nombre** ("JEAN HOMBRE 99900 / 10519990034" → precio 999 → talla 34). Si el precio no aparece, se usa la lectura anterior (`parse_sku`).
- Corrige (ejemplos reales de Alegra): jeans de hombre y de mujer con talla de 1 dígito o sin código de prenda (salían "L"/"XL"), **zapatos** 33-43 (salían S/M/L o sin talla), rangos de niños "24"/"46"/"68"/"810" (salían como talla 24 o 10), medias y gorras ("ÚNICA").
- **Error en `parse_sku`**: buscaba los códigos de talla única 62-65 en TODO el SKU, así que "CAMISETA HOMBRE 62900" o "64900" salían como "ÚNICA". Ahora solo en la posición del código de prenda.
- `tests/test_sku_parser.py` (+33): 18 lecturas que antes eran incorrectas y 13 que ya eran correctas y no cambian (comparación con 51 productos reales: 24 cambian y todas son correcciones). **156/156**.

## [2026-10-02] (continuación) - Prendas: ajustes tras la revisión en producción

Revisado con el usuario en producción (Carreño, 2-oct 17:20): Prendas carga, la primera tanda guardó enero (31 días, 260 facturas) y "Venta en prendas" de hoy cuadra con la venta del día menos las bolsas ($3.900 = 13 × $300).
- **Tarjetas de regalo fuera** de Prendas (`is_excluded`: BOLSA PAPEL, TARJETA REGALO, BONO REGALO). Cada tarjeta es un ítem distinto en Alegra y llenaban "agotados". Análisis de Productos no se tocó.
- **Rotación**: la venta diaria se divide por los días CON prendas guardadas (`coverage.loaded_days`), no por los del rango; con días faltantes inflaba los días de inventario (con 1 de 2 días cargados salía el doble).
- **Carga del más reciente al más antiguo** (`pending_days` en orden descendente; `next_missing_day` de facturas y de prendas = el más reciente que falta): "Este mes" y "Mes anterior" quedan completos primero. La carga de producción ya llevaba enero.
- **Blusas, crop tops, faldas y vestidos** sin "MUJER" en el nombre (el SKU no trae departamento) van a MUJER en la curva de tallas; antes caían en "Otros". "Otros" queda para accesorios y similares.
- Tests ajustados al nuevo orden de carga (usan la fecha de hoy) +3 nuevos. **123/123**.
- Hallazgo (no es de la plataforma): en Alegra hay una **nota crédito #3 del 1-oct por $324.900** ("Anulación por error de configuración de IVA", tipo anulación de factura electrónica) asociada a la factura no electrónica **8501** del 2-oct, pero **sin aplicar** (saldo abierto $324.900, aplicada $0). La 8501 está cobrada y es venta real (cierre de Alegra del 2-oct la incluye: Principal $324.900 + electrónica $2.527.175). Los reportes de Alegra restan esa nota del 1-oct, así que Alegra muestra el 1-oct $324.900 por debajo de las facturas. La plataforma cuenta las facturas y no las notas crédito: no se cambió nada; el usuario debe revisarla con quien lleva la contabilidad.

## [2026-10-02] (continuación) - Estadísticas, Fase C: prendas guardadas y pestaña Prendas (C1-C4)

Decisiones del usuario: C1 a C4 (C5 devoluciones/margen queda para cuando se corrijan los costos en Alegra; 0 notas crédito en 2026), pestaña nueva **Estadísticas → Prendas**, la **BOLSA PAPEL no cuenta** en ningún indicador.

- **C1 – Prendas guardadas** (`InvoiceItemFact`, tabla `invoice_item_facts`, por tienda): una fila por renglón de cada factura NO anulada (vendedora, ítem, nombre, cantidad, precio, % de descuento, total con descuento). Se llenan en `invoice_facts.sync_day` con la **misma descarga** del resumen de facturas (sin consultas extra a Alegra), con el mismo reemplazo completo del día. Talla/departamento/tipo se calculan al leer con `SKUParser`.
  - `invoice_sync_days.items_synced` (columna nueva, migración en `_migrate_employee_tables`, sin DEFAULT): los 274 días ya cargados quedan en NULL = faltan prendas. `missing_days` (dashboard de Clientes) **no cambia**; `missing_item_days` y `pending_days` (unión) deciden qué recargar. `POST /api/analytics/invoice-facts/sync` y el cron de las 9 pm usan `pending_days`: las prendas de 2026 se completan solas en ~9 noches (31 días por noche) o con los botones. `coverage_status` trae `items {loaded_days, missing_days, next_missing_day}`.
- **C2-C4 – `app/services/garment_insights.py`** + `app/routes/garment_insights.py` (solo admin, por tienda, rango máx. 1 año, por defecto el mes en curso; prendas guardadas + las de hoy en vivo):
  - `GET /api/analytics/garments/summary`: prendas vendidas, **prendas por factura**, **precio promedio por prenda** (con descuento), total y por vendedora; tipos de prenda más vendidos; `coverage` (días sin prendas → la página avisa que las cifras se quedan cortas).
  - `GET /api/analytics/garments/stock`: cruza con el stock actual (`get_active_items`, paginado desde la Fase A): **más vendidos agotados** y **por agotarse** (≤ 2 unidades) por referencia (prenda + talla); **curva de tallas** % vendido vs. % en stock por departamento y familia de tallas; **rotación** por tipo de prenda (días de inventario = stock ÷ venta diaria del periodo; lenta > 180, se agota pronto < 15, agotado, sin ventas).
- Tests: `tests/test_estadisticas_fase_c.py` (+9) con facturas reales del 30-sep (bolsas y 45 % de descuento). **120/120**.
- Revisado en el navegador (backend local + Alegra simulado; la migración agregó `items_synced` sobre la base que ya existía).

## [2026-10-02] (continuación) - Estadísticas, Fase B + días faltantes en Productos/Analytics

- **`AlegraClient.get_all_invoices_in_range`** (Análisis de Productos, Analytics, Ventas Mensuales, metas YoY, Comparativo de tiendas) ya no salta días con error en silencio: los guarda en `client.last_failed_days` y, dentro de un request, en `g.alegra_failed_days`. `after_request` los manda en el header **`X-Alegra-Failed-Days`** (fechas separadas por coma, expuesto por CORS) y el frontend muestra un aviso en cualquier pantalla. `get_invoices_by_date` ya reintenta (urllib3) y nunca devuelve medio día, así que el día queda fuera completo.
- **Comparativo de tiendas**: cada tienda trae `sales.failed_days` (corre en hilos, sin request: usa `last_failed_days`).
- El resto de la Fase B (fechas, medios de pago reales, ingresos con descuento, hora en iPhone, paginación de Documentos, no reintentar por $0) es solo frontend: ver su CHANGELOG.
- Tests: `tests/test_estadisticas_fase_b.py` (+5: rango con día fallido, header en Analytics y Productos con CORS, sin header si no hay fallos, comparativo). **111/111**.
- Revisado en el navegador con backend local + Alegra simulado (un día con 503): aviso en Analytics y "Incompleto" en el Comparativo.

## [2026-10-02] (continuación) - Estadísticas, Fase A: errores que cambiaban números

Plan: `docs/PLAN_ESTADISTICAS.md`. Antes de cambiar código se verificó contra Alegra con el conector (solo lectura): factura de `/invoices` trae `seller` como objeto `{id, name, ...}`, anuladas con `status: "void"`, `items[].discount` en **porcentaje** y `items[].total` con el descuento ya aplicado (sin IVA). En 2026 hay solo 2 anuladas (24-feb $379.900 y 19-mar $36.900) y 0 notas crédito; 1.608 productos activos.

- **Inventario (pestañas)**: `AlegraClient.get_active_items()` ahora pagina `/items` (30 por petición, `status=active`) hasta el final; antes devolvía solo 30 de ~1.600. Lista cacheada 5 min por usuario de Alegra (= por tienda) con candado para que las pestañas en paralelo no repitan la descarga; si una página falla lanza excepción (nunca lista a medias) y no se cachea; se detiene si Alegra repite la página (ignora `start`). `InventoryAnalytics` descarta los nombres con asteriscos, igual que el resumen de arriba (value-report), para que cuadren.
- **Resumen de inventario (value-report)**: si una página falla ya no corta en silencio: `metadata.incomplete`, `failed_page`, `error` (y 502 si falla la primera).
- **Facturas por rango** (`AlegraDirectClient.get_all_invoices_for_date_range`, usado por Totales de Ventas y Documentos): cada página se reintenta 3 veces (1 s, 2 s); si un día sigue fallando se deja por fuera **completo** y se informa en `metadata.failed_days` / `metadata.complete` (antes `break` y `success: true` con días faltantes). Protección si Alegra ignora `start`.
- **Anuladas fuera**: `GET /api/direct/sales/documents` quita las anuladas con `filter_voided_invoices` (la misma del Cierre de Caja) y las informa en `voided {count, total, invoices}`. `ProductAnalytics` (todas las rutas de Análisis de Productos) también las quita; `get_summary` trae `facturas_anuladas_excluidas`.
- **Retención (Analytics)**: el orden de umbrales estaba al revés (`>90` antes de `>180`) y "Inactivo" nunca salía; corregido. "Nuevo" pasa a llamarse **"Una compra"**: solo mira el periodo consultado, no sabe si es la primera compra en la tienda (nuevas de verdad: Estadísticas → Clientes).
- **Top clientes (Analytics)**: excluye Consumidor final (id 1 o NIT 222222222222, función `is_consumidor_final`) y lo informa aparte en `consumidor_final {total, invoices}`. `summary.total_revenue` ahora es solo de clientes identificados.
- Tests: `tests/test_estadisticas_fase_a.py` (+15) con las 14 facturas reales del 30-sep-2026 en formato `/api/v1`; cuadran con Alegra (Rita $568.200 / 9, Mónica $323.745 / 5). **106/106**.
- Revisado en el navegador con un Alegra simulado local (backend y Vite locales): Totales (vendedoras por nombre, aviso de día faltante y de anulada), Documentos, Inventario (Alertas ve los 64 productos = resumen), Top Clientes y Retención.
- Pendiente detectado (no tocado): `is_invoice_void` también marca como anulada una factura cuya nota diga "cancela"/"anul"/"void"; `AlegraClient.get_all_invoices_in_range` (Productos, Analytics, Ventas mensuales) también salta días con error en silencio.

## [2026-10-02] (continuación) - Fase 4 cerrada + marca de ex vendedoras

Revisado con el usuario en producción (Carreño, "Este año", 2-oct-2026 15:05):
- Fuente: facturas guardadas + hoy. % con cliente: **Mónica 65,1 %, Rita 46,2 %, Astrid 0 %** (coincide con lo calculado con el conector de Alegra).
- Descuentos $3.212.176 = $3.184.751 guardados + $27.425 de hoy. Por vendedora: Mónica $2.082.230 + Rita $1.020.046; la diferencia ($109.900) es exactamente la factura 8423 (2-ene) sin vendedora.
- Equipo por cédula: aparecieron 2 ex vendedoras (Neiby Femayor 12,7 %, Cristhian Muñoz 20 % — esta última facturada a un cliente "Koaj" con su cédula). Mónica 14,4 %, Rita 18,9 %. Total equipo $458.875.
- Descuentos altos a clientes visibles en "Facturas con descuento" (41,4 % y 50 %): para revisar si fueron autorizados.

Ajuste: `employee` (en rankings, equipo, inactivas y facturas con descuento) trae `active` (False si la vendedora está inactiva en Alegra); nueva función `employee_info`. +1 test (**93/93**, con el parche WMI local).

## [2026-10-02] (continuación) - Fase 4.3: el dashboard de clientes usa las facturas guardadas

Carga completa de Carreño verificada en producción: 274/274 días (1-ene a 1-oct), 3.093 facturas (2 anuladas), venta $380.986.649 = igual al peso al reporte de Alegra; 99,7 % con vendedora, 100 % con cédula, 107 facturas con descuento ($3.184.751).

- `GET /api/analytics/customers/summary`: si **todos los días cerrados** del periodo están en `invoice_facts`, calcula con ellos (desde la base, sin consultar Alegra) **+ las ventas de hoy en vivo** (`AlegraClient.get_invoices_by_date(hoy)`), sin anuladas. Si falta algún día, usa el reporte agregado como antes. Campo nuevo `data.source`: `'facts'` o `'report'`.
- Con facturas guardadas el resumen trae lo que el reporte no daba:
  - **% de venta con cliente por vendedora** (`sellers[].identified_pct`, `identified_documents_pct`) y **descuentos dados** por cada una (`sellers[].discount`).
  - **Descuento por cliente** (`discount`, `discount_pct`), ranking "Por descuento", total del periodo y del equipo (`discounts_available: true`).
  - **Cédula** de cada cliente; el equipo se reconoce por cédula además de por nombre.
  - Nuevo `data.discount_invoices`: las 50 facturas con más descuento (fecha, número, cliente, vendedora, subtotal, descuento, %, total, si es del equipo).
- Factura sin cliente = Consumidor final. Clientes nuevos/recurrentes e inactivas siguen con el reporte (miran compras de 2025, fuera de la copia).
- `CustomerInsightsService` recibe `invoices_client` (AlegraClient) para las ventas de hoy; nuevas funciones puras `aggregate_facts` y `discount_invoices`.
- Tests: +3 (agrupación, resumen con facturas guardadas + hoy en vivo con % por vendedora/descuentos/cédula/equipo, y respaldo al reporte si falta un día). **92/92** (con el parche WMI local; repetir en el PC personal).

## [2026-10-02] (continuación) - Fase 4.2: corrección tras la prueba en producción

**Prueba controlada (Carreño):** 1-ene = 0 facturas (Año Nuevo, sin ventas). Con la primera tanda: 24 días / 173 facturas; **con vendedora 98,8 %, con cédula 100 %, 10 facturas con descuento por $253.795** (igual al peso al descuento de enero que mostró el conector de Alegra). Confirmado: /api/v1/invoices trae vendedora, cédula y descuento → la fase 4.3 es viable.

**Error visto:** el usuario dio "Cargar siguiente tanda", salió del módulo (la carga siguió en el servidor) y volvió a darle: dos cargas simultáneas procesaron el mismo día (24-ene) y la segunda chocó con la unicidad (tienda, alegra_id) (`psycopg.errors.UniqueViolation`). No se perdió ni duplicó nada (el día fallido se deshizo completo), pero el panel mostró el error técnico de SQL.

**Correcciones:**
- **Una carga a la vez por tienda**: `store_sync_lock` (pg_try_advisory_lock con conexión propia, compartido entre los 2 workers y el cron). Si ya hay una, `POST /sync` responde **409 `sync_in_progress`** con el estado actual, sin tocar nada. En SQLite (tests) no bloquea.
- Errores internos (base de datos, etc.) ya no exponen el detalle técnico: mensaje "No se pudieron guardar las facturas de ese día" (el detalle va al log). Los de Alegra conservan su mensaje (conexión, timeout, credenciales).
- `sync_day` guarda una sola vez una factura que Alegra repita en la misma respuesta.
- Tests: +3 (409 sin tocar nada, factura repetida, mensaje sin detalle técnico). **89/89** (con el parche WMI local; repetir en el PC personal). El candado real se verifica en producción (no hay Postgres local en este PC).

## [2026-10-02] (continuación) - Fase 4.2: carga del resumen de facturas (endpoints + cron)

- **`app/routes/invoice_facts.py`** (tienda activa por `X-Store`):
  - `GET /api/analytics/invoice-facts/status` (admin): días cargados desde el 1-ene-2026 hasta ayer, faltantes, siguiente día, facturas, y **calidad de los datos** (cuántas facturas activas traen vendedora, cédula y descuento; anuladas aparte). Sirve para verificar el formato real de Alegra antes de usar los datos en el dashboard.
  - `POST /api/analytics/invoice-facts/sync` (admin **o** cron con `X-Sync-Token`): `recent_days` (0-7) vuelve a cargar los últimos días hasta hoy; `max_days` (0-31) carga la siguiente tanda de días faltantes, del más antiguo al más nuevo. Se detiene solo a los 150 s (gunicorn corta a 240 s) y devuelve hasta dónde llegó; si Alegra falla, responde 502 con lo cargado intacto. Tienda sin Alegra → 503 `alegra_not_configured`.
- **`.github/workflows/daily-accounts-sync.yml`**: paso nuevo al final, por tienda: `{"recent_days": 3, "max_days": 31}`. Con `if: always()` + `continue-on-error: true`: corre aunque falle Cuentas y, si falla él, NO dispara la alerta de Cuentas (se recupera sola la noche siguiente). Con 31 días por noche, la carga desde enero se completa sola en ~9 noches; desde Clientes se puede adelantar.
- `sync_range` acepta `deadline`; `coverage_status` calcula el estado.
- Tests: +7 (tanda y continuación, cron con token y `X-Store` de otra tienda, permisos, validación, tienda sin Alegra, error de Alegra a mitad, límite de tiempo). **86/86.**
- **Nota de entorno local (no del proyecto):** en esta máquina el servicio WMI de Windows dejó de responder y Python 3.14 (`platform._wmi_query`, llamado por SQLAlchemy y pytest-flask al importarse) se quedaba esperando para siempre: hasta `pytest --version` se colgaba. Las pruebas se corrieron con un parche local que omite WMI (no va al repo). Ver TROUBLESHOOTING.md.

## [2026-10-02] (continuación) - Fase 4.1: resumen de facturas por tienda (sin cambios visibles)

Base para el % con cliente por vendedora, los descuentos y la cédula, que el reporte agregado de /api/v1 no entrega. Decisión del usuario: cargar desde el **1 de enero de 2026**.

- **Tablas nuevas** (`app/models/invoice_fact.py`), por tienda (`store_code`). `db.create_all()` las crea al arrancar; no se toca ninguna tabla existente:
  - `invoice_facts`: una fila por factura: id de Alegra, fecha, número, cliente (id, nombre, cédula), vendedora (id, nombre), subtotal, descuento, total, anulada. Única por (tienda, id de Alegra).
  - `invoice_sync_days`: qué días de cada tienda ya están cargados y cuántas facturas tenían.
- **`app/services/invoice_facts.py`**: `sync_day` reemplaza un día completo (borrar e insertar en una transacción) usando `AlegraClient.get_invoices_by_date`, el mismo método y la misma caché que ya usa el cierre de caja. Las facturas se piden **antes** de tocar la base: si Alegra falla, lo que había queda intacto. `sync_range` carga varios días y se detiene en el primer error (se puede continuar después); `missing_days` dice qué días faltan.
  - Descuento: el de la factura (`discount`); si no viene, se calcula por ítem (% sobre precio × cantidad). Anuladas: `is_invoice_void`.
  - Una factura a la que le cambian la fecha en Alegra se mueve de día, sin duplicarse.
- Aún **no hay endpoint ni carga**: eso es la fase 4.2 (carga inicial en tandas + cron de las 9 pm).
- Tests: +7 en `tests/test_invoice_facts.py` (formato de /api/v1/invoices, recarga, fallo de Alegra, cambio de fecha, tiendas separadas, rango con error y continuación).

## [2026-10-02] Dashboard de clientes: fase 3 cerrada (revisión en producción)

Revisado con el usuario en producción (Carreño, "Este año", 1-ene a 2-oct-2026):
- Venta $380.986.649; 55,3 % con cliente identificado; 3.091 facturas (1.605 con cliente = 51,9 %); 1.109 clientes; compra promedio $190.091. Las cifras cuadran entre sí y con Alegra.
- Ventas por vendedora: Mónica 52,8 %, Rita 45,5 %, Astrid 1,5 % de la venta; $806.700 sin vendedora.
- Equipo (reconocido por nombre): Mónica, Rita y Astrid como clientas, $2.173.465 en total.
- Nuevos 853 ($146,5 M) vs recurrentes 256 ($64,3 M): suman exactamente la venta con cliente. Solo ~1 de cada 4 clientes del año ya había comprado antes.
- Inactivas (90 días): 823 clientas, $135,2 M; fechas de última compra coherentes. Casi la mitad no tiene celular en Alegra; números incompletos (ej. 9 dígitos) salen como "Sin celular" a propósito.
- Primavera: muestra "Alegra rechazó las credenciales de esta tienda" sin romper la página. Significa que en Render YA existen `ALEGRA_USER_PRIMAVERA` / `ALEGRA_PASS_PRIMAVERA` con valores que Alegra no acepta; cuando se cree la cuenta de Primavera basta con poner ahí su correo y token (sin cambiar código).
- Errores encontrados en esta fase y corregidos: montos en $0 (v1 usa `total`) y datos que /api/v1 no entrega (cédula, descuento, filtro por vendedora). Ver entradas anteriores.

Siguiente: fase 4 (detalle de facturas por tienda), ver MEJORAS_PENDIENTES.md del backend.

## [2026-10-02] (continuación) - Clientes: límites reales de /api/v1

Prueba con las credenciales reales (script de solo lectura, ya borrado):
- `/api/v1/reports/sales-by-client` trae **solo** `idLocal`, `name`, `totalDocuments`, `subTotal`, `total`. **No trae cédula ni descuento** (`subTotal` = `total`).
- `sales-by-seller` trae `idLocal`, `name`, `total`, `subTotal`, `totalPayed`, `totalDocuments`.
- **No filtra por vendedora**: `sellerId`, `seller_id`, `idSeller`, `seller`, `sellers`, `id_seller` y `sellerIds` devuelven los 1.110 clientes de toda la tienda.

Cambios:
- Se dejaron de pedir las 3 consultas por vendedora (no servían y alargaban la carga). Las vendedoras salen con `identified_available: false`.
- Nuevo `discounts_available` en el resumen: `false` cuando Alegra no manda el campo de descuento (así el frontend no muestra $0 como si fuera real).
- Las vendedoras-clientas se siguen reconociendo por nombre (Mónica y Rita, verificado en producción); por cédula no se puede porque v1 no la trae.
- Tests ajustados + uno con la respuesta real de v1. **72/72.**
- Propuesta para lo que falta (% por vendedora, descuentos, cédula): `MEJORAS_PENDIENTES.md` → "Dashboard de clientes: detalle de facturas".

## [2026-10-02] Fix: dashboard de clientes mostraba todos los montos en $0

- **Visto en producción** (fase 3): las compras salían bien pero todos los montos en $0, y la página decía "Todavía no hay ventas".
- **Causa:** `/api/v1/reports/sales-by-client` (lo que usa la plataforma, con Basic) trae el monto en `total`; reports-api v2 (la web de Alegra y el conector MCP, con los que se diseñó) lo llama `afterTaxes`. El código solo leía `afterTaxes`. Las pruebas no lo detectaron porque los datos simulados copiaban el formato de v2.
- **Solución:** `customer_insights.py` lee el monto de `afterTaxes` o `total`, el subtotal de `subTotal`/`subtotal` y el descuento de `discount`/`totalDiscount` (también en la validación del filtro por vendedora). Registra una vez en el log los nombres de campo que manda Alegra (`Campos de sales-by-client en Alegra: [...]`) para confirmar el formato.
- Test nuevo con filas en el formato de v1. **71/71.**
- Lección: los datos simulados de los tests deben copiar la respuesta del servidor que usa la plataforma (v1), no la del conector.

## [2026-10-01] (continuación) - Seguridad: credenciales fuera del repositorio

El repo es **público**. Se quitaron todas las credenciales escritas en archivos versionados (a pedido del usuario, sin cambiar las contraseñas):
- `scripts/init_admin.py` y `scripts/init_supabase.py`: ya no traen contraseñas. Se leen de `INIT_ADMIN_PASSWORD` / `INIT_SALES_PASSWORD` o se piden por consola sin mostrarse (mínimo 8 caracteres). Lo demás funciona igual (ojo: `init_supabase.py` sigue reemplazando la contraseña de los usuarios que ya existen).
- `app/routes/auth.py` (ejemplo de Swagger) y `README.md`: ejemplo genérico `usuario@ejemplo.com` / `TuContraseña123*`.
- `docs/archive/FRONTEND_ANALISIS_TALLAS.md` y `FRONTEND_API_DOCUMENTATION_1.md`: credenciales reemplazadas por ejemplos y un token JWT real abreviado.
- Verificado: ninguna contraseña ni token en los archivos de los dos repos (backend y frontend). 70/70 tests; `/apispec.json` carga con el ejemplo nuevo.
- **Limitación:** las contraseñas siguen en el **historial de git** (commits anteriores) de un repo público. Borrarlas de ahí exige reescribir el historial y forzar el push, con riesgo para los despliegues; el usuario decidió no cambiarlas. La única forma de anularlas del todo sería cambiarlas desde Usuarios.
- **Regla:** nunca escribir contraseñas, tokens ni cadenas de conexión en el código ni en la documentación. Usar variables de entorno (ver `.env.example`) o pedirlas por consola.

## [2026-10-01] (continuación) - Fase 2 del dashboard de clientes: revisión y limpieza

**Correcciones encontradas al revisar el código nuevo:**
- Clientas inactivas: si Alegra fallaba al traer el teléfono o la última compra de una clienta (ej. por demasiadas consultas seguidas), quedaba guardada "sin celular" 12 h. Ahora solo se guarda en caché cuando las dos consultas salen bien; si no, se reintenta en la siguiente carga.
- `AlegraDirectClient`: tope de 50 páginas en los reportes y en `get_sellers`, y corte si Alegra repite la misma página. Antes, si Alegra ignorara `start`, el ciclo podía quedar pidiendo páginas sin fin.

**Limpieza de pruebas:**
- `tests/test_analytics_endpoints.py`, `test_endpoints_simple.py` y `test_size_analysis.py` → `scripts/manual/check_*.py`. Eran scripts manuales contra un servidor real, no tests. `test_size_analysis.py` reemplazaba `sys.stdout` al importarse: **era la causa del "I/O operation on closed file"** que rompía la corrida completa de pytest (ver TROUBLESHOOTING.md).
- Se quitaron del código de esos scripts el correo y la contraseña reales que tenían escritos; ahora se piden por variables de entorno o por consola (`scripts/manual/_credentials.py`).
- `pytest -q` (suite completa, sin elegir archivos) vuelve a funcionar: **70/70 pasan** (+2 tests de las correcciones).

**Notas de producción (no cambian código):** el Procfile da 240 s por petición (el frontend espera 120 s). La caché es en memoria **por worker** (hay 2) y se pierde cuando Render reinicia o duerme la instancia: la primera carga después de eso vuelve a consultar Alegra.

## [2026-10-01] (continuación) - Dashboard de clientes con reportes agregados de Alegra

- **Verificado con las credenciales reales**: `/api/v1/reports/sales-by-client`, `sales-by-seller` y `sales-by-item` aceptan Basic (correo:token); `reports-api.alegra.com/api/v2` NO (401). `limit=2000` trae todos los clientes del año en una llamada; Alegra solo ordena bien con `order_field=total`, así que el backend ordena por su cuenta.
- `AlegraDirectClient`: `get_sales_by_client` (filtro opcional por vendedora), `get_sales_by_seller`, `get_sellers`, `get_contact`, `get_last_invoice_date`. Paginación defensiva hasta `metadata.total`; propagan los errores de red.
- Nuevo `app/services/customer_insights.py` + `app/routes/customer_insights.py`:
  - `GET /api/analytics/customers/summary`: % de venta con cliente identificado (total y por vendedora), top clientes por monto/frecuencia/descuento, compras del equipo (marcadas en el ranking y resumidas aparte), clientes nuevos vs recurrentes.
  - `GET /api/analytics/customers/inactive?days=`: clientas que dejaron de venir; las 50 que más compraron traen teléfono, WhatsApp y última compra.
  - Solo admin, por tienda (`X-Store`); caché en memoria con la tienda en la clave. Tienda sin Alegra configurado → 503 `alegra_not_configured` (Primavera hasta que tenga sus credenciales; con cuenta nueva sale vacío, misma lógica).
- No cambia ningún endpoint existente (`/api/analytics/top-customers` y demás siguen igual).
- Docs: sección 8 en `ANALYTICS_API_DOCUMENTATION.md`.
- Tests: +12 en `tests/test_customer_insights.py`. **68/68 pasan** (los mismos 4 archivos de antes + el nuevo; `test_analytics_endpoints.py` y `test_endpoints_simple.py` ya fallaban antes porque esperan un servidor real).

## [2026-10-01] (continuación) - Multi-tienda, Fase 5: comparativo entre tiendas

- `GET /api/stores/comparison?start_date&end_date` (solo admin; por defecto el mes en curso; máx. 92 días; fechas futuras se recortan a hoy). Por cada tienda devuelve:
  - `sales`: total, facturas, ticket promedio, anuladas, medios de pago y serie diaria. Usa **exactamente** el mismo cálculo que Ventas Mensuales: `AlegraClient.get_monthly_sales_summary` se partió en "traer facturas" + `build_sales_summary(facturas, ...)` sin cambiar su respuesta. Las consultas a Alegra de cada tienda corren **en paralelo** (hilos solo con el cliente HTTP, sin base de datos). Si una tienda no tiene Alegra configurado o Alegra falla, esa tienda viene con `available: false` + motivo y el resto sale igual.
  - `operations` (base de datos, no depende de Alegra): cierres registrados vs días del periodo, cierres con diferencia y diferencia acumulada vs Alegra, enviado/comprado en recompras y saldo disponible hoy en cuentas (sin Ahorro, igual que Cuentas → Resumen).
- Tests: +3 (ventas/operación por tienda con Alegra simulado, ambas tiendas configuradas, permisos y validación de rango). **56/56 pasan.**

---

## [2026-10-01] (continuación) - Multi-tienda, Fase 4: cron de las 9pm por tienda

- `.github/workflows/daily-accounts-sync.yml`: matriz `store: [carreno, primavera]` con `fail-fast: false`. Cada tienda corre su propio `POST /api/accounts/sync-daily` con `X-Store`; si una falla, la otra igual se sincroniza y `sync-failure` registra la alerta **solo** en la tienda que falló (clave de `app_settings` por tienda). Para sumar una tienda nueva basta con agregar su código a la matriz.
- Test nuevo que simula el cron (token de sync, sin usuario, con `X-Store`): sincroniza solo la tienda pedida, la alerta de fallo es independiente por tienda y un token inválido sigue dando 401. **53/53 pasan.**
- Pendiente para activar Primavera del todo: `ALEGRA_USER_PRIMAVERA` / `ALEGRA_PASS_PRIMAVERA` en Render (no requiere código).

---

## [2026-10-01] (continuación) - Multi-tienda, Fase 2: usuarios con tienda asignada

- `users.store_code` (nuevo, default `carreno`; la migración multi-tienda lo agrega y deja a todos los usuarios existentes en Carreño).
- Reglas (`app/stores.py: stores_for_user`): el **admin** opera todas las tiendas; cualquier otro rol (`sales`, `partner`) **solo su tienda asignada**.
- La tienda viaja en el JWT (`storeCode`), igual que el rol: un cambio de tienda de un usuario aplica cuando vuelve a iniciar sesión. Tokens anteriores sin `storeCode` = Carreño.
- **Sin header `X-Store`, la tienda activa es la del propio usuario** (antes: siempre Carreño). Así una vendedora de Primavera con un frontend viejo en caché ve Primavera, no un 403.
- `/auth/login` y `/auth/verify` devuelven `store_code` y `stores` (tiendas que puede operar). `/auth/verify` y `/api/stores` no validan `X-Store`, para que un header viejo no cierre la sesión.
- `/api/users` (listar/obtener/crear/editar): campo `store_code` (validado, 400 si no existe; opcional al crear → Carreño). Las respuestas usan `User.to_dict()`.
- Tests: +5 en `tests/test_multi_store.py` (vendedora de Primavera, token viejo, verify con header ajeno, CRUD con tienda, login). **52/52 pasan.** Migración re-probada en Postgres 16 con 2 workers en paralelo.

---

## [2026-10-01] - Multi-tienda, Fase 1: backend listo para KOAJ Primavera

Se abre una segunda tienda, **KOAJ Primavera**, con la misma lógica que Carreño pero con datos **100% independientes** (cierres, cuentas, recompras, empleadas, notas/tareas y ventas/inventario de su propia cuenta de Alegra). Comparten plataforma, usuarios y Códigos KOAJ. Esta fase deja el backend multi-tienda **sin cambiar nada visible**: sin header `X-Store` todo funciona exactamente como Carreño.

### 🏬 `app/stores.py` (nuevo)
- Registro de tiendas (`carreno`, `primavera`), tienda activa por request (header `X-Store`, sin header = `carreno`), credenciales de Alegra por tienda (`ALEGRA_USER_<TIENDA>`/`ALEGRA_PASS_<TIENDA>`; Carreño cae a `ALEGRA_USER`/`ALEGRA_PASS` de siempre), base de caja por tienda (`BASE_OBJETIVO_<TIENDA>`, default 450.000), claves de `app_settings` por tienda y fábricas `get_alegra_client()` / `get_alegra_direct_client()`.
- Permisos (`stores_for_user`): por ahora el admin opera todas las tiendas y el resto solo Carreño. Se valida en `token_required`; una vendedora que pida otra tienda recibe 403, una tienda inexistente 400.

### 🗄️ Modelos
- Nuevo `StoreScopedMixin` (`app/models/store_scoped.py`): columna `store_code` (se llena sola con la tienda del request) + `for_current_store()` / `get_for_current_store_or_404()`. Aplicado a cierres, cuentas, recompras (envíos y compras), las 5 tablas de empleadas y notas/tareas. `account_movements` no la lleva: pertenece a la tienda de su cuenta.
- `cash_closings.closing_date` y `accounts.name`/`payment_key` pasan de únicos globales a **únicos por tienda**.
- La columna nueva se llama `store_code` (no `store`) porque `repurchase_purchases.store` ya existe y es el proveedor donde compró el socio.

### 🔧 Migración (`_migrate_multi_store` en `app/__init__.py`)
- Idempotente, no destructiva, en UNA transacción: agrega `store_code` (todo lo existente queda como `carreno`), quita las unicidades globales por introspección (no asume nombres) y crea los índices únicos por tienda. En SQLite (solo desarrollo local) reconstruye `accounts` porque SQLite no permite `DROP CONSTRAINT`.
- Advisory lock de Postgres para que los 2 workers de gunicorn no la corran a la vez.
- Si falla en producción, **aborta el arranque** (Render sigue sirviendo el deploy anterior) en vez de arrancar con el código esperando una columna que no existe.
- `seed_default_accounts()` siembra las 8 cuentas por defecto en cada tienda (Primavera arranca con todas en $0).

### 🔌 Rutas
- Alegra: `analytics`, `products`, `inventory`, `direct_api` y `cash_closing` ya no crean el cliente una vez al arrancar con credenciales fijas; lo piden por request para la tienda activa. Una tienda sin Alegra configurado responde con un mensaje claro y no afecta a la otra.
- Cuentas: listado, movimientos, ajustes, transferencias, "contempla saldo hasta", sincronización diaria, estado y alerta de fallo del cron, todo por tienda. No se puede tocar una cuenta de otra tienda aunque se conozca su id (404).
- Recompras: los envíos descuentan solo las cuentas de su propia tienda.
- Aviso de cierres pendientes: el ancla de "desde cuándo vigilar" es por tienda.
- `GET /api/stores` (nuevo): tiendas que puede operar el usuario, para el selector del frontend (Fase 3).
- CORS: se permite el header `X-Store`.

### 🐛 Bugs preexistentes corregidos de paso
- **Un día sin facturas en Alegra tumbaba el cierre de caja** (`KeyError 'total_voided_amount_formatted'` en `filter_voided_invoices` con lista vacía). Le habría pasado a Primavera el día de apertura.
- **La caché de facturas guardaba el día en curso** cuando el caller pasaba un `date` en vez de string (analytics/products): la comparación con "hoy" nunca coincidía. Además la llave de caché ahora incluye el usuario de Alegra, así nunca se sirven facturas de una tienda a otra.
- El error de configuración en `/api/sum_payments` mostraba "Error inesperado: " vacío (se usaba `str(e)` en vez de `e.message`).
- `Config.validate()` ahora acepta tanto `ALEGRA_USER` como `ALEGRA_USER_CARRENO` para la tienda por defecto.

### ✅ Verificación
- `tests/test_multi_store.py` (nuevo, 14 tests, SQLite temporal y Alegra simulado): aislamiento de cuentas, movimientos, cierres del mismo día en ambas tiendas, sincronización independiente, recompras, compras del socio, empleadas, notas, permisos (403/400), tienda sin Alegra, base por tienda y caché. Junto con los existentes: **47/47 pasan**.
- Migración probada en **Postgres 16 real** (binarios locales): esquema creado con el código de `main` + datos, luego el código nuevo arrancado como **2 procesos en paralelo** → uno migró, el otro esperó el lock y no hizo nada; saldos e ids intactos. Falla simulada a mitad de la migración → arranque abortado y **rollback total** (ninguna tabla quedó con `store_code`).
- Migración probada también sobre la SQLite local existente (reconstrucción de `accounts` sin pérdida de datos) y re-ejecutada para confirmar idempotencia.

**Deploy:** Manual Deploy en Render. No requiere variables nuevas para que Carreño siga igual. Para activar Primavera: `ALEGRA_USER_PRIMAVERA` y `ALEGRA_PASS_PRIMAVERA` (Fase 4).

---

## [2026-09-14] - Fecha "Contempla saldo hasta" editable en cuentas (ej. ADDI + DATÁFONO)

El usuario explicó que ADDI (pasarela de tarjetas) paga días después de la transacción, así que el saldo mostrado en "ADDI + DATÁFONO (Tarjetas)" (Gestión → Cuentas → Resumen) solo es válido hasta cierta fecha que él conoce manualmente. Pidió poder anotar/editar esa fecha directamente en la tarjeta, para corroborar si ya le tocaba revisar que Addi hubiera consignado.

### 🗄️ `app/models/account.py`
- Nueva columna `Account.contemplated_until` (Date, nullable) — nota manual, sin impacto en `balance` ni en ningún cálculo. Expuesta en `to_dict()` como ISO `'YYYY-MM-DD'` o `null`.

### 🔧 `app/__init__.py`
- Migración segura `add_column_if_missing(conn, 'accounts', 'contemplated_until', 'DATE')` agregada a `_migrate_employee_tables()` (mismo patrón ALTER TABLE usado en migraciones anteriores).

### 🏦 `app/routes/accounts.py`
- Nuevo endpoint `PATCH /api/accounts/<id>/contemplated-until` (admin only). Acepta `{"contemplated_until": "YYYY-MM-DD"}` para fijar la fecha, o cadena vacía/`null` para limpiarla. Devuelve 400 si el formato es inválido y 404 si la cuenta no existe.
- Implementado de forma genérica a nivel de modelo/endpoint (cualquier cuenta podría usarlo); la UI por ahora solo lo expone en la tarjeta de ADDI + DATÁFONO, que es donde se pidió.

### ✅ Verificación
- Prueba funcional aislada con SQLite temporal + `app.test_client()`: login admin, `GET /api/accounts` (estado inicial `null`), `PATCH` fijando una fecha (persiste y no altera `balance`), fecha inválida → 400, cuenta inexistente → 404, `PATCH` con cadena vacía limpia el campo.
- Probado también end-to-end con Playwright contra un backend local (nunca producción): se fijó la fecha en la tarjeta desde la UI real, se confirmó visualmente en captura de pantalla, y se recargó la página confirmando que el valor persiste desde el backend (no es solo estado local del navegador).

**Deploy:** requiere Manual Deploy en Render — es solo una columna nueva (sin DEFAULT, filas existentes quedan en `NULL`) y un endpoint nuevo, sin cambios de comportamiento en lo existente.

---

## [2026-09-10] (continuación) - "Saldo total" ya no mezcla el Ahorro con la plata disponible para recomprar

El usuario notó que, al agregar la cuenta AHORRO (ver entrada anterior, mismo día), el "Saldo total (real)" la sumaba junto con las demás - dando la impresión de que hay más plata disponible para recomprar de la que realmente hay, con el riesgo de terminar gastando sin querer el ahorro.

### 🏦 `app/routes/accounts.py` — `GET /api/accounts`
- Nueva constante `ACCOUNTS_EXCLUDED_FROM_RECOMPRA_TOTAL = {'ahorro'}`. `total_balance` ya no suma las cuentas de esa lista - el ahorro se sigue viendo en su propia tarjeta y sigue disponible para ajustes/transferencias, simplemente no participa del total "disponible para recomprar".

### ✅ Verificación
- Prueba funcional: QR con $1.000.000 y AHORRO con $4.360.000 → `total_balance` devuelve $1.000.000 (sin el ahorro).
- Verificado también visualmente contra un backend local: "Saldo total (real)" y "Total Recompras" (ver CHANGELOG del frontend) muestran $1.000.000, sin mezclar el $4.360.000 de Ahorro.

**Deploy:** requiere Manual Deploy en Render — sin migración de datos, es solo un cambio de qué se suma en la respuesta del endpoint.

---

## [2026-09-10] - Nueva cuenta AHORRO en Resumen

El usuario pidió agregar una tarjeta de "Ahorro" (saldo real actual: $4.360.000) a Cuentas → Resumen, con la misma flexibilidad de las demás cuentas: poder sumarle/restarle dinero manualmente, y poder transferirle desde cualquier otra cuenta (ej. una parte de las ganancias de fin de mes) o sacarle plata hacia otra cuenta.

### 🏦 `app/routes/accounts.py`
- Nueva cuenta por defecto **AHORRO** (`payment_key='ahorro'`, color `emerald`, `sort_order=8`) en `DEFAULT_ACCOUNTS`. Como `seed_default_accounts()` ya es idempotente y no destructivo (solo agrega cuentas que falten, igual que cuando se agregó BBVA), esta se crea sola en el próximo arranque sin tocar el saldo de ninguna cuenta existente.
- **No fue necesario tocar ningún otro endpoint**: "Ajuste manual de saldo" y "Transferir entre cuentas" ya operan de forma genérica sobre cualquier `account_id` — en cuanto la cuenta existe, ambos flujos funcionan con ella automáticamente.

### ✅ Verificación
- Prueba funcional contra `app.test_client()` + SQLite temporal: la cuenta AHORRO se siembra sola (arranca en $0, sin afectar el saldo $0 de las demás en una BD nueva); un ajuste manual de entrada por $4.360.000 la deja en $4.360.000; una transferencia de $500.000 desde QR hacia AHORRO deja QR en $500.000 y AHORRO en $4.860.000.
- Probado también visualmente con Playwright contra un backend local: la tarjeta aparece en el grid de Resumen y en ambos selects de "Transferir entre cuentas".

**Deploy:** requiere Manual Deploy en Render — la cuenta se crea sola al arrancar, arranca en $0. **El usuario debe hacer un "Ajuste manual → Entrada → $4.360.000" una sola vez** después del deploy para reflejar el saldo real actual (a propósito no se hardcodeó ese monto en el código: `seed_default_accounts()` es una función genérica de estructura, no de datos reales).

---

## [2026-09-09] (continuación 2) - Cuentas Recompras: la comisión no se estaba descontando de ninguna cuenta

El usuario detectó, revisando un envío real ($189.800 por QR), que el "Valor neto" mostrado (comisión ya restada) no correspondía a lo que realmente pasa: a Jhonatan le llega el monto completo que se digita, y la comisión la debería asumir la tienda descontándola de la cuenta de origen — no del socio.

### 🐛 La causa
- `_sync_entry_account_movements()` descontaba de cada cuenta (efectivo/QR/etc.) exactamente el monto digitado, **sin sumarle la comisión**. La comisión (4‰) se calculaba y se mostraba en pantalla, pero nunca salía de ninguna cuenta real - dinero "invisible" que el banco sí cobra pero el sistema nunca registraba como salida.
- El balance de Jhonatan (`recibido = total_enviado + sobrante_acumulado`) ya usaba el monto completo (sin restar comisión) - esa parte ya estaba bien, coincidiendo con lo que el usuario espera.

### 🔧 `app/routes/repurchase.py` — `_sync_entry_account_movements()`
- Ahora descuenta de cada cuenta el monto enviado **más su parte proporcional de la comisión** del envío. Si todo el envío sale de un solo medio (el caso típico), toda la comisión sale de esa cuenta. Si un envío se reparte entre varios medios, la comisión se reparte proporcionalmente, con el resto exacto del redondeo asignado al último medio procesado (para que la suma cuadre exacto, sin perder ni sobrar un peso).
- Ejemplo real verificado: QR=$189.800, comisión 4‰=$759 → antes se descontaban $189.800 de QR; ahora se descuentan $190.559 (correcto).

### 🗄️ `app/models/repurchase.py`
- Nueva propiedad `total_a_descontar` = `total_enviado + fee_4mil` (lo que realmente sale de las cuentas), expuesta en `to_dict()`. `valor_sobrante` (enviado − comisión) se deja intacta en el modelo por compatibilidad, pero ya no se usa en el frontend para mostrar el "valor neto" de cada envío.

### ✅ Verificación
- Prueba funcional contra `app.test_client()` + SQLite temporal: envío de $189.800 solo por QR → cuenta QR descontada exactamente $190.559. Envío repartido en 2 medios (efectivo $100.000 + QR $89.800, mismo total) → comisión repartida $400/$359, suma exacta $190.559 entre ambas cuentas, sin error de redondeo.
- Probado end-to-end con Playwright contra un backend local (nunca producción): guardar el envío real de $189.800 por QR desde la UI dejó la cuenta QR en **-$190.559** y el "Balance disponible (Jhonatan)" en **$189.800** - exactamente el comportamiento esperado.
- **No es retroactivo**: los envíos ya sincronizados antes de este fix no se recalculan ni se les descuenta la comisión faltante con efecto retroactivo - solo los envíos nuevos (creados/editados desde este cambio) aplican la comisión correctamente.

**Deploy:** requiere Manual Deploy en Render — sin migración de datos (cambio de comportamiento hacia adelante únicamente).

## [2026-09-09] (continuación) - Fix: "Diferencia con Alegra" en Cuentas usaba una fórmula distinta a la del cierre

Tras desplegar el fix de zona horaria (ver entrada anterior, mismo día), el usuario hizo el cierre del 8, vio "¡Cierre Exitoso! Los montos registrados coinciden con los datos de Alegra", pero en Cuentas la pantalla de sincronización mostraba "Diferencia con Alegra: $253.200" para ese mismo cierre. Investigado: son dos fórmulas distintas.

### 🐛 La causa
- `validar_cierre()` (`cash_calculator.py`), la que decide si el cierre sale "exitoso", compara `Alegra efectivo + Excedente efectivo - Gastos operativos - Préstamos + Desfases` contra el total a consignar — los ajustes existen porque Alegra reporta el efectivo de venta ANTES de sacar excedentes/gastos/préstamos.
- La comparación de `accounts.py` (`_claim_and_credit_closing`, ejecutada al sincronizar) volvía a golpear la API de Alegra por su cuenta y comparaba `efectivo_para_consignar_final` (YA con esos ajustes aplicados) directo contra el efectivo crudo de Alegra, **sin sumar el excedente ni restar gastos/préstamos**. Un cierre con un excedente/gasto de $X mostraba una "diferencia" de $X en Cuentas aunque el cierre hubiera validado perfecto.
- Reproducido con un caso sintético idéntico al reportado (excedente de $253.200, cierre válido): la fórmula vieja daba exactamente $253.200 de diferencia; la correcta da $0.

### 🔧 `app/routes/cash_closing.py` — `_apply_closing_fields()`
- Ahora guarda en el `CashClosing` la comparación con Alegra que **ya se calculó** al momento del cierre (`validacion_cierre`, con todos los ajustes), en vez de dejar que `accounts.py` la recalcule después con una fórmula distinta: `alegra_total_efectivo`, `alegra_total_transferencia`, `alegra_total_tarjeta`, `alegra_discrepancy` (= `suma_efectivo_ajustada - efectivo_para_consignar`, la misma resta que decide si el cierre validó), `alegra_checked = True`.

### 🔧 `app/routes/accounts.py` — `_claim_and_credit_closing()`
- Eliminada la segunda consulta a Alegra y el recálculo de discrepancia durante la sincronización — ahora simplemente reutiliza `closing.alegra_discrepancy`, ya correcto desde que se guardó el cierre. Efecto secundario positivo: una llamada menos a la API de Alegra por cada sincronización, y un punto menos de falla (ya no hay un `try/except AlegraConnectionError` en este paso). Imports de `AlegraClient`/`AlegraConnectionError` removidos por quedar sin uso en este archivo.
- **Nota para cierres históricos ya sincronizados** (antes de este fix): su `alegra_discrepancy` guardado quedó calculado con la fórmula vieja (potencialmente incorrecto si esos días tuvieron excedentes/gastos/préstamos). No es recalculable automáticamente porque el cierre no guarda esos valores por separado (solo el total final ya ajustado) — si hace falta auditar un día específico, hay que revisarlo a mano. Los cierres nuevos, de aquí en adelante, ya quedan correctos desde el momento en que se guardan.

### ✅ Verificación
- `python -c "import ast; ..."` sin errores en los 2 archivos.
- La app arranca correctamente (99 rutas registradas) tras remover los imports sin uso.
- Prueba dedicada llamando directamente a `validar_cierre()` con el escenario exacto reportado (Alegra $1.000.000 en efectivo, excedente $253.200, cierre válido): confirma `cierre_validado=True`, la fórmula vieja da $253.200 de "diferencia" inexistente, la nueva da $0.

**Deploy:** requiere Manual Deploy en Render — sin migración de datos adicional (los cierres nuevos se guardan correctos desde que se suben estos cambios; los históricos quedan con el valor viejo, sin corrección automática por lo explicado arriba).

---

## [2026-09-09] - Fix crítico: bug de zona horaria en `parse_colombia_date` corría 1 día toda fecha de cierre + corrección de datos históricos

El usuario reportó que hizo el cierre del 8 de septiembre, vio "¡Cierre Exitoso!", pero el aviso de "cierre pendiente" seguía diciendo que faltaba. Investigado a fondo: no fue un error del usuario, es un bug real que lleva casi un año en el código.

### 🐛 `app/utils/timezone.py` — `parse_colombia_date()`
- **La causa raíz:** para una fecha simple sin hora (ej. `"2026-09-08"`, exactamente lo que manda el frontend), `parser.isoparse()` devuelve un `datetime` **naive** (sin zona horaria). Llamarle `.astimezone(COLOMBIA_TZ)` a un datetime naive hace que Python asuma que representa la hora **local del servidor** — y Render corre sus contenedores en **UTC**, no en hora de Colombia. Resultado: convertir "medianoche asumida como UTC" a Colombia (UTC-5) da las 7pm del día ANTERIOR, y `.date()` sobre eso devuelve un día menos.
- Reproducido y confirmado exactamente: `parse_colombia_date("2026-09-08")` en un servidor con hora de sistema en UTC devolvía `closing_date = 2026-09-07`.
- **Bug presente desde el commit `4461655` (2025-11-16)** — existe desde que se creó esta función, casi un año antes de este fix.
- **Qué SÍ estuvo bien todo este tiempo:** los montos del cierre y la comparación con Alegra (`client.get_sales_summary(str(cash_request.date))`, línea 252 de `cash_closing.py`) usan el string de fecha crudo, nunca pasan por esta función — así que ningún cierre calculó mal su dinero. Solo la ETIQUETA `closing_date` guardada en la tabla `cash_closings` (usada por `pending-dates`, `sync-daily`, `sync-status` y el filtro de fecha de `list_movements`) quedaba corrida un día.
- **Fix:** si el datetime parseado es naive (sin offset explícito), ahora se localiza directamente como hora de Colombia (`COLOMBIA_TZ.localize(dt)`) en vez de convertirse desde una zona ambigua. Si el string SÍ trae un offset explícito, se sigue convirtiendo normalmente. Verificado que ya no depende en absoluto de la zona horaria del sistema operativo.
- Afecta (y corrige de una sola vez, por ser la misma función compartida) los 4 puntos donde se usaba: `cash_closing.py` (persistencia del cierre y preconsulta), `accounts.py` (`list_movements` por rango de fechas, `sync-daily` con fecha explícita).

### 🗄️ `app/__init__.py` — `_fix_historical_closing_dates_timezone_bug()` (nueva migración de datos, una sola vez)
- Como el bug existe desde antes de que se creara el módulo Cuentas (28 de agosto), **todo** cierre guardado hasta ahora tiene `closing_date` corrida 1 día hacia atrás respecto al día real que seleccionó la vendedora. A pedido del usuario, se corrige automáticamente en el próximo arranque: suma 1 día a cada `CashClosing` que ya existía antes de este deploy.
- **Riesgo real identificado y resuelto:** como `closing_date` es única, sumar 1 día en cualquier orden puede chocar momentáneamente con el cierre del día siguiente (ej. el 6 se convierte en 7 mientras el 7 original todavía no se ha tocado → violación de la restricción única). Se procesa en orden **descendente** (`closing_date DESC`) con un `flush()` por fila, así la fecha destino siempre queda libre antes de escribirla. Verificado con 3 cierres en días **consecutivos** (el caso de riesgo exacto): sin errores.
- Guardada con una bandera en `app_settings` (`closing_date_timezone_offset_fix_applied`) para que **nunca se repita**, ni en el próximo reinicio ni en ningún deploy futuro — los cierres creados con el código ya corregido no se tocan.

### ✅ Verificación
- `parse_colombia_date("2026-09-08")` ya no depende de la zona horaria del sistema (confirmado simulando explícitamente un sistema en UTC, como Render).
- Migración probada con `app.test_client()`/`create_app()` real contra SQLite temporal: 3 cierres en fechas consecutivas (7, 8, 9 de septiembre) corregidos correctamente a (8, 9, 10) en la primera corrida, sin violar la restricción única; una segunda llamada a `create_app()` confirma que no se vuelve a aplicar.

**Deploy:** requiere Manual Deploy en Render — la migración de datos corre sola en el próximo arranque, no requiere ningún paso manual en la base de datos. **Importante para el usuario:** después de este deploy, el cierre del 8 de septiembre (que quedó guardado como 7) debe aparecer corregido a la fecha real automáticamente.

---

## [2026-09-08] - Aviso de cierres pendientes; sincronización automática cubre días atrasados; estado y alertas de sincronización

A raíz de una pregunta del usuario sobre qué pasa si no se hace el cierre de caja un día y se hace atrasado al día siguiente: se confirmó que ni el botón "Sincronizar ahora" ni el cron de las 9pm sincronizaban nada que no fuera la fecha de **hoy**, así que un cierre atrasado nunca se acreditaba a las cuentas. Esta entrada corrige eso y agrega visibilidad sobre el estado de la sincronización.

### 🗄️ `app/models/app_setting.py` (nuevo)
- Tabla genérica clave/valor (`app_settings`) para banderas que el sistema necesita recordar entre reinicios sin ameritar su propia tabla. Se crea sola en el próximo arranque vía `db.create_all()` (registrada en `app/__init__.py`), sin necesitar `ALTER TABLE` manual.

### 🔔 `app/routes/cash_closing.py` — `GET /api/cash_closing/pending-dates`
- Nuevo endpoint (roles admin/sales) que devuelve las fechas pasadas sin cierre de caja registrado, para alimentar el aviso fijo del dashboard.
- **Ancla de "empezar desde hoy"** (`_get_or_init_pending_closings_tracking_start`, usa `app_settings`): la primera vez que se consulta este endpoint (en la práctica, el día del deploy) se guarda esa fecha como punto de partida y **nunca se mueve hacia atrás**. Sin esto, una tienda que ya viene usando el sistema hace meses (con cierres a veces llevados a mano, o días sueltos sin registrar antes de que existiera este aviso) habría visto aparecer de golpe todo ese historial como "pendiente" el día que se activa la función. Verificado con una BD sembrada con huecos históricos reales (mayo-julio): la primera consulta devuelve `missing_dates: []`.
- Tope adicional de 30 días hacia atrás (`PENDING_LOOKBACK_DAYS`) como salvaguarda, aunque en la práctica el ancla de arriba es la que manda casi siempre.

### 🔄 `app/routes/accounts.py` — `POST /api/accounts/sync-daily` reescrito
- **Antes:** sin `date` en el body, sincronizaba únicamente el cierre de **hoy**. Un cierre atrasado (ej. el de ayer, hecho hoy porque no se alcanzó a tiempo) nunca se sincronizaba automáticamente — ni el botón ni el cron lo cubrían jamás.
- **Ahora:** sin `date`, sincroniza **todos** los cierres con `synced_to_accounts=False` hasta hoy inclusive, del más antiguo al más reciente, en una sola llamada. Con `date` explícito se mantiene el comportamiento anterior (sincronizar solo ese día puntual), para llamadas directas a la API contra una fecha específica.
- Lógica de acreditado extraída a `_claim_and_credit_closing(closing, user_id)` (reutilizada tanto para el modo "una fecha" como "todas las pendientes"), conservando el mismo "claim" atómico (`UPDATE ... WHERE synced_to_accounts=False`) que evita doble acreditado ante llamadas concurrentes (cron + clic manual, reintentos de GitHub Actions, etc.).
- El cron (`.github/workflows/daily-accounts-sync.yml`) ya llama sin `date`, así que este cambio lo beneficia automáticamente sin tocar el workflow para esa parte.

### 📊 `app/routes/accounts.py` — `GET /api/accounts/sync-status` (nuevo, solo admin)
- Devuelve `last_synced_date`, `last_synced_at`, `last_discrepancy` (del cierre sincronizado más recientemente), `pending_count` (cuántos cierres existen pero siguen sin sincronizar) y `last_failure` (ver abajo). Alimenta la línea de estado junto al botón "Sincronizar ahora" en Cuentas.
- **Fix (mismo día, encontrado por el usuario al revisar la pantalla):** "el cierre sincronizado más recientemente" estaba ordenado por `synced_at` (cuándo se ejecutó la sincronización), no por `closing_date` (qué día es el cierre). Si un cierre atrasado (ej. el del día 6) se sincronizaba DESPUÉS que uno más reciente (ej. el del día 7, ya sincronizado anoche por el cron), la pantalla mostraba el del día 6 — tapando el hecho de que el día 7 ya estaba al día, y confundiendo al usuario sobre a qué día correspondía la diferencia con Alegra mostrada. Corregido: ahora ordena por `closing_date DESC` (con `synced_at DESC` como desempate), mostrando siempre el día calendario más reciente ya sincronizado. Verificado replicando el escenario exacto (día 7 sincronizado anoche, día 6 atrasado sincronizado hoy en la mañana): ahora sí muestra el día 7 con su propia discrepancia.
- **Segundo ajuste (mismo día, a pedido del usuario):** aunque ya mostraba el día correcto, seguía existiendo el riesgo de mostrar la diferencia con Alegra de un día de **antes** de que existiera esta pantalla (ej. -$132.620 de un cierre viejo) como si fuera "lo último" - el usuario prefirió que esta línea solo considere cierres de **hoy en adelante** (mismo ancla que ya usa `pending-dates`, reutilizando `_get_or_init_pending_closings_tracking_start`). Ahora `last_synced`/`last_discrepancy` se filtran por `closing_date >= tracking_start`: mientras no exista un cierre sincronizado desde esa fecha en adelante, la pantalla muestra "Aún no se ha sincronizado ningún cierre" en vez de un dato viejo. **Importante:** este filtro es solo de pantalla — `pending_count` y el acreditado real de `sync_daily` NO se filtran por esta ancla, así que un cierre atrasado de antes de hoy sigue acreditándose a las cuentas con normalidad (verificado con una prueba dedicada: un cierre viejo sin sincronizar se sigue contando en `pending_count` y se acredita igual al llamar `sync-daily`, pese al ancla).

### 🚨 `app/routes/accounts.py` — `POST /api/accounts/sync-failure` (nuevo) + `.github/workflows/daily-accounts-sync.yml`
- El workflow de GitHub Actions ahora tiene un segundo paso (`if: failure()`) que llama a este endpoint cuando el cron falla después de sus 3 reintentos — así el fallo queda visible en el sistema (banner rojo en Cuentas) en vez de perderse en un log de CI que nadie revisa a diario. Reutiliza el mismo `X-Sync-Token` que ya existía, sin secrets nuevos.
- La alerta se limpia sola en la siguiente `sync_daily` exitosa (`_clear_sync_failure_alert()`), **incluso si no había nada pendiente que sincronizar** — llegar hasta ahí ya prueba que el backend y la base de datos responden bien. Bug real encontrado y corregido durante las pruebas: la primera versión solo limpiaba la alerta en la rama "sí había algo que sincronizar", dejando la alerta pegada para siempre si alguien hacía clic en "Sincronizar ahora" sin que hubiera nada pendiente.

### ✅ Verificación
- `python -m py_compile` sin errores en los 4 archivos tocados.
- Pruebas funcionales con `app.test_client()` + SQLite temporal (sin tocar producción): ancla de `pending-dates` fijándose en la primera llamada y no listando historial viejo con huecos; `sync-daily` sincronizando 3 días pendientes (2 atrasados + hoy) en una sola llamada y sumando el monto correcto; segunda llamada sin duplicar saldo; `sync-status` reflejando última sincronización y discrepancia; `sync-failure` registrando la alerta y `sync-daily` limpiándola después, incluso sin cierres pendientes.
- Bug real encontrado y corregido antes de dar por buena la implementación: faltaba `from datetime import datetime` a nivel de módulo en `cash_closing.py`, causando `NameError` en la primera llamada real a `pending-dates` (no se detectó con `ast.parse`, solo al ejecutar el endpoint).

**Deploy:** requiere Manual Deploy en Render (este servicio no tiene auto-deploy activo) — la tabla `app_settings` se crea sola al arrancar, sin pasos manuales en la base de datos.

---

## [2026-09-02] - Fix: import roto en metas de ventas; timeout de Gunicorn insuficiente para inventario completo

### 🐛 `app/routes/cash_closing.py`
- `/api/sales_comparison_yoy` (usado por "Metas de Ventas" en Totales de Ventas) fallaba con 500 en el 100% de los casos: `from app.utils.formatting import format_cop` referenciaba un módulo inexistente (el módulo real es `app.utils.formatters`, como ya se importaba correctamente unas líneas más abajo en el mismo archivo). Typo corregido. Confirmado en producción antes del fix: `{"details": "No module named 'app.utils.formatting'", "error": "Error inesperado al procesar la solicitud"}`.

### ⏱️ `Procfile`
- El botón "Consultar Inventario" (`GET /api/direct/inventory/value-report?limit=3000`) pagina secuencialmente contra Alegra (200 items por página) y la propia UI advierte "puede tardar entre 1 y 3 minutos" — pero Gunicorn tenía `--timeout 120`, por debajo de lo que la app promete. Reproducido en producción: a los 120.7s exactos el worker es matado y el cliente recibe un 500 HTML crudo (no el error JSON controlado de Flask). Se subió `--timeout 120` → `--timeout 240` para dar margen sobre los 3 minutos anunciados. No resuelve la causa de fondo (la paginación secuencial contra Alegra), solo evita que la petición se corte a mitad de camino; documentado en `MEJORAS_PENDIENTES.md` como candidato a paralelizar más adelante.

### ✅ Verificación
- `python -m py_compile` sin errores en `cash_closing.py`
- Fix de `format_cop` verificado por inspección: `app/utils/formatters.py` sí exporta `format_cop` (se usa igual en la línea 860 del mismo archivo)
- Cambio de timeout es de una sola línea en `Procfile`, sin lógica que probar; se verificará en producción tras el deploy manual en Render

**Deploy:** requiere Manual Deploy en Render (este servicio no tiene auto-deploy activo).

## [2026-09-01] - Comisión editable por envío; quitar "valor no enviado" de la UI

### 💰 Comisión editable (`app/models/repurchase.py`, `app/routes/repurchase.py`)
- Nueva columna `RepurchaseEntry.fee_override` (Float, nullable): si está seteada, `fee_4mil` la usa en vez de calcular el 4‰ automático sobre `total_enviado`. `to_dict()` la expone.
- `create_entry`/`update_entry` aceptan `fee_override` en el payload (número o `null` para volver al cálculo automático)
- `list_entries`: el total de comisión del mes ahora es la **suma de `fee_4mil` de cada envío** (respeta los overrides) en vez de recalcular 4‰ sobre el total agregado
- `monthly_summary`: mismo ajuste, acumula `fee_4mil` por envío en vez de recalcular por mes

### 🗑️ `valor_no_enviado` sigue existiendo en el modelo/DB (sin cambios) pero se quitó de la interfaz del frontend — ver [CHANGELOG del frontend](../Cierre-Caja-Puerto-Carreno-Frontend/CHANGELOG.md). No se tocó el backend para este campo: no participaba de ningún cálculo, así que dejar de enviarlo desde el formulario no requiere ningún cambio aquí (el default sigue siendo 0).

### 🗄️ Migración
- `app/__init__.py`: nueva columna `repurchase_entries.fee_override` (`ALTER TABLE`, sin DEFAULT — NULL = comisión automática, comportamiento idéntico al de siempre para todos los envíos existentes)

### ✅ Verificación
- `python -m py_compile` sin errores
- Probado end-to-end contra backend local: envío de $1.000.000 en efectivo muestra $4.000 de comisión automática (4‰); al sobrescribirla a $10.000 y guardar, la tabla y el pie de página ("Total Facturas") reflejan $10.000 / $990.000 neto correctamente, con un ícono ✎ indicando que la comisión fue editada a mano

---

## [2026-09-01] - Conectar Cuentas Recompras con Resumen: los envíos descuentan saldo real

### 💸 `app/routes/repurchase.py`
- Nuevo mapeo `REPURCHASE_ACCOUNT_MAP` (medio de pago del envío → `payment_key` de la cuenta en Resumen: efectivo→cash, datafono→addi_datafono, qr→qr, daviplata→daviplata, nequi→nequi, bbva→bbva)
- Nueva función `_sync_entry_account_movements()`: al crear un envío, descuenta automáticamente cada cuenta según el medio de pago usado (crea un `AccountMovement` tipo `repurchase_send`, ligado al envío vía `reference_id=f'repurchase-entry-{id}'`); al editar, revierte los movimientos anteriores y crea los nuevos según los montos actualizados; al eliminar, revierte (repone el saldo). Todo bloqueando las cuentas tocadas (`with_for_update`, orden determinístico por id) para evitar carreras con ajustes/transferencias concurrentes
- **No retroactivo:** solo los envíos creados desde este cambio (`synced_to_accounts=True`) participan de esta sincronización. Los envíos ya existentes en la base no se tocan, ni siquiera si se editan después — quedan como estaban, sin conectar a ninguna cuenta
- `valor_no_enviado` (plata aún no enviada) y `sobrante_mes_anterior` (plata que el socio ya tenía) quedan fuera del descuento a propósito: no representan salida de dinero de una cuenta en ese movimiento

### 🏦 `app/routes/accounts.py`
- Nueva cuenta por defecto **BBVA** (`payment_key='bbva'`, saldo inicial $0) — el campo BBVA de los envíos no tenía cuenta equivalente en Resumen
- `seed_default_accounts()` ahora agrega cuentas que falten sin volver a tocar las existentes (antes solo sembraba si la tabla estaba completamente vacía) — así la cuenta BBVA se crea también en producción sin afectar los saldos ya acumulados de las otras 6

### 🗄️ Modelos y migración
- `app/models/repurchase.py`: nueva columna `synced_to_accounts` (Boolean, sin default SQL a propósito — los envíos existentes quedan en NULL/False)
- `app/models/account.py`: nuevo tipo de movimiento documentado `repurchase_send`
- `app/__init__.py`: migración seguro (`ALTER TABLE`) para la columna nueva

### ✅ Verificación
- `python -m py_compile` sin errores
- Probado end-to-end contra un backend local (SQLite, sin tocar producción): replicando el ejemplo real del usuario — ADDI+DATÁFONO con $8.000.000, se registra un envío con datáfono=$2.000.000 → el saldo de Resumen baja a $6.000.000 automáticamente. Se probó también editar ese envío (subir a $5.000.000 → saldo baja a $3.000.000, revirtiendo primero el movimiento viejo) y eliminarlo (saldo vuelve a $8.000.000)

---

## [2026-09-01] - Categorizar compras de Cuentas Recompras (ropa vs. gasto operacional)

### 🏷️ `app/models/repurchase_purchase.py`
- Nueva columna `category` en `RepurchasePurchase` (`VARCHAR(20)`, default `'ropa'`). Valores válidos: `'ropa'` (compra de mercancía, se soporta con factura) u `'operacional'` (gasolina, bolsas, cajas de cartón, etc.)
- Incluida en `to_dict()`

### 🔧 `app/__init__.py`
- Migración segura (mismo patrón `ALTER TABLE ADD COLUMN` ya usado en el proyecto) para agregar `category` a `repurchase_purchases` sin borrar datos existentes — filas antiguas quedan como `'ropa'` por defecto

### 🔀 `app/routes/repurchase.py`
- `POST /api/repurchase/purchases` y `PUT /api/repurchase/purchases/<id>` validan y persisten `category` (rechaza valores fuera de `('ropa', 'operacional')` con 400)
- `GET /api/repurchase/purchases` ahora devuelve `total_ropa` y `total_operacional` además de `total_compras`, para que el frontend muestre subtotales por categoría

### Por qué
El socio que hace las recompras de ropa (Jhonatan) también incurre en gastos operacionales (gasolina, bolsas, cajas) con el mismo dinero enviado. El balance ya restaba cualquier "compra" registrada — esto solo agrega la distinción para poder ver cuánto se fue en mercancía vs. en gastos operacionales, sin cambiar la matemática del balance (`recibido - compras`, sin importar la categoría).

### ✅ Verificación
- `python -m py_compile` sin errores en los 3 archivos tocados
- Probado end-to-end contra un backend local (SQLite local, sin tocar producción/Render): migración de columna confirmada en logs de arranque, creación de compra con `category='operacional'` y `category='ropa'` (default), subtotales y balance recalculados correctamente en la UI tras cada guardado

---

## [2026-08-21] - Re-verificación del cambio del 2026-08-19 (sin cambios de código)

### ✅ Re-confirmado localmente, todo sigue pasando
- 33/33 tests unitarios, 13/13 checks funcionales, sin regresiones. No hubo cambios de código en esta sesión.

### ⚠️ Hallazgo: Render no había desplegado el commit `2678c9d`
- Dos días después del push del 2026-08-19, `GET https://cierre-caja-api.onrender.com/health` seguía respondiendo el JSON **sin** el campo `"database"` y sin el header `X-Request-Id` — es decir, el código en producción seguía siendo el anterior al commit `2678c9d`, pese a que el push a `main` fue exitoso
- No se pudo determinar la causa exacta (sin acceso al dashboard/API de Render desde este entorno): puede ser Auto-Deploy desactivado, un build fallido servido en silencio, o el webhook de GitHub desconectado
- Se agregó una sección nueva a [TROUBLESHOOTING.md](TROUBLESHOOTING.md#cómo-verificar-que-render-desplegó-los-últimos-cambios) con el procedimiento para verificar esto en el futuro antes de asumir que un push ya está en producción

---

## [2026-08-19] - Arranque seguro, caché/retries hacia Alegra, logging estructurado y health check extendido

### 🛡️ Validación de configuración al arrancar (`app/config.py`, `app/__init__.py`)
- `Config.validate()` (chequeos de negocio: `ALEGRA_USER`, `ALEGRA_PASS`, `BASE_OBJETIVO`, `UMBRAL_MENUDO`) ahora se invoca en `create_app()`, junto con el nuevo `Config.validate_security()` (chequea que `SECRET_KEY`/`JWT_SECRET_KEY` no sigan en su valor por defecto)
- En producción (`DEBUG=False`), si falta algo crítico el arranque se aborta con `RuntimeError` en vez de quedar "roto" en silencio; en DEBUG/TESTING solo advierte por log
- **Importante:** `Config.validate()` (sin `_security`) se sigue usando tal cual en `app/routes/cash_closing.py` en cada request de `/api/sum_payments` — los checks de secretos viven aparte en `validate_security()` para no bloquear cada cierre de caja solo porque `SECRET_KEY`/`JWT_SECRET_KEY` no estén rotados. (Este fue un bug real detectado y corregido durante las pruebas de esta misma sesión: la primera versión mezclaba ambos checks en `validate()` y hacía que `/api/sum_payments` devolviera 500 en cualquier entorno sin esas dos variables seteadas explícitamente.)

### ⚡ Caché + reintentos con backoff hacia Alegra (`app/services/alegra_client.py`, nuevo `app/utils/ttl_cache.py`)
- `get_invoices_by_date()` cachea en memoria las facturas de fechas **pasadas** (el día actual NUNCA se cachea, porque sigue recibiendo ventas) — TTL configurable vía `ALEGRA_CACHE_TTL_SECONDS` (default 600s)
- Reintentos automáticos con backoff exponencial (adaptador `urllib3.Retry` montado en la sesión de `requests`) para peticiones GET ante timeouts, errores de conexión y HTTP 429/500/502/503/504 — nunca reintenta POST/PUT/DELETE, para evitar duplicar operaciones

### 📋 Logging estructurado JSON + Sentry opcional (nuevo `app/utils/logging_utils.py`)
- Cada request recibe un `request_id` (header `X-Request-Id`, generado o propagado si el cliente ya lo manda) correlacionado en todos sus logs
- Formato controlado por `LOG_FORMAT` (default `json` en producción, `text` en DEBUG)
- `setup_sentry()` en `app/__init__.py`: se activa solo si se define `SENTRY_DSN`; si `sentry-sdk` no está instalado no rompe el arranque. Se agregó `sentry-sdk[flask]==2.18.0` a `requirements.txt`

### 🩺 `/health` extendido (`app/routes/health.py`)
- Ahora también verifica conectividad a la base de datos (`SELECT 1`) además del check de Alegra que ya existía

### 🧪 Fix de tests preexistentes (no relacionado a los cambios de arriba)
- `tests/test_cash_calculator.py`: `test_aplicar_ajustes` y `test_calcular_venta_efectivo_alegra` esperaban una fórmula vieja (restar gastos/préstamos) que ya no coincide con la lógica actual documentada como "Escenario A" en `cash_calculator.py` (gastos y préstamos ya se sacan físicamente del efectivo ANTES de contar, así que no se vuelven a restar). Se actualizaron las expectativas de ambos tests para que coincidan con el comportamiento real y documentado del código — no se tocó `cash_calculator.py`.

### ✅ Verificación realizada
- `pytest` no se pudo correr en este entorno por un bug pre-existente del runner en Windows (ver [TROUBLESHOOTING.md](TROUBLESHOOTING.md#pytest-falla-con-io-operation-on-closed-file), reproducible en código sin modificar). Se corrieron los tests unitarios puros (`test_cash_calculator.py`, `test_formatters.py`, `test_knapsack_solver.py`) mediante un script manual: **33/33 pasaron**.
- Pruebas funcionales manuales con `app.test_client()` contra una base SQLite temporal: `/health` (con y sin DB/Alegra simulando fallos), login correcto/incorrecto/usuario inexistente/email inválido, `/auth/verify` con y sin token, ruta protegida por rol (`/api/users`), y `/api/sum_payments` con credenciales de Alegra inválidas (confirma que devuelve un error controlado — 502 — en vez de un 500 sin manejar). **13/13 checks pasaron** (tras corregir el bug de `validate()` descrito arriba).
- Caché y retry de `AlegraClient` verificados con un script que mockea `session.get`: confirma 1 sola llamada HTTP para 2 consultas de una fecha pasada (cache hit), y que el día actual nunca se sirve desde caché.

---

## Notas Técnicas
- Backend: Python 3.14.3, Flask 2.2.5, Gunicorn 22.0.0
- Ver [README.md](README.md) para instalación y [TROUBLESHOOTING.md](TROUBLESHOOTING.md) para problemas comunes de entorno

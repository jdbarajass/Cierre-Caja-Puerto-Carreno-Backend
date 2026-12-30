"""
Endpoint de cierre de caja
"""
from datetime import datetime, timedelta
from flask import Blueprint, request, jsonify, current_app
from pydantic import ValidationError as PydanticValidationError
from flasgger import swag_from

from app.config import Config
from app.models.requests import CashClosingRequest
from app.services.cash_calculator import (
    CashCalculator,
    procesar_excedentes,
    procesar_desfases,
    calcular_totales_metodos_pago,
    validar_cierre,
    preparar_respuesta_completa
)
from app.stores import (
    get_alegra_client,
    get_alegra_credentials,
    get_base_objetivo,
    get_current_store,
    get_closings_start,
    store_setting_key,
)
from app.exceptions import (
    ValidationError,
    AlegraConnectionError,
    ConfigurationError
)
from sqlalchemy.exc import IntegrityError
from app.models.user import db
from app.models.cash_closing import CashClosing
from app.models.expense import EXPENSE_SUBCATEGORIES
from app.models.app_setting import AppSetting
from app.services import qr_surplus
from app.utils.timezone import (
    get_current_datetime,
    format_datetime_info,
    get_colombia_now,
    parse_colombia_date,
    validate_date_is_colombia,
    format_colombia_datetime,
    get_colombia_timestamp
)
from app.middlewares.auth import token_required, get_current_user, role_required_any

bp = Blueprint('cash_closing', __name__)


@bp.route('/sum_payments', methods=['POST', 'OPTIONS'])
@token_required
@role_required_any(['admin', 'sales'])
def sum_payments():
    """
    Procesa un cierre de caja con integración a Alegra
    ---
    tags:
      - Cierre de Caja
    parameters:
      - in: body
        name: body
        required: true
        schema:
          type: object
          required:
            - date
          properties:
            date:
              type: string
              format: date
              example: "2025-11-06"
              description: Fecha del cierre en formato YYYY-MM-DD
            coins:
              type: object
              description: Monedas por denominación
              example:
                "50": 0
                "100": 6
                "200": 40
                "500": 1
                "1000": 0
            bills:
              type: object
              description: Billetes por denominación
              example:
                "2000": 16
                "5000": 7
                "10000": 7
                "20000": 12
                "50000": 12
                "100000": 9
            excedente:
              type: number
              minimum: 0
              example: 13500
              description: Dinero excedente que no pertenece a ventas del día
            gastos_operativos:
              type: number
              minimum: 0
              example: 0
              description: Gastos operativos del día
            prestamos:
              type: number
              minimum: 0
              example: 0
              description: Préstamos realizados
    responses:
      200:
        description: Cierre procesado exitosamente
      400:
        description: Error de validación
      500:
        description: Error interno del servidor
      502:
        description: Error al conectar con Alegra (respuesta parcial)
    """
    # Manejar preflight OPTIONS request
    if request.method == "OPTIONS":
        return "", 204

    # Obtener timestamp de la petición
    now, tz_used = get_current_datetime(Config.TIMEZONE)
    datetime_info = format_datetime_info(now)

    current_app.logger.info("=" * 80)
    current_app.logger.info(f"Nueva petición de cierre de caja: {datetime_info['iso']}")

    # Validar configuración
    config_errors = Config.validate()
    if config_errors:
        current_app.logger.error(f"Errores de configuración: {config_errors}")
        raise ConfigurationError(
            f"Configuración incompleta: {', '.join(config_errors)}"
        )

    # Obtener y validar datos del request
    try:
        data = request.get_json(force=True)
    except Exception as e:
        current_app.logger.error(f"Error al parsear JSON: {e}")
        raise ValidationError("JSON inválido en el body del request")

    if not data:
        raise ValidationError("Debe enviar JSON en el body con los datos del cierre")

    # Validar con Pydantic
    try:
        cash_request = CashClosingRequest(**data)
    except PydanticValidationError as e:
        current_app.logger.error(f"Error de validación Pydantic: {e}")
        errors = []
        for error in e.errors():
            field = '.'.join(str(x) for x in error['loc'])
            msg = error['msg']
            errors.append(f"{field}: {msg}")
        raise ValidationError(f"Errores de validación: {'; '.join(errors)}")

    current_app.logger.info(f"Fecha solicitada: {cash_request.date}")

    # Detalle de los gastos operativos (popup del cierre): se valida antes de
    # consultar Alegra para que la vendedora lo corrija en el mismo envío.
    gastos_detalle = _parse_gastos_detalle(data.get('gastos_detalle'), cash_request.gastos_operativos,
                                           cash_request.gastos_operativos_nota)

    # ========================================
    # VALIDAR ZONA HORARIA
    # ========================================
    timezone = cash_request.timezone
    utc_offset = cash_request.utc_offset

    # Validar que la zona horaria sea de Colombia
    if not validate_date_is_colombia(str(cash_request.date), timezone):
        current_app.logger.error(f"Zona horaria inválida: {timezone}")
        raise ValidationError(
            f"Zona horaria inválida. Debe ser America/Bogota, se recibió: {timezone}"
        )

    # ========================================
    # PARSEAR Y VALIDAR FECHA
    # ========================================
    date_string = str(cash_request.date)
    request_timestamp = cash_request.request_timestamp

    # Convertir la fecha a datetime de Colombia
    try:
        cierre_date = parse_colombia_date(date_string)
    except Exception as e:
        current_app.logger.error(f"Error al parsear fecha: {e}")
        raise ValidationError(f"Formato de fecha inválido: {str(e)}")

    # ========================================
    # VALIDACIONES DE NEGOCIO
    # ========================================
    colombia_now = get_colombia_now()

    # Validar que la fecha no sea futura (ya validado en Pydantic, pero doble check)
    if cierre_date.date() > colombia_now.date():
        raise ValidationError(
            f"No se puede realizar un cierre con fecha futura. "
            f"Fecha cierre: {date_string}, Fecha actual Colombia: {colombia_now.strftime('%Y-%m-%d')}"
        )

    # Calcular días de diferencia para logging
    dias_diferencia = (colombia_now.date() - cierre_date.date()).days

    current_app.logger.info(f"✓ Fecha validada: {date_string} (Colombia timezone)")
    current_app.logger.info(f"✓ Días desde el cierre: {dias_diferencia}")

    # Normalizar conteos
    conteo_monedas = cash_request.get_normalized_coins(Config.DENOMINACIONES_MONEDAS)
    conteo_billetes = cash_request.get_normalized_bills(Config.DENOMINACIONES_BILLETES)

    # Procesar excedentes (nueva lógica del backend)
    excedentes_list = data.get("excedentes", [])
    # Carreño: el admin decide si los excedentes de QR suman (qr_surplus.py)
    excedentes_procesados = procesar_excedentes(
        excedentes_list, qr_suma=qr_surplus.counts(get_current_store()))
    total_excedente = excedentes_procesados["total_excedente"]
    excedente_efectivo = excedentes_procesados["excedente_efectivo"]

    # Procesar desfases (nueva funcionalidad)
    desfases_list = data.get("desfases", [])
    desfases_procesados = procesar_desfases(desfases_list)

    # Calcular totales de métodos de pago (nueva lógica del backend)
    # Pasar excedentes_procesados para mostrar totales con excedentes
    metodos_pago = data.get("metodos_pago", {})
    metodos_pago_calculados = calcular_totales_metodos_pago(metodos_pago, excedentes_procesados)

    # Procesar cierre de caja (usando excedente_efectivo para cálculos de venta)
    # IMPORTANTE: Se usa excedente_efectivo porque la venta en efectivo de Alegra
    # debe compararse solo con el excedente en efectivo, no con otros excedentes
    # Usar base_objetivo personalizado si se proporciona, sino usar el valor por defecto de Config
    store_code = get_current_store()
    base_objetivo_a_usar = cash_request.base_objetivo if cash_request.base_objetivo else get_base_objetivo(store_code)
    current_app.logger.info(f"Tienda: {store_code} | Base objetivo a usar: {base_objetivo_a_usar}")

    calculator = CashCalculator(base_objetivo=base_objetivo_a_usar)
    cash_result = calculator.procesar_cierre_completo(
        conteo_monedas=conteo_monedas,
        conteo_billetes=conteo_billetes,
        excedente=excedente_efectivo,
        gastos_operativos=cash_request.gastos_operativos,
        prestamos=cash_request.prestamos,
        desfases=desfases_procesados['total_desfase']
    )

    # Agregar los totales de excedentes al cash_result para incluir en adjustments
    cash_result['adjustments']['excedente_efectivo'] = excedentes_procesados['excedente_efectivo']
    cash_result['adjustments']['excedente_datafono'] = excedentes_procesados['excedente_datafono']
    cash_result['adjustments']['excedente_nequi'] = excedentes_procesados['excedente_nequi']
    cash_result['adjustments']['excedente_daviplata'] = excedentes_procesados['excedente_daviplata']
    cash_result['adjustments']['excedente_qr'] = excedentes_procesados['excedente_qr']
    cash_result['adjustments']['excedente_qr_no_sumado'] = excedentes_procesados['excedente_qr_no_sumado']

    # Obtener datos de Alegra (cuenta de Alegra de la tienda activa)
    alegra_result = None
    alegra_error = None
    alegra_username = get_alegra_credentials(store_code)[0]

    try:
        current_app.logger.info("Consultando datos de Alegra...")
        client = get_alegra_client(store_code)
        alegra_result = client.get_sales_summary(str(cash_request.date))
        current_app.logger.info("✓ Datos de Alegra obtenidos exitosamente")

    except AlegraConnectionError as e:
        current_app.logger.error(f"Error al conectar con Alegra: {e.message}")
        alegra_error = {
            "error": e.message,
            "details": e.payload
        }

        # Si falla Alegra, devolver respuesta parcial con código 502
        partial_response = {
            "success": False,
            "request_datetime": datetime_info['iso'],
            "request_date": datetime_info['date'],
            "request_time": datetime_info['time'],
            "request_tz": tz_used,
            "server_timestamp": get_colombia_timestamp(),
            "timezone": "America/Bogota",
            "date_requested": str(cash_request.date),
            "username_used": alegra_username,
            "cash_count": cash_result,
            "alegra": alegra_error
        }

        current_app.logger.warning("Devolviendo respuesta parcial sin datos de Alegra")
        return jsonify(partial_response), 502

    except Exception as e:
        current_app.logger.error(f"Error inesperado con Alegra: {str(e)}", exc_info=True)
        # ConfigurationError (ej. tienda sin cuenta de Alegra configurada
        # todavía) trae su texto en .message - str(e) sale vacío.
        if isinstance(e, ConfigurationError):
            error_message = e.message
        else:
            error_message = f"Error inesperado: {str(e)}"
        alegra_error = {
            "error": error_message
        }

        # Respuesta parcial para errores inesperados
        partial_response = {
            "success": False,
            "request_datetime": datetime_info['iso'],
            "request_date": datetime_info['date'],
            "request_time": datetime_info['time'],
            "request_tz": tz_used,
            "server_timestamp": get_colombia_timestamp(),
            "timezone": "America/Bogota",
            "date_requested": str(cash_request.date),
            "username_used": alegra_username,
            "cash_count": cash_result,
            "alegra": alegra_error
        }

        return jsonify(partial_response), 502

    # Validar el cierre comparando Alegra con lo registrado (incluye validación de efectivo y desfases)
    validacion_cierre = validar_cierre(
        alegra_result,
        metodos_pago_calculados,
        cash_result,
        excedentes_procesados,
        cash_request.gastos_operativos,
        cash_request.prestamos,
        desfases_procesados
    )

    # Construir respuesta completa exitosa usando la nueva función
    response = preparar_respuesta_completa(
        datos_alegra=alegra_result,
        cash_result=cash_result,
        excedentes_procesados=excedentes_procesados,
        metodos_pago_calculados=metodos_pago_calculados,
        validacion_cierre=validacion_cierre,
        payload_original=data,
        datetime_info=datetime_info,
        tz_used=tz_used,
        username=alegra_username,
        desfases_procesados=desfases_procesados
    )

    # Log resumen del cierre
    current_app.logger.info("=" * 80)
    current_app.logger.info("RESUMEN DEL CIERRE")
    current_app.logger.info("-" * 80)
    current_app.logger.info(f"Fecha: {cash_request.date}")
    current_app.logger.info(f"Total efectivo: {cash_result['totals']['total_general_formatted']}")
    current_app.logger.info(f"Base: {cash_result['base']['total_base_formatted']}")
    current_app.logger.info(f"Estado de base: {cash_result['base']['mensaje_base']}")
    current_app.logger.info(f"A consignar: {cash_result['consignar']['efectivo_para_consignar_final_formatted']}")
    current_app.logger.info(f"Excedente: {cash_result['adjustments']['excedente_formatted']}")
    current_app.logger.info(f"Gastos: {cash_result['adjustments']['gastos_operativos_formatted']}")
    current_app.logger.info(f"Préstamos: {cash_result['adjustments']['prestamos_formatted']}")
    if alegra_result:
        current_app.logger.info(f"Total venta Alegra: {alegra_result['total_sale']['formatted']}")
        for method, data in alegra_result['results'].items():
            current_app.logger.info(f"  {data['label']}: {data['formatted']}")
    current_app.logger.info("-" * 80)
    current_app.logger.info(f"Validación del cierre: {validacion_cierre['validation_status'].upper()}")
    current_app.logger.info(f"  {validacion_cierre['mensaje_validacion']}")

    # ========================================
    # PERSISTIR EL CIERRE (para el módulo de Cuentas)
    # ========================================
    # Estrictamente aditivo: si esto falla por cualquier razón, NUNCA debe
    # afectar la respuesta que ya recibió/recibirá la vendedora - solo se loguea.
    try:
        closing_date = cierre_date.date()

        def _apply_closing_fields(closing_row):
            # Venta según Addi: es un aviso, no un monto acreditado, así que se
            # actualiza también si el cierre ya pasó a Cuentas.
            if cash_request.addi_reportado is not None or cash_request.addi_sin_revisar:
                if cash_request.addi_reportado is not None:
                    closing_row.addi_reportado = cash_request.addi_reportado
                closing_row.addi_alegra = sum(
                    d['total'] for d in alegra_result.get('transfer_breakdown') or [] if d['key'] == 'addi')
                closing_row.addi_revisado_at = datetime.utcnow()

            # Si el cierre de ese día ya fue sincronizado con Cuentas (accounts.py),
            # NO se sobreescriben los montos ya acreditados: hacerlo perdería el
            # registro de qué se acreditó realmente (los AccountMovement ya
            # creados seguirían mostrando el monto viejo). Si la vendedora corrige
            # un cierre que ya fue sincronizado, la corrección se hace con "Ajuste
            # manual" en Cuentas, no reenviando el cierre.
            if closing_row.synced_to_accounts:
                current_app.logger.warning(
                    f"El cierre de {closing_date} se reenvió después de haber sido "
                    f"sincronizado con Cuentas - los montos ya acreditados NO se "
                    f"sobreescriben, usar Ajuste manual si hace falta corregir."
                )
                return
            closing_row.efectivo = cash_result.get('consignar', {}).get('efectivo_para_consignar_final', 0)
            closing_row.nequi = metodos_pago_calculados.get('nequi_luz_helena', 0)
            closing_row.daviplata = metodos_pago_calculados.get('daviplata_jose', 0)
            closing_row.qr = metodos_pago_calculados.get('qr_julieth', 0)
            closing_row.addi_datafono = metodos_pago_calculados.get('total_datafono_real', 0)

            # Excedentes por medio (no son venta): se abonan aparte al
            # sincronizar. `efectivo` ya trae adentro excedente_efectivo
            # (es la plata física); los demás medios no.
            closing_row.excedente_efectivo = excedentes_procesados['excedente_efectivo']
            closing_row.excedente_nequi = excedentes_procesados['excedente_nequi']
            closing_row.excedente_daviplata = excedentes_procesados['excedente_daviplata']
            closing_row.excedente_qr = excedentes_procesados['excedente_qr']
            closing_row.excedente_qr_no_sumado = excedentes_procesados['excedente_qr_no_sumado']
            closing_row.excedente_datafono = excedentes_procesados['excedente_datafono']

            # Solo un Cierre exitoso ('success') se puede sincronizar con
            # Cuentas (ver CashClosing.can_sync). Si la vendedora corrige y
            # reenvía, este estado se actualiza.
            closing_row.validation_status = validacion_cierre['validation_status']
            closing_row.validation_message = (validacion_cierre.get('mensaje_validacion') or '')[:500]

            # Guarda la comparación con Alegra que YA se calculó arriba (con
            # los ajustes de excedentes/gastos/préstamos/desfases - la misma
            # que decide si el cierre sale "exitoso"), en vez de que
            # accounts.py la vuelva a calcular después con una fórmula más
            # simple que no aplica esos ajustes. Bug real reportado por el
            # usuario: un cierre "exitoso" (diferencia ~0 aquí) mostraba una
            # "Diferencia con Alegra" grande en Cuentas, porque sync_daily
            # comparaba efectivo_para_consignar_final (YA ajustado) contra el
            # efectivo crudo de Alegra (SIN ajustar), sin sumar excedentes ni
            # restar gastos/préstamos.
            efectivo_diff = validacion_cierre['diferencias']['efectivo']
            closing_row.alegra_total_efectivo = efectivo_diff['efectivo_alegra']
            closing_row.alegra_total_transferencia = validacion_cierre['diferencias']['transferencias']['alegra']
            closing_row.alegra_total_tarjeta = validacion_cierre['diferencias']['datafono']['alegra']
            closing_row.alegra_discrepancy = efectivo_diff['suma_efectivo_ajustada'] - efectivo_diff['efectivo_para_consignar']
            closing_row.alegra_checked = True

        current_user = get_current_user()
        created_by = current_user.get('userId') if current_user else None

        closing = CashClosing.query.filter_by(store_code=store_code, closing_date=closing_date).first()
        if closing:
            _apply_closing_fields(closing)
            closing.created_by = created_by
            db.session.commit()
        else:
            closing = CashClosing(store_code=store_code, closing_date=closing_date, created_by=created_by)
            _apply_closing_fields(closing)
            db.session.add(closing)
            try:
                db.session.commit()
            except IntegrityError:
                # Dos cierres para la misma fecha llegaron casi al mismo tiempo
                # (doble clic, reintento del frontend) y ambos vieron "no existe
                # todavía" - el que ganó la carrera ya insertó la fila. En vez de
                # perder silenciosamente este segundo envío, se aplica como UPDATE
                # sobre la fila que sí quedó insertada.
                db.session.rollback()
                closing = CashClosing.query.filter_by(store_code=store_code, closing_date=closing_date).first()
                if closing:
                    _apply_closing_fields(closing)
                    closing.created_by = created_by
                    db.session.commit()
                else:
                    raise

        current_app.logger.info(f"Cierre de caja persistido para {closing_date} tienda={store_code} (id={closing.id})")
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"No se pudo persistir el cierre de caja: {e}", exc_info=True)

    # Los gastos operativos del popup quedan en Cuentas → Gastos. Igual de
    # aditivo: si falla, el cierre ya quedó y el admin los registra a mano.
    if gastos_detalle is not None:
        try:
            _sync_closing_expenses(store_code, cierre_date.date(), gastos_detalle,
                                   (get_current_user() or {}).get('userId'))
        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"No se pudieron guardar los gastos del cierre: {e}", exc_info=True)

    # Validación de EFECTIVO (crítica)
    diff_efectivo = validacion_cierre['diferencias']['efectivo']
    current_app.logger.info(
        f"  Efectivo: Alegra {diff_efectivo['efectivo_alegra_formatted']} + "
        f"Excedente {diff_efectivo['excedente_efectivo_formatted']} - "
        f"Gastos {diff_efectivo['gastos_operativos_formatted']} = "
        f"{diff_efectivo['suma_efectivo_ajustada_formatted']} vs "
        f"Consignar {diff_efectivo['efectivo_para_consignar_formatted']} "
        f"({'✓ VÁLIDO' if diff_efectivo['es_valido'] else '✗ NO COINCIDE'})"
    )

    # Otras diferencias
    if validacion_cierre['diferencias']['transferencias']['es_significativa']:
        current_app.logger.info(f"  Diferencia transferencias: {validacion_cierre['diferencias']['transferencias']['diferencia_formatted']}")
    if validacion_cierre['diferencias']['datafono']['es_significativa']:
        current_app.logger.info(f"  Diferencia datafono: {validacion_cierre['diferencias']['datafono']['diferencia_formatted']}")
    current_app.logger.info("=" * 80)

    return jsonify(response), 200


# Gastos operativos que salieron de la caja del día y se escriben en el popup
# del cierre. Se guardan como "De la caja del día" (account_mode 'caja': el
# cierre ya abonó a EFECTIVO lo que quedó) y se reconocen por la nota para
# reemplazarlos si el cierre se reenvía.
CLOSING_EXPENSE_NOTE = 'Gasto operativo del cierre de caja {date}'
CLOSING_EXPENSE_SUBCATEGORIES = ('operativo', 'flete', 'moto_carro', 'aseo', 'inversion')
NO_DESCRIPTION_CONCEPT = 'Gasto del cierre sin descripción'


def _parse_gastos_detalle(raw, gastos_total, nota=''):
    """
    Sin detalle (página vieja guardada en el navegador o llamada directa a la
    API): si hubo gastos, igual queda un gasto con la nota del cierre o "Gasto
    del cierre sin descripción", para que ningún descuento quede sin registro
    (luego se edita en Gastos); sin gastos, None y no se toca Gastos.
    Si lo mandó, cada línea necesita concepto y valor, y la suma debe ser el
    total de gastos operativos del cierre.
    """
    if raw is None:
        if not gastos_total or gastos_total <= 0:
            return None
        concept = (nota or '').strip()[:255] or NO_DESCRIPTION_CONCEPT
        return [{'concepto': concept, 'valor': float(gastos_total), 'subcategoria': 'operativo'}]
    if not isinstance(raw, list):
        raise ValidationError('gastos_detalle debe ser una lista')
    lines = []
    for item in raw:
        item = item if isinstance(item, dict) else {}
        concept = str(item.get('concepto') or '').strip()[:255]
        try:
            value = float(item.get('valor') or 0)
        except (TypeError, ValueError):
            value = -1
        sub = item.get('subcategoria') or 'operativo'
        if not concept or value <= 0:
            raise ValidationError('Cada gasto operativo necesita en qué se gastó y su valor')
        if sub not in CLOSING_EXPENSE_SUBCATEGORIES:
            raise ValidationError(f'Categoría de gasto inválida: {sub}')
        lines.append({'concepto': concept, 'valor': value, 'subcategoria': sub})
    if abs(sum(l['valor'] for l in lines) - (gastos_total or 0)) >= 1:
        raise ValidationError('El detalle de los gastos operativos no suma el total de gastos del cierre')
    return lines


def _sync_closing_expenses(store_code, closing_date, lines, user_id):
    """Reemplaza los gastos del cierre de ese día por las líneas del popup."""
    from app.models.expense import Expense

    note = CLOSING_EXPENSE_NOTE.format(date=closing_date.isoformat())
    closing = CashClosing.query.filter_by(store_code=store_code, closing_date=closing_date).first()
    if closing and closing.synced_to_accounts:
        current_app.logger.warning(
            f"Cierre {closing_date} ya sincronizado: los gastos del popup no se cambian (corregir en Gastos)")
        return
    for old in Expense.for_store(store_code).filter_by(date=closing_date, notes=note, account_mode='caja').all():
        db.session.delete(old)
    for line in lines:
        db.session.add(Expense(
            store_code=store_code, date=closing_date, period=closing_date.strftime('%Y-%m'),
            concept=line['concepto'], subcategory=line['subcategoria'],
            category=EXPENSE_SUBCATEGORIES[line['subcategoria']], direction='out',
            efectivo=line['valor'], account_mode='caja', notes=note, created_by=user_id,
        ))
    db.session.commit()
    current_app.logger.info(f"Gastos del cierre {closing_date} tienda={store_code}: {len(lines)} guardados")


@bp.route('/cash_closing/closed-days', methods=['POST', 'DELETE', 'OPTIONS'])
@token_required
@role_required_any(['admin'])
def mark_store_closed_day():
    """
    "Ese día no se abrió" (2026-12-28): el admin marca un día pasado sin
    cierre para que el aviso de "cierre pendiente" deje de pedirlo en la
    tienda activa. DELETE quita la marca (vuelve a pedirse). Body: {"date": "YYYY-MM-DD"}.
    Solo el aviso: no toca cuentas, ventas ni Alegra.
    ---
    tags:
      - Cierre de Caja
    responses:
      200:
        description: Día marcado (o desmarcado)
      400:
        description: Fecha inválida, de hoy o futura
      409:
        description: Ese día ya tiene cierre registrado
    """
    if request.method == 'OPTIONS':
        return '', 204
    from app.models.store_closed_day import StoreClosedDay

    store = get_current_store()
    date_str = (request.get_json(silent=True) or {}).get('date') or ''
    try:
        day = datetime.strptime(date_str, '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'success': False, 'message': 'Fecha inválida (AAAA-MM-DD)'}), 400

    existing = StoreClosedDay.for_store(store).filter_by(day=day).first()
    if request.method == 'DELETE':
        if existing:
            db.session.delete(existing)
            db.session.commit()
            current_app.logger.info(f"[{store}] Se quitó la marca de 'no se abrió' del {day}")
        return jsonify({'success': True, 'date': day.isoformat(), 'closed': False}), 200

    if day >= get_colombia_now().date():
        return jsonify({'success': False, 'message': 'Solo se puede marcar un día que ya pasó'}), 400
    if CashClosing.for_store(store).filter_by(closing_date=day).first():
        return jsonify({'success': False, 'message': 'Ese día ya tiene cierre de caja registrado'}), 409
    if not existing:
        user = get_current_user() or {}
        db.session.add(StoreClosedDay(store_code=store, day=day, created_by=user.get('userId')))
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()  # doble clic: ya quedó marcado
    current_app.logger.info(f"[{store}] {day} marcado como 'no se abrió'")
    return jsonify({'success': True, 'date': day.isoformat(), 'closed': True}), 200


PENDING_CLOSINGS_TRACKING_SETTING_KEY = 'pending_closings_tracking_start_date'


def _get_or_init_pending_closings_tracking_start(today):
    """
    Ancla desde qué fecha el aviso de "cierre pendiente" empieza a marcar
    días como faltantes. Se fija SOLA la primera vez que alguien consulta
    este endpoint (en la práctica, el día que este aviso queda desplegado en
    producción) y de ahí en adelante nunca se mueve hacia atrás.

    Sin esto, una tienda que ya viene usando el sistema hace meses (con
    cierres llevados a veces a mano, o simplemente con días sueltos sin
    registrar antes de que existiera este aviso) vería aparecer de golpe
    todo ese historial como "pendiente" el día que se activa la función -
    la idea es que el aviso solo vigile hacia adelante desde que se activó.

    Es por tienda (ver store_setting_key): una tienda nueva empieza a vigilar
    desde su primer uso, no desde la fecha en que se activó en Carreño. Si la
    tienda tiene primer cierre (`closings_start`, app/stores.py), nunca vigila
    antes de él.
    """
    store_opening = get_closings_start(get_current_store())
    setting_key = store_setting_key(PENDING_CLOSINGS_TRACKING_SETTING_KEY)
    setting = AppSetting.query.get(setting_key)
    if setting and setting.value:
        try:
            start = datetime.strptime(setting.value, '%Y-%m-%d').date()
            return max(start, store_opening) if store_opening else start
        except ValueError:
            pass  # Valor corrupto/inesperado - se reinicia abajo como si no existiera

    setting = AppSetting(
        key=setting_key,
        value=today.isoformat(),
        updated_at=datetime.utcnow()
    )
    db.session.merge(setting)
    db.session.commit()
    return max(today, store_opening) if store_opening else today


@bp.route('/cash_closing/pending-dates', methods=['GET', 'OPTIONS'])
@token_required
@role_required_any(['admin', 'sales'])
def pending_closing_dates():
    """
    Devuelve las fechas pasadas (antes de hoy, hora Colombia) para las que
    NO existe un cierre de caja registrado - alimenta el aviso recordatorio
    fijo del dashboard ("no se hizo el cierre del día X").

    Nunca mira más atrás del día en que se activó este aviso por primera vez
    (ver _get_or_init_pending_closings_tracking_start) ni más de
    PENDING_LOOKBACK_DAYS días, lo que sea más reciente.
    ---
    tags:
      - Cierre de Caja
    responses:
      200:
        description: Lista de fechas (YYYY-MM-DD, ascendente) sin cierre registrado y cierres no exitosos sin corregir
    """
    if request.method == 'OPTIONS':
        return '', 204

    PENDING_LOOKBACK_DAYS = 30

    today = get_colombia_now().date()
    tracking_start = _get_or_init_pending_closings_tracking_start(today)
    start = max(tracking_start, today - timedelta(days=PENDING_LOOKBACK_DAYS))

    existing_dates = {
        row[0] for row in db.session.query(CashClosing.closing_date)
        .filter(
            CashClosing.store_code == get_current_store(),
            CashClosing.closing_date >= start,
            CashClosing.closing_date < today
        )
        .all()
    }

    # Días que el admin marcó "Ese día no se abrió" (ej. 25-dic): no se piden
    from app.models.store_closed_day import StoreClosedDay
    existing_dates |= {
        row[0] for row in db.session.query(StoreClosedDay.day).filter(
            StoreClosedDay.store_code == get_current_store(),
            StoreClosedDay.day >= start, StoreClosedDay.day < today)
    }

    missing_dates = []
    d = start
    while d < today:
        if d not in existing_dates:
            missing_dates.append(d.isoformat())
        d += timedelta(days=1)

    # Cierres guardados que no salieron exitosos y siguen sin corregir: el
    # aviso sigue visible para vendedoras y admin hasta que se corrijan y se
    # reenvíen (o el admin los corrija en Cuentas → Corrección de cierres).
    from app.services.closing_corrections import unsuccessful
    unsuccessful_closings = unsuccessful(get_current_store(), today - timedelta(days=60), today)

    # Ventas de Addi que en Alegra quedaron en otra cuenta. Es un extra: si
    # falla, los avisos de arriba salen igual.
    from app.services.addi_check import pending_checks
    try:
        addi_checks = pending_checks(get_current_store(), today - timedelta(days=60), today)
    except Exception as e:
        db.session.rollback()
        current_app.logger.error(f"No se pudo revisar Addi contra Alegra: {e}", exc_info=True)
        addi_checks = []

    return jsonify({'success': True, 'missing_dates': missing_dates,
                    'unsuccessful_closings': unsuccessful_closings,
                    'addi_checks': addi_checks}), 200


@bp.route('/cash_closing/addi-check', methods=['PUT', 'OPTIONS'])
@token_required
@role_required_any(['admin', 'sales'])
def update_addi_check():
    """
    Guarda la venta de un día según Addi después de enviado el cierre: la
    vendedora solo si quedó "sin revisar"; el admin también para corregir un
    valor mal escrito. Body: {"date": "YYYY-MM-DD", "addi_reportado": 517500}.
    No toca el cierre, los saldos ni Alegra.
    ---
    tags:
      - Cierre de Caja
    responses:
      200:
        description: Guardado
      400:
        description: Fecha o valor inválido
      403:
        description: La vendedora no puede cambiar un valor ya guardado
      404:
        description: Ese día no tiene un cierre con la revisión de Addi
    """
    if request.method == 'OPTIONS':
        return '', 204
    body = request.get_json(silent=True) or {}
    try:
        day = datetime.strptime(str(body.get('date') or ''), '%Y-%m-%d').date()
    except ValueError:
        return jsonify({'success': False, 'message': 'Fecha inválida (AAAA-MM-DD)'}), 400
    value = body.get('addi_reportado')
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 <= value < 1e12:
        return jsonify({'success': False, 'message': 'Escribe cuánto se vendió según Addi (0 si no hubo)'}), 400

    store = get_current_store()
    closing = CashClosing.for_store(store).filter_by(closing_date=day).first()
    if not closing or closing.addi_revisado_at is None:
        return jsonify({'success': False, 'message': 'Ese cierre no tiene pendiente la revisión de Addi'}), 404
    if closing.addi_reportado is not None and (get_current_user() or {}).get('role') != 'admin':
        return jsonify({'success': False, 'message': 'Ese valor ya se guardó: solo el administrador lo puede cambiar'}), 403
    closing.addi_reportado = float(value)
    db.session.commit()
    current_app.logger.info(f"[{store}] Venta según Addi del {day}: {value}")
    return jsonify({'success': True, 'date': day.isoformat(), 'addi_reportado': closing.addi_reportado}), 200


@bp.route('/monthly_sales', methods=['GET', 'OPTIONS'])
@token_required
@role_required_any(['admin', 'sales'])
def get_monthly_sales():
    """
    Obtiene las ventas totales del mes actual desde Alegra
    ---
    tags:
      - Ventas
    parameters:
      - in: query
        name: start_date
        type: string
        required: false
        description: Fecha de inicio (YYYY-MM-DD). Si no se proporciona, usa el día 1 del mes actual
      - in: query
        name: end_date
        type: string
        required: false
        description: Fecha de fin (YYYY-MM-DD). Si no se proporciona, usa la fecha actual
    responses:
      200:
        description: Resumen de ventas del mes
        schema:
          type: object
          properties:
            success:
              type: boolean
            date_range:
              type: object
              properties:
                start:
                  type: string
                end:
                  type: string
            total_vendido:
              type: object
              properties:
                label:
                  type: string
                total:
                  type: integer
                formatted:
                  type: string
            cantidad_facturas:
              type: integer
            payment_methods:
              type: object
      500:
        description: Error al consultar Alegra
    """
    # Manejar preflight OPTIONS request
    if request.method == "OPTIONS":
        return "", 204

    try:
        # Obtener fechas desde query params o usar valores por defecto (mes actual)
        colombia_now = get_colombia_now()

        # Si no se proporciona start_date, usar el día 1 del mes actual
        start_date = request.args.get('start_date')
        if not start_date:
            start_date = colombia_now.replace(day=1).strftime('%Y-%m-%d')

        # Si no se proporciona end_date, usar la fecha actual
        end_date = request.args.get('end_date')
        if not end_date:
            end_date = colombia_now.strftime('%Y-%m-%d')

        current_app.logger.info(f"Consultando ventas mensuales desde {start_date} hasta {end_date}")

        # Crear cliente de Alegra
        alegra_client = get_alegra_client()

        # Obtener resumen de ventas mensuales (2025: con la anulación masiva de
        # POS como venta, ver docs/PLAN_RECONSTRUCCION_2025.md)
        from app.services.history_2025 import revive_for_current_store
        # Días cerrados desde la copia propia y el resto desde Alegra (app/services/comparison_sales.py)
        from datetime import datetime
        from app.services.comparison_sales import invoices_in_range
        invoices = revive_for_current_store(invoices_in_range(
            alegra_client, get_current_store(), datetime.strptime(start_date, '%Y-%m-%d').date(),
            datetime.strptime(end_date, '%Y-%m-%d').date(), colombia_now.date()))
        sales_summary = alegra_client.build_sales_summary(invoices, start_date, end_date)

        # Agregar campos de éxito y timestamp
        response = {
            "success": True,
            "server_timestamp": get_colombia_timestamp(),
            "timezone": "America/Bogota",
            **sales_summary
        }

        current_app.logger.info("=" * 80)
        current_app.logger.info("RESUMEN DE VENTAS MENSUALES")
        current_app.logger.info("-" * 80)
        current_app.logger.info(f"Periodo: {start_date} hasta {end_date}")
        current_app.logger.info(f"Total vendido: {sales_summary['total_vendido']['formatted']}")
        current_app.logger.info(f"Cantidad de facturas: {sales_summary['cantidad_facturas']}")
        current_app.logger.info("Detalle por método de pago:")
        for method, data in sales_summary['payment_methods'].items():
            current_app.logger.info(f"  {data['label']}: {data['formatted']}")
        current_app.logger.info("=" * 80)

        return jsonify(response), 200

    except AlegraConnectionError as e:
        current_app.logger.error(f"Error de conexión con Alegra: {str(e)}")
        error_response = {
            "success": False,
            "error": "Error al conectar con Alegra",
            "details": str(e),
            "server_timestamp": get_colombia_timestamp(),
            "timezone": "America/Bogota"
        }
        return jsonify(error_response), 502

    except Exception as e:
        current_app.logger.error(f"Error inesperado: {str(e)}", exc_info=True)
        error_response = {
            "success": False,
            "error": "Error inesperado al procesar la solicitud",
            "details": str(e),
            "server_timestamp": get_colombia_timestamp(),
            "timezone": "America/Bogota"
        }
        return jsonify(error_response), 500


def _real_previous_year(previous_month_total, daily_comparison, month_start, day):
    """
    Cambia la venta del año anterior (mes hasta el día y el día) por la venta
    real de la copia de 2025 si ese periodo está cargado (incluye las POS de
    la anulación masiva). Si no, deja lo que dio Alegra. Nunca falla.
    """
    try:
        from app.services.history_2025 import real_sales_total
        from app.utils.formatters import format_cop
        store = get_current_store()
        real_month = real_sales_total(store, month_start, day)
        if real_month is not None:
            previous_month_total = real_month
        real_day = real_sales_total(store, day, day)
        if real_day is not None:
            current = daily_comparison.get('current', {}).get('total', 0)
            diff = current - real_day
            pct = ((current - real_day) / real_day * 100) if real_day > 0 else (100.0 if current > 0 else 0.0)
            daily_comparison = {
                **daily_comparison,
                'previous_year': {**daily_comparison.get('previous_year', {}), 'total': real_day,
                                  'formatted': format_cop(real_day), 'source': 'reconstruccion_2025'},
                'comparison': {'difference': diff, 'difference_formatted': format_cop(abs(diff)),
                               'percentage_change': round(pct, 2), 'is_growth': diff >= 0,
                               'growth_label': 'crecimiento' if diff >= 0 else 'decrecimiento'},
            }
    except Exception as e:  # la comparación nunca debe caerse por esto
        current_app.logger.warning(f'Venta real 2025 para la comparación: {e}')
    return previous_month_total, daily_comparison


@bp.route('/sales_comparison_yoy', methods=['GET', 'OPTIONS'])
@token_required
@role_required_any(['admin', 'sales'])
def get_sales_comparison_yoy():
    """
    Obtiene comparación de ventas año sobre año (Year over Year)
    Compara ventas del día actual y mes actual con el mismo período del año anterior
    ---
    tags:
      - Ventas
    parameters:
      - in: query
        name: date
        type: string
        required: false
        description: Fecha para comparar (YYYY-MM-DD). Si no se proporciona, usa la fecha actual
    responses:
      200:
        description: Comparación de ventas año sobre año
        schema:
          type: object
          properties:
            success:
              type: boolean
            daily_comparison:
              type: object
              description: Comparación de ventas del día
            monthly_comparison:
              type: object
              description: Comparación de ventas del mes
      500:
        description: Error al consultar Alegra
    """
    # Manejar preflight OPTIONS request
    if request.method == "OPTIONS":
        return "", 204

    try:
        # Obtener fecha desde query params o usar fecha actual
        colombia_now = get_colombia_now()
        date_str = request.args.get('date')
        if not date_str:
            date_str = colombia_now.strftime('%Y-%m-%d')

        current_app.logger.info(f"Consultando comparación año sobre año para: {date_str}")

        # Crear cliente de Alegra
        alegra_client = get_alegra_client()

        # Obtener comparación diaria
        daily_comparison = alegra_client.get_sales_comparison_year_over_year(date_str)

        # Calcular comparación mensual
        from datetime import datetime
        current_dt = datetime.strptime(date_str, '%Y-%m-%d')

        # Mes actual
        start_current_month = current_dt.replace(day=1).strftime('%Y-%m-%d')
        end_current_month = date_str

        # Mismo mes del año anterior
        previous_year_dt = current_dt.replace(year=current_dt.year - 1)
        start_previous_month = previous_year_dt.replace(day=1).strftime('%Y-%m-%d')
        end_previous_month = previous_year_dt.strftime('%Y-%m-%d')

        # Obtener ventas del mes actual
        current_month_sales = alegra_client.get_monthly_sales_summary(
            start_current_month,
            end_current_month
        )

        # Obtener ventas del mismo mes del año anterior
        previous_month_sales = alegra_client.get_monthly_sales_summary(
            start_previous_month,
            end_previous_month
        )

        # Calcular diferencia y porcentaje mensual
        current_month_total = current_month_sales.get('total_vendido', {}).get('total', 0)
        previous_month_total = previous_month_sales.get('total_vendido', {}).get('total', 0)

        # Reconstrucción 2025 (docs/PLAN_RECONSTRUCCION_2025.md): en 2025 Alegra
        # ya no cuenta las POS de la anulación masiva (fueron ventas reales).
        # Si ese periodo está en la copia, se usa la venta real.
        previous_month_total, daily_comparison = _real_previous_year(
            previous_month_total, daily_comparison,
            previous_year_dt.replace(day=1).date(), previous_year_dt.date())
        month_difference = current_month_total - previous_month_total

        if previous_month_total > 0:
            month_percentage_change = ((current_month_total - previous_month_total) / previous_month_total) * 100
        else:
            month_percentage_change = 100.0 if current_month_total > 0 else 0.0

        from app.utils.formatters import format_cop

        monthly_comparison = {
            'current': {
                'period': f"{start_current_month} a {end_current_month}",
                'total': current_month_total,
                'formatted': format_cop(current_month_total),
                'invoices_count': current_month_sales.get('cantidad_facturas', 0)
            },
            'previous_year': {
                'period': f"{start_previous_month} a {end_previous_month}",
                'total': previous_month_total,
                'formatted': format_cop(previous_month_total),
                'invoices_count': previous_month_sales.get('cantidad_facturas', 0)
            },
            'comparison': {
                'difference': month_difference,
                'difference_formatted': format_cop(abs(month_difference)),
                'percentage_change': round(month_percentage_change, 2),
                'is_growth': month_difference >= 0,
                'growth_label': 'crecimiento' if month_difference >= 0 else 'decrecimiento'
            }
        }

        # ========================================
        # CALCULAR METAS (Ventas año anterior + 25%)
        # ========================================
        GROWTH_TARGET_PERCENTAGE = 25  # Meta de crecimiento del 25%

        # Meta Diaria: Ventas del mismo dia del año pasado + 25%
        previous_day_total = daily_comparison.get('previous_year', {}).get('total', 0)
        daily_goal = previous_day_total * (1 + GROWTH_TARGET_PERCENTAGE / 100)
        daily_goal_progress = (daily_comparison.get('current', {}).get('total', 0) / daily_goal * 100) if daily_goal > 0 else 0

        # Meta Mensual: Ventas del mismo mes del año pasado (hasta el mismo dia) + 25%
        monthly_goal = previous_month_total * (1 + GROWTH_TARGET_PERCENTAGE / 100)
        monthly_goal_progress = (current_month_total / monthly_goal * 100) if monthly_goal > 0 else 0

        goals = {
            'growth_target_percentage': GROWTH_TARGET_PERCENTAGE,
            'daily': {
                'base_previous_year': previous_day_total,
                'base_previous_year_formatted': format_cop(previous_day_total),
                'goal': daily_goal,
                'goal_formatted': format_cop(daily_goal),
                'current': daily_comparison.get('current', {}).get('total', 0),
                'current_formatted': daily_comparison.get('current', {}).get('formatted', '$0'),
                'progress_percentage': round(daily_goal_progress, 1),
                'remaining': max(0, daily_goal - daily_comparison.get('current', {}).get('total', 0)),
                'remaining_formatted': format_cop(max(0, daily_goal - daily_comparison.get('current', {}).get('total', 0))),
                'is_achieved': daily_comparison.get('current', {}).get('total', 0) >= daily_goal
            },
            'monthly': {
                'base_previous_year': previous_month_total,
                'base_previous_year_formatted': format_cop(previous_month_total),
                'goal': monthly_goal,
                'goal_formatted': format_cop(monthly_goal),
                'current': current_month_total,
                'current_formatted': format_cop(current_month_total),
                'progress_percentage': round(monthly_goal_progress, 1),
                'remaining': max(0, monthly_goal - current_month_total),
                'remaining_formatted': format_cop(max(0, monthly_goal - current_month_total)),
                'is_achieved': current_month_total >= monthly_goal
            }
        }

        response = {
            "success": True,
            "server_timestamp": get_colombia_timestamp(),
            "timezone": "America/Bogota",
            "daily_comparison": daily_comparison,
            "monthly_comparison": monthly_comparison,
            "goals": goals
        }

        current_app.logger.info("=" * 80)
        current_app.logger.info("COMPARACION ANO SOBRE ANO Y METAS")
        current_app.logger.info("-" * 80)
        current_app.logger.info(f"DIA ACTUAL ({daily_comparison['current']['date']}): {daily_comparison['current']['formatted']}")
        current_app.logger.info(f"MISMO DIA ANO ANTERIOR ({daily_comparison['previous_year']['date']}): {daily_comparison['previous_year']['formatted']}")
        current_app.logger.info(f"CAMBIO DIARIO: {daily_comparison['comparison']['percentage_change']}% ({daily_comparison['comparison']['growth_label']})")
        current_app.logger.info("-" * 80)
        current_app.logger.info(f"MES ACTUAL: {monthly_comparison['current']['formatted']}")
        current_app.logger.info(f"MISMO MES ANO ANTERIOR: {monthly_comparison['previous_year']['formatted']}")
        current_app.logger.info(f"CAMBIO MENSUAL: {monthly_comparison['comparison']['percentage_change']}% ({monthly_comparison['comparison']['growth_label']})")
        current_app.logger.info("-" * 80)
        current_app.logger.info("METAS (+25% sobre ano anterior)")
        current_app.logger.info(f"META DIARIA: {goals['daily']['goal_formatted']} | Progreso: {goals['daily']['progress_percentage']}%")
        current_app.logger.info(f"META MENSUAL: {goals['monthly']['goal_formatted']} | Progreso: {goals['monthly']['progress_percentage']}%")
        current_app.logger.info("=" * 80)

        return jsonify(response), 200

    except AlegraConnectionError as e:
        current_app.logger.error(f"Error de conexión con Alegra: {str(e)}")
        error_response = {
            "success": False,
            "error": "Error al conectar con Alegra",
            "details": str(e),
            "server_timestamp": get_colombia_timestamp(),
            "timezone": "America/Bogota"
        }
        return jsonify(error_response), 502

    except Exception as e:
        current_app.logger.error(f"Error inesperado: {str(e)}", exc_info=True)
        error_response = {
            "success": False,
            "error": "Error inesperado al procesar la solicitud",
            "details": str(e),
            "server_timestamp": get_colombia_timestamp(),
            "timezone": "America/Bogota"
        }
        return jsonify(error_response), 500


@bp.route('/preconsulta', methods=['GET', 'OPTIONS'])
@token_required
@role_required_any(['admin', 'sales'])
def preconsulta_alegra():
    """
    Realiza una preconsulta a Alegra para obtener resumen de ventas del día
    antes de hacer el cierre de caja.

    Query Parameters:
        - date (str, required): Fecha en formato YYYY-MM-DD

    Returns:
        JSON con:
        - factura_inicial: Número de la primera factura del día
        - factura_final: Número de la última factura del día
        - totales por método de pago (efectivo, tarjeta crédito, débito, transferencia;
          transferencia.detalle = cuánto entró a cada cuenta: QR, Nequi, Addi...)
        - total de ventas
    """
    # Manejar preflight CORS
    if request.method == 'OPTIONS':
        return '', 204

    try:
        # Obtener fecha del parámetro
        date_str = request.args.get('date')

        if not date_str:
            return jsonify({
                'success': False,
                'error': 'El parámetro "date" es requerido'
            }), 400

        # Validar formato de fecha
        try:
            from datetime import datetime
            datetime.strptime(date_str, '%Y-%m-%d')
        except ValueError:
            return jsonify({
                'success': False,
                'error': 'Formato de fecha inválido. Use YYYY-MM-DD'
            }), 400

        # Validar que no sea fecha futura
        colombia_now = get_colombia_now()
        request_date = parse_colombia_date(date_str)
        if request_date.date() > colombia_now.date():
            return jsonify({
                'success': False,
                'error': 'No se puede consultar una fecha futura'
            }), 400

        current_app.logger.info("=" * 80)
        current_app.logger.info(f"PRECONSULTA ALEGRA para fecha: {date_str}")
        current_app.logger.info("=" * 80)

        # Verificar configuración (cuenta de Alegra de la tienda activa)
        if not all(get_alegra_credentials(get_current_store())):
            return jsonify({
                'success': False,
                'error': 'Configuración de Alegra incompleta'
            }), 500

        # Crear cliente de Alegra y obtener facturas
        client = get_alegra_client()

        # Obtener todas las facturas del día
        invoices = client.get_invoices_by_date(date_str)

        if not invoices:
            return jsonify({
                'success': True,
                'message': 'No hay facturas para esta fecha',
                'date': date_str,
                'factura_inicial': None,
                'factura_final': None,
                'cantidad_facturas': 0,
                'totales': {
                    'efectivo': {'total': 0, 'formatted': '$0'},
                    'tarjeta_credito': {'total': 0, 'formatted': '$0'},
                    'tarjeta_debito': {'total': 0, 'formatted': '$0'},
                    'transferencia': {'total': 0, 'formatted': '$0'}
                },
                'total_ventas': {'total': 0, 'formatted': '$0'},
                'server_timestamp': get_colombia_timestamp()
            }), 200

        # Procesar facturas para obtener totales
        process_result = client.process_invoices(invoices)
        totals = process_result['totals']
        voided_info = process_result['voided_info']

        # Filtrar facturas activas (no anuladas) para obtener números de factura
        from app.utils.formatters import filter_voided_invoices, format_cop
        import re
        filter_result = filter_voided_invoices(invoices)
        active_invoices = filter_result['active_invoices']

        # Separar facturas por tipo: electrónica (con letras) y principal (solo números)
        facturas_electronicas = []
        facturas_principales = []

        for inv in active_invoices:
            number = inv.get('numberTemplate', {}).get('fullNumber') or inv.get('number') or inv.get('id')
            if number:
                number_str = str(number)
                # Si tiene letras, es facturación electrónica
                if re.search(r'[a-zA-Z]', number_str):
                    facturas_electronicas.append(number_str)
                else:
                    # Solo números, es facturación principal
                    facturas_principales.append(number_str)

        # Ordenar facturas electrónicas
        facturas_electronicas_sorted = sorted(facturas_electronicas)
        factura_electronica_inicial = facturas_electronicas_sorted[0] if facturas_electronicas_sorted else None
        factura_electronica_final = facturas_electronicas_sorted[-1] if facturas_electronicas_sorted else None

        # Ordenar facturas principales (numéricamente)
        facturas_principales_sorted = sorted(facturas_principales, key=lambda x: int(x) if x.isdigit() else 0)
        factura_principal_inicial = facturas_principales_sorted[0] if facturas_principales_sorted else None
        factura_principal_final = facturas_principales_sorted[-1] if facturas_principales_sorted else None

        # Transferencias por cuenta (QR, Nequi, Addi...): sale de los recibos de Alegra
        from app.services.payment_facts import transfer_breakdown
        detalle_transferencia = [
            {**d, 'formatted': format_cop(d['total'])} for d in transfer_breakdown(active_invoices)
        ]

        # Para avisar cuando una venta de Addi quedó en otra cuenta (addi_check.py):
        # si no se puede armar, el cierre sigue sin esa pregunta.
        from app.services.addi_check import invoice_payments, store_uses_addi
        try:
            pagos_facturas = invoice_payments(active_invoices)
            revisar_addi = any(p['key'] == 'addi' for p in pagos_facturas) or store_uses_addi(get_current_store())
        except Exception as e:
            db.session.rollback()
            current_app.logger.error(f"Preconsulta sin la revisión de Addi: {e}", exc_info=True)
            pagos_facturas, revisar_addi = [], False

        # Calcular total de ventas
        total_ventas = sum(totals.values())

        response = {
            'success': True,
            'date': date_str,
            'revisar_addi': revisar_addi,
            'pagos_facturas': pagos_facturas,
            'facturacion_electronica': {
                'factura_inicial': factura_electronica_inicial,
                'factura_final': factura_electronica_final,
                'cantidad': len(facturas_electronicas)
            },
            'facturacion_principal': {
                'factura_inicial': factura_principal_inicial,
                'factura_final': factura_principal_final,
                'cantidad': len(facturas_principales)
            },
            'cantidad_facturas': len(active_invoices),
            'facturas_anuladas': voided_info.get('voided_count', 0),
            'totales': {
                'efectivo': {
                    'total': int(totals.get('cash', 0)),
                    'formatted': format_cop(totals.get('cash', 0))
                },
                'tarjeta_credito': {
                    'total': int(totals.get('credit-card', 0)),
                    'formatted': format_cop(totals.get('credit-card', 0))
                },
                'tarjeta_debito': {
                    'total': int(totals.get('debit-card', 0)),
                    'formatted': format_cop(totals.get('debit-card', 0))
                },
                'transferencia': {
                    'total': int(totals.get('transfer', 0)),
                    'formatted': format_cop(totals.get('transfer', 0)),
                    'detalle': detalle_transferencia
                }
            },
            'total_ventas': {
                'total': int(total_ventas),
                'formatted': format_cop(total_ventas)
            },
            'server_timestamp': get_colombia_timestamp(),
            'timezone': 'America/Bogota'
        }

        # Si hay facturas anuladas, incluir el detalle
        if voided_info.get('voided_count', 0) > 0:
            response['detalle_anuladas'] = {
                'cantidad': voided_info.get('voided_count', 0),
                'total_anulado': voided_info.get('total_voided_amount', 0),
                'total_anulado_formatted': voided_info.get('total_voided_amount_formatted', '$0')
            }

        current_app.logger.info(f"Preconsulta exitosa: {len(active_invoices)} facturas activas")
        current_app.logger.info(f"Facturación Electrónica: {factura_electronica_inicial} - {factura_electronica_final} ({len(facturas_electronicas)} facturas)")
        current_app.logger.info(f"Facturación Principal: {factura_principal_inicial} - {factura_principal_final} ({len(facturas_principales)} facturas)")
        current_app.logger.info(f"Total ventas: {format_cop(total_ventas)}")

        return jsonify(response), 200

    except AlegraConnectionError as e:
        current_app.logger.error(f"Error de conexión con Alegra: {str(e)}")
        return jsonify({
            'success': False,
            'error': 'Error al conectar con Alegra',
            'details': str(e),
            'server_timestamp': get_colombia_timestamp()
        }), 502

    except Exception as e:
        current_app.logger.error(f"Error inesperado en preconsulta: {str(e)}", exc_info=True)
        return jsonify({
            'success': False,
            'error': 'Error inesperado al procesar la preconsulta',
            'details': str(e),
            'server_timestamp': get_colombia_timestamp()
        }), 500


@bp.route('/cash_closing/parse-excel', methods=['POST', 'OPTIONS'])
@token_required
@role_required_any(['admin', 'sales'])
def parse_closing_excel_route():
    """
    Lee el Excel del cierre de las vendedoras y devuelve los valores para
    LLENAR el formulario (conteo, excedentes, gastos, préstamos, transferencias
    y tarjetas) con avisos. No guarda el archivo ni envía el cierre.
    Fase 2 de docs/PLAN_EXCEDENTES_Y_CARGA_EXCEL.md.

    multipart/form-data: file (.xlsx / .xlsm), date (YYYY-MM-DD, opcional:
    fecha del cierre, para avisar si el Excel es de otro día).
    """
    if request.method == 'OPTIONS':
        return '', 204

    from app.services.closing_excel import parse_closing_excel, MAX_FILE_BYTES

    upload = request.files.get('file')
    if not upload or not upload.filename:
        return jsonify({'success': False, 'error': 'No se envió ningún archivo.'}), 400
    if not upload.filename.lower().endswith(('.xlsx', '.xlsm')):
        return jsonify({'success': False, 'error': 'El archivo debe ser Excel .xlsx (si es .xls, ábrelo y guárdalo como .xlsx).'}), 400

    expected = None
    date_str = request.form.get('date')
    if date_str:
        try:
            expected = datetime.strptime(date_str, '%Y-%m-%d').date()
        except ValueError:
            return jsonify({'success': False, 'error': 'Fecha inválida. Use YYYY-MM-DD'}), 400

    # Se lee en memoria con tope de tamaño; el archivo nunca se escribe a disco
    content = upload.stream.read(MAX_FILE_BYTES + 1)
    try:
        data = parse_closing_excel(content, upload.filename, expected)
    except ValidationError as e:
        return jsonify({'success': False, 'error': e.message}), 400
    except Exception as e:
        current_app.logger.error(f"Error leyendo el Excel del cierre: {e}", exc_info=True)
        return jsonify({'success': False, 'error': 'No se pudo leer el Excel del cierre.'}), 400

    current_app.logger.info(
        f"Excel de cierre leído ({upload.filename}, tienda={get_current_store()}): "
        f"fecha={data['date']}, caja={data['excel_totals']['total_caja']}, avisos={len(data['warnings'])}"
    )
    return jsonify({'success': True, **data}), 200

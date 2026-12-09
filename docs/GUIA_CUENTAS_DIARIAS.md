# Guía: cómo subir y usar las Cuentas diarias

Guía paso a paso para el administrador (sin términos técnicos). Se va actualizando con cada fase. Detalle técnico: `PLAN_CUENTAS_DIARIAS.md`.

---

## Parte 1. Subir los cambios (se hace una sola vez cada vez que hay cambios nuevos)

Los cambios ya están guardados en tu computador ("commit"). Falta **subirlos a GitHub** ("push") y **actualizar el servidor** (Render). Vercel (la página) se actualiza sola al subir.

1. **Cámbiate a una red sin bloqueos** (no la de la entidad): datos del celular o la red de tu casa.
2. Abre una terminal en VS Code (menú *Terminal → New Terminal*) y pega, una línea a la vez:
   ```
   cd C:\Users\JJBarajas\Pictures\CIERRE_KOAJ\Cierre-Caja-Puerto-Carreno-Backend
   git push
   cd C:\Users\JJBarajas\Pictures\CIERRE_KOAJ\Cierre-Caja-Puerto-Carreno-Frontend
   git push
   ```
   Si al final de cada `git push` sale algo como `main -> main`, quedó subido.
3. **Render (el servidor):** entra a render.com → servicio `cierre-caja-api` → botón **Manual Deploy → Deploy latest commit**. Espera a que diga *Live* (unos minutos). Las tablas nuevas se crean solas.
4. Abre la plataforma y recarga la página (Ctrl + F5).

---

## Parte 2. Primer uso (una sola vez)

### 2.1 Cuentas → Gastos
1. Entra a **Gestión → Cuentas → Gastos**.
2. Toca **"Cargar los gastos fijos del Excel"**. Aparecen arriendo, sueldos, internet, cuotas, ganancias… Revisa los valores y cámbialos con **"Ficha"** si no son los de ahora.
3. Registra los gastos de octubre que ya hiciste (ver la tabla de abajo). **Importante:** primero mira en **Cuentas → Resumen → Movimientos** si esos gastos de QR ya están como "Ajuste manual" (los anotaste a mano). Si están, regístralos con **"No mover cuentas"** para no restarlos dos veces.

| Gasto | Valor | Mes al que corresponde | Categoría | ¿De dónde sale la plata? |
|---|---|---|---|---|
| Arriendo parte de septiembre (1-oct) | Efectivo 426.000 | Septiembre | Gasto operativo | De la caja del día |
| Borrador, toallas, escoba… (2-oct) | Efectivo 53.200 | Octubre | Gasto operativo | De la caja del día |
| Herrajería Carreño, una parte (3-oct) | QR 308.828 (quita el ✓ de "cobrar" 4x1000) | Octubre | Inversión | No mover cuentas |
| Cuota Scotiabank (5-oct) | QR 1.500.000 | Septiembre | Cuota de crédito | No mover cuentas |
| Internet (5-oct) | QR 266.000 | Septiembre | Gasto operativo | No mover cuentas |
| YouTube (5-oct) | QR 48.000 | Septiembre | Gasto operativo | No mover cuentas |

### 2.2 Cuentas → Mes
1. Entra a **Gestión → Cuentas → Mes**.
2. Toca **"Traer ventas de Alegra"**. La primera vez trae todo desde el 1 de octubre (puede tardar un minuto). Después se carga sola cada noche a las 10 pm.
3. Revisa que la tabla de ventas diarias cuadre con tu Excel (el 5 de octubre ya se comprobó que cuadra al peso).

### 2.3 Cuentas → Año (resumen mensual y anual)
1. Entra a **Gestión → Cuentas → Año** y toca **"Traer inventario de Alegra"** (trae el inventario al cierre de agosto, septiembre y el de hoy; después se actualiza solo cada noche).
2. **Comprueba el inventario:** toca "Ver enero a agosto" y, en julio, toca **"Traer"**. Si sale **$174.013.437** (lo mismo de tu Excel), Alegra da el inventario igual que tú y la columna "G. real + inventario" sirve. Si sale distinto, avísame.
3. **Llena septiembre a mano** (sus gastos están en el Excel, no en la plataforma): en la fila de septiembre toca el lápiz ✎ y escribe (con la nota "Excel"):

| Dato | Valor | De dónde sale |
|---|---|---|
| Gastos operativos | **8.201.857** | $5.954.601 de la hoja de septiembre del Excel (arriendo, sueldos, aseo, Alegra, fletes de ropa, 4x1000…) + $2.247.256 de los gastos de septiembre que pagaste en octubre (arriendo parte, Scotiabank, internet, YouTube). |
| Préstamos | **15.008.881** | Lo que Carreño pagó por Primavera ($14.646.881: herrajería, arriendo de Primavera, fletes y envíos, Julieth, locales, gasolina) + préstamos a Mónica ($362.000). |
| Inversiones | **6.956.337** | Cámaras, computador, impresora POS, herrajería de Carreño, ganchos/silla/pistola. |
| Retiros de socios | **200.800** | Ganancia de Jhonatan enviada a Sindy. |
| Recompras | revisar | El Excel dice **$12.709.593**. Si la plataforma muestra otro valor en septiembre, escribe el del Excel. |

> Esta clasificación la hice leyendo cada gasto de la hoja de septiembre. Si ves alguno distinto (por ejemplo, el envío a la hermana de Julieth no era de Primavera), cambia el valor.

---

## Parte 3. El día a día

**Cada vez que salga plata que no sea una recompra** (sueldo, arriendo, aseo, un préstamo, una ganancia de un socio, algo para Primavera):
1. **Cuentas → Gastos → "Registrar gasto"** (o **"Registrar pago"** al lado del gasto fijo, que ya llena el formulario).
2. Llena: concepto, valor en el medio por el que salió (efectivo, QR, Nequi…), categoría.
   - **Categoría:** la lista tiene arriendo, internet, luz, sueldos, ganancias de cada socio, aseo, moto carro, flete, etc. Debajo dice en qué grupo suma (gasto operativo, flete, retiro de socio…), que es lo que usan Mes y Año. Si no está, elige **"Otra…"** y escribe qué es.
   - **4x1000:** escribe el valor **sin** el 4x1000 (ej. internet 266.000); el sistema lo calcula aparte (1.064) para lo que no es efectivo. Si el banco no lo cobró, quita "cobrar".
3. **¿De dónde sale la plata?**
   - **De las cuentas:** la plata salió de una cuenta (QR, Nequi, banco, o el efectivo que ya estaba guardado). El sistema la resta de Resumen.
   - **De la caja del día:** las empleadas la sacaron de la caja ese día, antes de hacer el cierre (sueldo que se pagan ellas, aseo, arriendo pagado de la caja). **No** se vuelve a restar, porque el cierre ya la descontó.
   - **No mover cuentas:** solo para dejarlo anotado (algo viejo o que ya se restó a mano).
4. **Mes al que corresponde:** si pagas en octubre algo de septiembre (internet, cuota), elige septiembre. Sirve para saber la ganancia real de cada mes.
   - **Valores estimados (luz, agua…):** si anotas un valor estimado y después llega el recibo con otro valor, **no anotes otro pago**: corrige ese mismo con el **lápiz** (en la tabla de movimientos de su mes, o el lápiz al lado del gasto fijo pagado). Las cuentas se ajustan solo por la diferencia (ej. estimado 360.000, recibo 317.000: vuelven 43.000 al efectivo). Si tocas "Registrar pago" el mes siguiente, el formulario te muestra lo que se anotó el mes anterior y un botón para corregir ese pago.
   - En la tabla de gastos fijos: **lápiz** = corregir el pago anotado; **Ficha** = nombre, valor de referencia y día de pago para los próximos meses (no toca la plata); **Registrar pago** = anotar un pago nuevo.
5. Si es un **préstamo a una empleada**, elige "Préstamo a empleada" y su nombre: queda solo en Empleadas → Préstamos. Si te lo devuelve, usa **"Registrar entrada" → "Devolución de préstamo"**.
7. **Notas:** en Resumen cada tarjeta tiene una nota (se guarda al salir del campo) y arriba está la tarjeta **NOTAS IMPORTANTES** para lo urgente. Solo las ve el administrador.
6. Si es algo que **Carreño paga por Primavera**, elige "Préstamo a otra tienda" → Primavera. Abajo verás cuánto te debe Primavera. Cuando te devuelva, **"Registrar entrada" → "Devolución de otra tienda"**.
7. **Cuota de un préstamo de la tienda (don Miguel BBVA en Primavera, mamá de Angie en Carreño):** en **Cuentas → Resumen**, tarjeta **"Lo que debe la tienda"** → **"ver detalle"** → **"Registrar pago"**. Escoge a qué préstamo va (don Miguel tiene 3: se registra uno por cada préstamo; la cuota de $2.033.233 es la suma de los 3), el valor, **de dónde salió** (QR, efectivo, Nequi…) y una nota. Queda un solo gasto "Cuota de crédito" que baja esa cuenta y la deuda. Parte de la cuota es interés y, si el préstamo tiene seguro, otra parte es seguro: por eso la deuda baja menos que lo pagado (el detalle lo muestra pago por pago, con columnas Interés y Seguro). El seguro se escribe al editar el préstamo ("Seguro al mes"); la cuota incluye el seguro. Si se registró mal, se corrige en Cuentas → Gastos.
   - Debajo de la tarjeta está el recuadro **Anotaciones**: texto libre para ir escribiendo lo que se paga y acordarse (toca **"Guardar anotaciones"**). Solo es un recordatorio: **no baja la deuda ni las cuentas**.

**Cada noche, al hacer el cierre de caja (8 pm):**
- Si las vendedoras ya llenaron el **Excel del cierre** (Formato Cierre Caja), no tienen que volver a escribir todo: en **Cierre diario de caja**, elige la fecha, toca **"Realizar Preconsulta"** y en el paso 2 toca **"Subir Excel del cierre"**. Se llenan solos el conteo de monedas y billetes, los excedentes, los gastos y préstamos (con su nota), las transferencias y las tarjetas. El archivo **no se guarda**.
- Lee los avisos amarillos si salen (ej. "el Excel es de otro día", "el efectivo de Alegra del Excel no es igual al de hoy", "el excedente de transferencias se puso como QR"), revisa los valores y toca **"Realizar Cierre"** como siempre.

**Cada noche, después del cierre de caja:**
- En **Gestión de cuentas** toca **"Sincronizar ahora"** (o espera el automático: 10 pm y 5 am; si ninguno corrió, desde las 6 am la plataforma lo pasa sola apenas alguien entra, y también trae las ventas de Alegra y las alertas del día anterior, sin que nadie tenga que esperar). **Solo pasa a las cuentas un cierre que salió "Cierre exitoso".** Si un cierre salió con diferencia, junto al botón aparece **"Sin Cierre exitoso: (fecha)"** y ese día no se suma: la vendedora corrige los valores en Cierre diario de caja y lo vuelve a enviar; cuando salga exitoso, se sincroniza normal.
- Los **excedentes** del cierre (plata que entró pero no es venta: la diferencia de un cambio de prenda o de una tarjeta regalo, las vueltas que deja un cliente) entran a la cuenta del medio por el que llegaron (efectivo, QR, Nequi…), **aparte de las ventas**. Así el saldo cuadra con el banco y las ventas, metas e incentivos no cambian.

**Cada semana (o cuando quieras revisar):**
1. **Cuentas → Mes.** Ahí ves todo como en el Excel: ventas por día y medio de pago (con "venta mala / bajita / buena / alta"), cuánta plata hay en cada cuenta y cuánta está **por llegar** del datáfono y Addi (con la fecha en que llega).
   - **Si en Alegra quedó un medio equivocado** (ej. se pasó por datáfono, la tarjeta no tenía plata y al final pagó en efectivo): en la fila del día toca el **lápiz ✎** (en el celular: abre el día y toca "Corregir medio de pago"), elige **De** (el medio que quedó mal), **A** (el correcto) y el **valor**, y Guardar. El total del día no cambia y Alegra no se toca; la corrección se ve abajo de la tabla ("Correcciones a mano del mes") y se puede quitar con el basurero. También corrige las comisiones, la plata por llegar y la pestaña Año. Con el mes cerrado hay que reabrirlo para corregir.
   - **¿Cuánto falta que consigne Addi (o el datáfono)?** En el cuadro **"Por llegar"** toca **Addi** (o **Datáfono**): sale una ventana con lo vendido, la comisión, lo que te llega y una fila por venta con el día en que llega, también las de meses pasados. Cada fila de Addi debe coincidir con un "Pendiente de pago" del Reporte de pagos de Addi; si una no aparece allá, seguramente se pasó por datáfono (corrígela con el lápiz ✎).
2. En cada cuenta escribe el **"Saldo real"** que ves en el banco (o lo que hay en efectivo) y toca **Guardar**. Si dice **"Cuadra"**, todo bien; si sale una **diferencia**, falta registrar algo (un gasto, una recompra, una comisión).

**Cuando suben facturas de recompra a Alegra:** en **Cuentas → Recompras**, recuadro **"Facturas de recompra por pagar"**, toca **"Revisar facturas por pagar"**. Sale cada factura con sus prendas y su valor, y el total de todas: esas prendas son las que deben llegar a la tienda (toca una factura para ver sus prendas). Si ya sabes cuántas contó la tienda, escríbelo (avisa si faltan o sobran). Toca **"Pagar … facturas en Alegra"** y confirma: se paga cada factura desde EFECTIVO (en Primavera, desde "Efectivo POS - Terminal Terminal 1") y quedan en $0 en Cuentas por pagar. Abajo queda el **Registro de pagos**; con el lápiz ✎ anotas después lo que contó la tienda. Esto no cambia las cuentas ni el saldo de Jhonatan.

**Para ver cómo va el año:** **Cuentas → Año**. Por cada mes: ventas, recompras, gastos, ganancia bruta / neta / real con su %, inventario y cuánto subió o bajó; abajo, ventas por medio de pago y la plata que salió sin ser gasto (inversiones, préstamos, retiros) y lo que tiene Jhonatan. Si un dato está mal, toca el lápiz ✎ del mes y escríbelo a mano (queda marcado con ✎ y se puede volver al calculado).

**A fin de mes:**
1. En **Cuentas → Mes**, toca **"Registrar en Gastos"** en el cuadro de comisiones: queda como gasto lo que cobran el datáfono (3,8 %) y Addi (7,735 %). Si ADDI + DATÁFONO ya es "plata real del banco" (ver abajo), no se resta otra vez de la cuenta porque los pagos llegan sin comisión; solo queda en Gastos para ver cuánto se pagó.
2. Revisa los gastos fijos del mes en **Gastos**: ninguno debe quedar "Vencido" sin pagar.
3. Escribe los saldos reales, que todo diga "Cuadra" y toca **"Cerrar el mes"** (con una nota si quieres). Si después cambias algo de ese mes, la plataforma te avisa; puedes **Reabrir** y volver a cerrar.

---

## Metas, incentivos y regla 70/30

- **Estadísticas → Metas**, abajo, cuadro **"Metas de la tienda e incentivos"**:
  - **"Configurar metas"**: el % que crece la meta sobre el mismo mes del año anterior (la plataforma venía con 15 %; tu Excel usaba 25 %) y cuánto más es la META 2 (tu Excel: $300.000).
  - La primera vez toca **"Cargar los del Excel"** (Incentivo 1: $300.000 si se pasa la META 1; Incentivo 2: $150.000 si se pasa la META 2). Puedes agregar, editar o borrar incentivos.
  - Si cada empleada tiene un incentivo distinto (ej. Mónica $250.000 y Rita $150.000), crea **uno por persona** y elige la **Empleada**: al pagarlo queda también en Empleadas → Pagos de esa persona.
  - Cuando un incentivo dice **"Alcanzado"**, toca **"Registrar pago"**, elige por dónde se pagó y de dónde sale la plata: queda como gasto en Cuentas → Gastos. Se registra una sola vez por mes.
- **Gestión → Cuentas → Año**, tabla **"Regla 70/30"**: por mes, cuánto debía ir a recompras (70 % de la venta) contra lo que se recompró, y la utilidad esperada (30 %) contra la ganancia real. "Configurar" cambia el % y el margen.
- **Comparativo de tiendas**: ahora muestra los gastos operativos, las inversiones/préstamos/retiros y la ganancia real de cada tienda.

---

## Reconstrucción de 2025 (anulación masiva de facturas POS)

Las facturas POS de 2025 se anularon todas juntas por impuestos (oct-2026). Fueron ventas reales y sus prendas volvieron al inventario de Alegra. Para arreglarlo:

1. Entra a **Estadísticas → Reconstrucción 2025** y toca **"Traer todo 2025"**. Va de a 31 días (unos 2 minutos cada tanda; son unas 12). No cierres la página mientras trae; si la cierras, vuelve a tocar el botón y sigue donde iba.
2. Todas las POS anuladas de 2025 cuentan como venta. En **"2. Revisar las anulaciones"** salen las que tienen otra factura igual poco después (casi siempre otra clienta comprando lo mismo). Solo si sabes que alguna **sí** se anuló de verdad (una devolución, un error), toca **"Sí se anuló de verdad"**. También puedes marcar cualquier factura por su número.
3. En **"Inventario antes de la anulación masiva"** toca **Calcular**: te dice cuánto vale hoy el inventario en Alegra, cuánto hay que retirar y cuánto quedaría (debería quedar cerca de los $160-175 millones que recuerdas).
4. Toca **"Descargar Excel"** y revísalo con tu contador. Las prendas marcadas en "Revisar" hay que contarlas en físico.
5. Cuando el contador lo apruebe, ve al **paso 4** de la misma página: marca **"Mi contador revisó y aprobó el Excel"**, escribe **AJUSTAR** y toca **"Crear ajuste"**. La plataforma crea en Alegra el ajuste de salida (en la bodega Principal, de a 200 prendas por ajuste) y te muestra los números de ajuste. Se hace una sola vez; si algo falla a mitad, vuelve a tocar el botón y sigue con lo que faltaba sin repetir. Hazlo justo después de calcular (si se vende algo entre medio, te pedirá volver a calcular).

Mientras tanto, **Metas** y la **comparación con el año anterior** del cierre de caja ya usan la venta real de 2025 en los meses que estén cargados.

---

## Respaldo de facturas (antes de una anulación masiva)

La plataforma guarda su propia copia de **todas** las facturas desde el 1 de enero de 2026 (cada noche a las 10 pm). Esta es la sección para protegerla si algún día se van a anular facturas en Alegra de forma masiva, como pasó con las de 2025.

**Dónde:** Estadísticas → **Respaldo de facturas**.

- **Ver qué hay guardado:** días guardados, facturas, ventas vigentes y prendas, hasta el día que elijas.
- **Descargar respaldo en Excel:** elige el año y descarga. Guárdalo fuera de la plataforma (por ejemplo, en OneDrive).

**Unos días antes de la anulación masiva:**

1. Arriba, en **"Hasta el día"**, elige hasta qué fecha proteger (por ejemplo, el 31 de diciembre).
2. Toca **"Repasar todo hasta esa fecha"** y deja la página abierta. Vuelve a traer cada día de Alegra una vez, para que queden también las anulaciones reales que se hicieron días después. Si cierras la página, sigue sola cada noche (31 días por noche).
3. Cuando diga que no falta ningún día, escribe **CONGELAR** y toca **Congelar**.

**Después de congelar:**
- Lo que Alegra muestre anulado de esos días **sigue contando como venta** en toda la plataforma: Totales, Documentos, Analytics, Productos, Clientes, Prendas, Metas, Comparativo y Cuentas.
- Las facturas que ya estaban anuladas antes, las anulaciones de verdad, siguen anuladas.
- No se puede deshacer; solo se puede extender a una fecha posterior.

## Recordatorios

Al entrar a la plataforma como administrador, puede salir una ventana con un **Recordatorio**. Trae los pasos y un botón que te lleva al lugar exacto.

| Cuándo | Qué te recuerda |
|---|---|
| Del 1 de diciembre hasta que congeles (o hasta junio) | Proteger las ventas del año antes de la anulación masiva (Respaldo de facturas → Repasar → Congelar) |
| Del 1 al 10 de cada mes | Cerrar el mes anterior en Cuentas → Mes (comisiones, saldos reales, Cerrar el mes). Se quita sola al cerrarlo |
| Del 1 al 10 de cada mes | Descargar el respaldo de facturas en Excel y guardarlo en OneDrive |

- **"Recordarme mañana"** la pospone un día.
- **"Ya lo hice"** la quita hasta el próximo periodo.
- Si cierras la ventana con la X, vuelve a salir la próxima vez que entres.

## Preguntas frecuentes

- **¿Dónde veo los excedentes?** En **Cuentas → Mes**, cada cuenta muestra "Ventas (cierres)" (solo ventas), "Excedentes" y "Ventas + excedentes" (el total que entró). En **Cuentas → Año** hay una columna "Excedentes" al lado de Ventas. No suman a la ganancia ni a las ventas.
- **Un cierre no se sincroniza, ¿qué hago?** Salió con diferencia (no fue "Cierre exitoso"). Corrige en Cierre diario de caja (conteo, transferencias, excedentes, gastos) y envíalo otra vez con la misma fecha. Los excedentes de transferencias de cierres anteriores al 8-oct-2026 no se guardaron: si hace falta, usa Ajuste manual.
- **¿Lo que sobra de un mes pasa al siguiente?** Sí, solo. El "saldo inicial" de cada cuenta es lo que quedó el mes anterior. Ya no hace falta anotar recompras en el mes anterior como hacías en el Excel.
- **¿Me equivoqué en un gasto?** Edítalo o bórralo con el lápiz / la caneca en Gastos: el saldo de las cuentas se corrige solo.
- **¿Por qué la venta del mes de Alegra no es igual a "Ventas (cierres)" en una cuenta?** La tabla de ventas viene de Alegra (lo vendido); "Ventas (cierres)" es lo que se abonó a cada cuenta con el cierre de caja (el efectivo ya viene sin lo que se sacó de la caja ese día). Los excedentes van aparte, en su columna.
- **Bold:** sus ventas salen en la tabla y la plata llega a ADDI + DATÁFONO (como dijiste, "por el momento"). Desde el 15-oct-2026 se maneja igual que el datáfono: llega el siguiente día hábil, menos 3,8 %, y en Resumen se suma dentro de la casilla Datáfono. Si Bold cobra otra comisión, avisa para ajustarla.

## ADDI + DATÁFONO = plata real del banco (desde el 14-oct-2026)

Antes, la tarjeta ADDI + DATÁFONO sumaba todo lo vendido por datáfono y Addi el mismo día de la venta, aunque Addi pagara un mes después. Así parecía que había más plata disponible para recompras.

**Cómo arrancar (una sola vez por tienda):** en **Cuentas → Resumen**, en la tarjeta ADDI + DATÁFONO, escribe lo que hay **hoy en el banco** y toca **"Igualar al banco"**. La cuenta queda en ese valor.

**Desde el día siguiente:**
- El cierre de caja ya no suma a esa cuenta lo vendido por datáfono ni por Addi.
- Cada venta entra **sola el día en que llega al banco, ya sin comisión**: datáfono el siguiente día hábil (lo del viernes llega el lunes, o el martes si el lunes es festivo), menos 3,8 %; Addi a los 30 días (o el siguiente día hábil), menos 7,735 %. Entra al saldo a las **6:30 pm hora Colombia** del día que llega (el banco la recibe hacia las 6 pm); antes de esa hora sigue en "Por llegar". En Cuentas → Mes sale en la columna **"Llegadas tarjetas"**.
- La tarjeta muestra el **saldo disponible** (lo que ya llegó), aparte **"Por llegar (no está en el saldo)"** con Datáfono y Addi (tócalos para ver el detalle) y el **total entre las dos**.
- Si corriges a mano el saldo (por ejemplo después de ver el banco) con "Ajuste manual", lo que falta por llegar de Addi no cambia.
- Si una venta se corrige con el lápiz ✎ (ej. era efectivo), lo que había entrado por ella se quita solo.
- **¿Qué es cada ganancia?** Bruta = ventas − recompras. Neta = ventas − gastos (como tu Excel). Real = ventas − recompras − gastos. "G. real + inventario" suma lo que subió el inventario: si subió, esa plata está en la tienda en ropa.

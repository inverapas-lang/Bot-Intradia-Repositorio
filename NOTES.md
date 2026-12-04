# Notas del proyecto — Bot Intradía IBKR

> Este documento existe para que cualquiera (tú, o una conversación nueva conmigo) pueda
> retomar el proyecto rápidamente sin depender del historial de chat. Si vuelves después de
> mucho tiempo, empieza por aquí. El código y los commits son la fuente de verdad; esto es
> el resumen legible.

**Repo:** `inverapas-lang/Bot-Intradia-Repositorio`
**Rama de trabajo:** `claude/bot-development-steps-tr4a6x`
**PR:** #1 (abierto, sin fusionar a `main` a fecha de este documento)
**Archivo principal:** `bot_completo.py`
**Tests:** `tests/test_bot_completo.py` (sin pytest, se ejecuta con `python3 tests/test_bot_completo.py`; no requiere IBKR, usa dobles de prueba)

## Qué es esto

Bot de trading intradía sobre Interactive Brokers (vía `ib_async`), con señales basadas en
MACD multi-temporalidad. Corre en bucle continuo, revisando ventas y compras cada ciclo.
**Envía órdenes reales** a IBKR (aunque sea sobre cuenta paper) — no es una simulación.

**Desde agosto 2026 hay un bot hermano, `bot_alpaca.py`** (sobre Alpaca, solo mercado US,
comisión 0€, pensado para correr EN PARALELO a este). Ver `ALPACA_NOTES.md` para su estado —
estas notas (`NOTES.md`) siguen siendo solo sobre el bot de IBKR.

Se ejecuta localmente en el ordenador del usuario (Windows, `C:\Users\javie\Broker`), con
IB Gateway/TWS corriendo en la misma máquina. Yo (Claude) no tengo acceso directo a esa
ejecución; el usuario pega los logs del CMD y yo los reviso y edito el código en este repo.

## Capital real objetivo

**~300€**, aunque el bot se ha estado probando contra una cuenta **paper de IBKR con saldo
por defecto (~$1M)**. Esto es importante: con 300€ reales, el 15% de exposición máxima por
valor son solo ~45€, lo que probablemente deja **HK y KR casi inactivos** (los lotes mínimos
de muchas acciones de esos mercados cuestan más que eso). Quedó como pregunta abierta si
desactivar HK/KR para la cuenta real — **no decidido todavía**.

## Mercados y horarios

- **US** (NYSE/Nasdaq, SMART, USD): premercado 4:00–9:30 ET + regular 9:30–16:00 ET.
- **HK** (Hong Kong, SEHK, HKD): 9:30–16:00 hora de Hong Kong (simplificado, ignora la pausa
  de mediodía real).
- **KR** (Corea/KRX, KRW): 9:00–15:30 hora de Corea.
- **EU** (Euronext/Borsa Italiana, EUR): definido en el código (`ACTIVOS_EU`, 20 valores)
  pero **desactivado** — pendiente de contratar la suscripción de datos de mercado de Europa
  en IBKR.
- **CRYPTO** (via Paxos, USD): añadido en septiembre 2026 a petición del usuario (ya tenía el
  permiso de cripto activado en IBKR y había hecho una operación a mano). Horario controlado
  por `CRYPTO_24_7` (actualmente `True` — el usuario confirmó que su cuenta opera 24/7, nivel
  "Crypto Plus"; si en algún momento se confirma que en realidad es "Crypto Basic", poner esto
  en `False` para usar el horario domingo 3:00 AM ET a viernes 4:00 PM ET, ya implementado en
  `es_horario_operativo_cripto()`). Ver sección dedicada más abajo para el detalle completo.

## Listas de valores actuales

- `ACTIVOS_US`: 30 tickers, lista curada a petición del usuario (ago. 2026), por sector:
  - Tecnología (Nasdaq): AAPL, MSFT, NVDA, AMZN, GOOGL, META, TSLA, AVGO, AMD, NFLX, INTC,
    QCOM, CSCO, SMCI.
  - Financiero (NYSE): JPM, BAC, WFC, C, V, MA.
  - Energía (NYSE): XOM, CVX.
  - Consumo/Salud/Industrial (NYSE): WMT, DIS, KO, JNJ, PFE, F, T, GE.
- `ACTIVOS_HK`: 28 tickers (blue chips de Hong Kong). **Excluido de `ACTIVOS`** desde agosto 2026
  (ver sección "Comisiones estimadas" — con el capital actual, ni los lotes fijos de HK ni la
  comisión mínima por orden son viables). La lista sigue definida en el código por si se
  reactiva más adelante con más capital; solo hay que añadir `+ ACTIVOS_HK` de nuevo a `ACTIVOS`.
  Las posiciones de HK que ya se tuvieran abiertas se siguen vendiendo con normalidad
  (`revisar_ventas` no depende de esta lista, solo de las posiciones reales en IBKR).
- `ACTIVOS_KR`: 10 tickers (blue chips de Corea).
- Total activo en `ACTIVOS` (US+KR): **40 valores**. EU y HK excluidos.

## Configuración clave actual

| Parámetro | Valor | Qué hace |
|---|---|---|
| `INTERVALO_SEGUNDOS` | 240 (4 min) | Objetivo de tiempo entre ciclos. Con la espera adaptativa, si el ciclo tarda más, no se espera nada extra. |
| `IMPORTE_EUROS` | 1000 | Presupuesto tope por operación (US/EU/KR), en la práctica casi nunca es el límite real (lo es el 15%). |
| `IMPORTE_EUROS_HK` | 3500 | Igual pero para HK (lotes fijos más grandes). |
| `LIMITE_EXPOSICION_PCT` | 15% | Máximo del valor total de cartera por posición. |
| `LIMITE_EXPOSICION_CRYPTO_TOTAL_PCT` | 25% | Máximo del valor total de cartera en TODA la cripto junta (margen bajo el 30% real que exige IBKR). |
| `UMBRAL_BENEFICIO_PCT` | 0.5% | Beneficio neto mínimo para empezar a vigilar la venta (acciones). |
| `UMBRAL_BENEFICIO_CRYPTO_PCT` | 0.3% | Igual pero para cripto (más bajo: 24/7 y más rápida). |
| `MINUTOS_SIN_COMPRAR_ANTES_CIERRE` | 90 | Ventana antes del cierre en la que no se compra (salvo promediar a la baja). |
| `MINUTOS_VENTA_FORZADA_ANTES_CIERRE` | 15 | Ventana antes del cierre en la que se vende si el beneficio está entre 0.5% y `BENEFICIO_MAX_VENTA_FORZADA_PCT`. |
| `BENEFICIO_MAX_VENTA_FORZADA_PCT` | 2.0% | Techo de la venta forzada. |
| `UMBRAL_FALLOS_SEGUIDOS_DATOS` | 8 | Cortacircuitos: tras 8 valores seguidos sin datos, deja de reintentar 3× y avisa una vez. |

**Pendiente de decidir:** subir `INTERVALO_SEGUNDOS` — con datos reales, un ciclo con solo
HK+KR (US cerrado) tarda ~135–165s; con HK ampliado a 28 valores y US abierto (40 más),
es probable que supere los 240s de forma habitual. El aviso automático en el log
(`"AVISO: el ciclo ha tardado Xs..."`) ya avisa cuando pasa, pero no se ha subido el número
todavía a la espera de ver un ciclo real con los tres mercados activos.

## Reglas de compra (`analizar_activo` + `revisar_compras`)

1. **Señal de compra**: MACD en 7 temporalidades (1min, 5min, 15min, 30min, 1h, 1día, 1semana).
   - Cortas (hasta 1h): a favor si MACD > línea de señal. Se piden en cada ciclo, sin caché.
   - Largas (día, semana): a favor si el histograma de las últimas 3 velas está **creciendo**
     (momentum acelerando — importante: una tendencia de pendiente *constante* no basta,
     matemáticamente el histograma decrece aunque el precio siga subiendo; solo una
     aceleración real lo activa).
     - **Caché con vela en curso condicional** (`_detalle_larga_cacheado`, añadido sept.
       2026, petición del usuario — con un horizonte de trading de HORAS, día/semana se
       usan como filtro de fondo, no como señal de entrada, así que no hace falta pedirlas
       en cada ciclo): por debajo de `UMBRAL_FRACCION_VELA_EN_CURSO` (40%) del día/semana
       transcurrido, se usan SOLO barras ya CERRADAS (`histograma.iloc[-2]` vs `iloc[-4]`,
       nunca la última vela, que sigue formándose y es ruido puro al principio del
       periodo) y se cachea una única vez al día (no puede cambiar, son datos cerrados).
       Por encima del 40%, SÍ se incluye la vela en curso (`iloc[-1]` vs `iloc[-3]`, ya
       tiene suficiente información real), pero refrescando cada
       `INTERVALO_REFRESCO_VELA_EN_CURSO_SEGUNDOS` (1h) en vez de en cada ciclo — sigue
       ahorrando peticiones sin quedarse con un dato de horas atrás. La fracción
       transcurrida se calcula con `_fraccion_transcurrida_del_dia`/`_de_la_semana`
       (sesión 4:00-20:00 ET para US, horario propio para HK/KR, día/semana de calendario
       UTC completo para CRYPTO, que no tiene "cierre"). Con 47 activos × 7 temporalidades
       cada pocos minutos, esto reduce las peticiones a IBKR en torno a un 25-30% (2 de 7
       temporalidades dejan de pedirse en la mayoría de ciclos), evitando pacing
       violations que antes se camuflaban como "sin datos en el intento 1/3".
   - `COMPRA` si las 7 están a favor, o como mucho 1 de 7 en contra **y esa única discrepancia
     es una temporalidad CORTA** (1min-1h) — **bug real corregido (sept. 2026, petición del
     usuario)**: antes, si la única en contra era la diaria o semanal, se compraba igual
     (se trataba exactamente igual que "1 minuto en contra"), es decir, se entraba
     **contra la tendencia dominante**, la peor categoría de entrada posible. Ahora, si la
     única discrepancia es una larga (día o semana), la decisión es `BLOQUEADO_TF_LARGA` en
     vez de `COMPRA`.
   - **Atajo de 4 cortas alcistas, con el mismo arreglo**: si las 4 más cortas
     (1min/5min/15min/30min) están todas a favor → `COMPRA` directa, sin mirar 1h ni la
     regla de "1 de 7 en contra" — **pero solo si ninguna larga (día/semana) está en
     contra**. Antes el atajo ignoraba día/semana por completo, así que este era el caso
     MÁS habitual en el que el bug de arriba pasaba desapercibido: con las 4 cortas
     alineadas (lo normal en una entrada), el atajo se adelantaba siempre a la regla de "1
     de 7", que nunca llegaba a aplicarse de verdad. Con las 4 cortas alcistas pero una
     larga en contra, ahora cae en `BLOQUEADO` (cortas_ok=True, largas_ok=False) o en
     `BLOQUEADO_TF_LARGA` (si solo 1 larga falla), nunca en `COMPRA`.
   - Si faltan datos en alguna temporalidad → `SIN_DATOS`, no opera.
2. Solo se analiza si el mercado de ese valor está en horario operativo.
3. **Ventana de no-compra** (últimos 90 min antes del cierre): no compra nada salvo que ya
   tengas el valor y el precio actual sea menor que tu precio medio (promediar a la baja).
4. **Límite de exposición**: no compra si esa posición ya es ≥15% de la cartera total (USD).
5. **Importe**: `min(presupuesto fijo, margen restante hasta el 15%)`.
   - **US**: se permite comprar **fracción de acción** (hasta 4 decimales). La orden se manda
     por **importe en efectivo** (`cashQty`), no por número de acciones — ver bug crítico #9.
   - **HK/KR**: acciones/lotes enteros, redondeo hacia abajo al lote mínimo de IBKR.
6. Órdenes **a mercado** en sesión regular. En **pre/postmercado de US** (ver sección
   dedicada más abajo), órdenes **limitadas al precio exacto** en vez de a mercado.
7. Si el estado de la orden no confirma `Filled`, se vuelve a consultar la posición real en
   IBKR unos segundos después (`verificar_posicion_tras_orden_no_confirmada`) para dar un
   veredicto fiable en el log en vez de fiarse solo del objeto `Trade` (ver bug #10).
8. Si se confirma que la compra abrió una posición **nueva desde cero** (no una ampliación),
   se registra la fecha en `historial_compras.json` (ver sección de historial más abajo).
9. **Límite agregado de posiciones y caja disponible** (`MAX_POSICIONES_ABIERTAS = 12`, añadido
   sept. 2026, petición del usuario): además del límite del 15% por posición y del 25%
   agregado de cripto, `revisar_compras()` ahora comprueba dos cosas más ANTES de intentar
   comprar un valor NUEVO (no aplica a promediar una posición ya existente):
   - Que no haya ya 12 tickers distintos con posición abierta a la vez (evita que un día de
     muchas señales simultáneas dispare 15-20 posiciones nuevas sin ningún tope).
   - Que el importe de la operación no supere el `AvailableFunds` real de la cuenta
     (`obtener_fondos_disponibles_usd`), para no intentar comprar más de lo que hay realmente
     disponible y encadenar rechazos de IBKR o entrar en margen sin haberlo decidido.
   Ambos se reservan de forma OPTIMISTA en el momento de decidir la compra (no al confirmarse
   como `Filled`), para que dos señales del mismo ciclo no se salten el límite entre ellas — es
   deliberadamente conservador: si una orden acaba rechazada, se pierde margen para el resto
   del ciclo, pero nunca se compra de más. Si `AvailableFunds` no se puede leer (fallo de red),
   se omite solo esa comprobación concreta, sin bloquear el resto de compras del ciclo.
   - **Compra REDUCIDA en vez de omitida cuando el importe estándar no cabe** (añadido sept.
     2026, petición del usuario, mismo cambio que en `bot_alpaca.py`): si el importe estándar
     (`IMPORTE_EUROS` convertido) supera `AvailableFunds`, en vez de omitir la señal entera se
     reduce el importe al máximo que quepa, dejando siempre `MARGEN_EFECTIVO_MINIMO_USD` (5 USD)
     de margen en la cuenta. El importe reducido fluye de forma natural por el resto de la
     lógica existente (fraccionario en US, lote entero en HK/KR, mínimo de cripto), así que
     cada mercado sigue aplicando su propio mínimo sobre el importe ya reducido — solo se omite
     del todo si ni siquiera ese importe reducido llega a comprar nada (0 acciones/lotes, o por
     debajo del mínimo fraccionario/de cripto).

## Reglas de venta (`revisar_ventas`)

- **Nunca hay stop-loss** de pérdidas — el bot no vende nunca solo porque esté en negativo
  (decisión explícita del usuario; ver "Cosas que NO son bugs" — se planteó añadirlo para
  cripto, pero de momento solo se aplicó el trailing stop de abajo, y solo a acciones).
- Solo actúa si el mercado de esa posición está en horario operativo (bug corregido, ver abajo).
- Si estás en los últimos 15 min antes del cierre y el beneficio está entre 0.5% y 2% →
  **venta forzada, A MERCADO** (cambio sept. 2026, petición del usuario: antes era una orden
  límite 0.2% por debajo del precio, arriesgándose a no ejecutarse a tiempo antes del cierre;
  ahora prioriza la ejecución garantizada sobre el pequeño margen de precio) — este mecanismo
  es independiente del criterio de venta normal de abajo.
- **Criterio de venta normal — trailing stop + refuerzo de 2 velas + salida parcial**
  (sustituye al antiguo "beneficio ≥umbral neto + 1 vela de 5min bajista", cambio de sept.
  2026 a petición del usuario. Se aplica por igual a ACCIONES (US/HK/KR, umbral
  `UMBRAL_BENEFICIO_PCT=0.5%`) y a CRIPTO (umbral `UMBRAL_BENEFICIO_CRYPTO_PCT=0.3%`, extendido
  después de haberlo probado primero solo en acciones) — misma lógica compartida vía
  `decidir_accion_venta()`, cada mercado con su propio umbral y su propia comisión ya
  restada del beneficio neto:
  - Se trackea en memoria (`_maximo_beneficio_neto_por_posicion`, clave `mercado:ticker`) el
    beneficio NETO máximo alcanzado por cada posición desde que se abrió.
  - **Salida parcial** (nueva, petición del usuario: *"vender la mitad al primer objetivo,
    dejar correr el resto con trailing stop"*): la PRIMERA vez que el máximo neto alcanza el
    umbral (`_scale_out_realizado`, una sola vez por posición), se vende
    `PORCENTAJE_SCALE_OUT` (50%) de la posición para asegurar beneficio ya, dejando el resto
    corriendo — mejora el beneficio medio por operación sin cambiar el perfil de riesgo, en
    vez del viejo "todo o nada". Si la cantidad/importe restante es demasiado pequeño para
    dividir con sentido (por debajo del incremento/mínimo del exchange en cripto, o ≥ la
    cantidad total en acciones), se vende todo de una vez en su lugar.
  - **Trailing stop (principal, vende el 100% de lo que quede)**: una vez armado (máximo neto
    ≥ umbral), si el beneficio actual retrocede el margen permitido o más desde ese máximo,
    vende TODO lo que quede — **pero NUNCA si el beneficio actual está por debajo de
    `MARGEN_MINIMO_VENTA_PCT` (0,5%, ni parcial ni total, ni por trailing stop ni por
    refuerzo)**. Este suelo pasó por tres versiones, todas a petición del usuario: primero
    "sin límite inferior" (protegía lo ganado incluso vendiendo en pérdidas — caso real,
    BCH/USD se vendió con -0,57%); después "nunca vender en negativo" (≥0%); y finalmente,
    tras otro caso real (una venta de META con slippage: el precio de referencia usado para
    decidir era positivo, pero el precio REAL de ejecución fue peor, resultando en pérdida
    real pese a que la decisión se tomó en positivo — ver el bug del `%` recalculado más
    abajo), se subió a un margen de seguridad de 0,5% que deja colchón frente a ese
    slippage. Aplica a AMBOS mercados por igual: en cripto, cuyo umbral de *armado* (empezar a
    trackear el máximo) sigue siendo más bajo (`UMBRAL_BENEFICIO_CRYPTO_PCT=0,3%`), el trailing
    puede armarse y trackear el máximo desde 0,3%, pero **no vende de verdad hasta 0,5%** — si
    el beneficio actual no llega al suelo, se sigue MANTENIENDO la posición (incluida la salida
    parcial) en vez de vender con un margen insuficiente.
    - **Margen ESCALONADO según el máximo alcanzado** (`_margen_trailing_stop()`, añadido
      sept. 2026, petición del usuario): cuanto más alto el pico de beneficio, más margen de
      retroceso se permite antes de vender, para no cerrar una posición con una subida fuerte
      solo por una corrección normal del precio. Por debajo del primer escalón (máximo < 2%)
      se usa el margen base, `TRAILING_STOP_VENTA_PCT` (0.3 puntos):
      | Máximo alcanzado | Margen de retroceso permitido |
      |---|---|
      | < 2% | 0.3 pts (base) |
      | ≥ 2% | 0.5 pts |
      | ≥ 3% | 0.7 pts |
      | ≥ 4% | 1.0 pts |
      | ≥ 5% | 1.5 pts |
      Ejemplo: si el máximo trackeado llegó a 3.5%, el margen aplicable es 0.7 pts (escalón
      "≥3%") — un retroceso de 0.5 pts NO vende, pero uno de 0.8 pts sí. El escalón se
      recalcula en cada llamada a partir del máximo ya trackeado (`maximo_neto`), así que
      sube solo hacia arriba conforme la posición marca nuevos máximos, igual que el propio
      máximo trackeado.
  - **Refuerzo (secundario, también vende el 100% de lo que quede)**: si el beneficio neto
    actual YA está en el umbral o por encima, y las **2 últimas velas de 5 min seguidas**
    tienen MACD bajista (`macd_5min_bajista_2_velas`/`macd_5min_bajista_cripto_2_velas`, no
    solo la última como antes — filtra el ruido de una vela bajista suelta que resulta ser
    solo una pausa), también vende TODO lo que quede, aunque el trailing no haya
    retrocedido todavía.
  - Ninguno de los tres (parcial, trailing, refuerzo) puede vender por debajo del umbral: el
    mínimo de beneficio neto deseado sigue protegido en todo momento.
  - El máximo trackeado y la marca de salida parcial se olvidan (`cerrar_seguimiento_venta()`)
    SOLO tras una venta TOTAL (trailing o refuerzo), nunca tras una parcial — y se podan al
    principio de cada ciclo para cualquier ticker que ya no esté entre las posiciones
    abiertas. En Alpaca, acciones y cripto comparten el mismo dict/set (dos cadencias
    distintas, 130s vs 60s) sin colisión de claves, y cada función poda solo su propio
    subconjunto (por `es_cripto()`) para no borrarle el seguimiento a la otra.
- Si el estado de la orden no confirma `Filled`, igual que en compras: se reconsulta la
  posición real para dar un veredicto fiable en el log.
- En **postmercado de US** SÍ se vende con normalidad (con orden límite, ver sección dedicada
  más abajo); lo que no se hace en ese tramo es comprar.

## Pre/postmercado de US (agosto 2026)

Antes, el bot "miraba" precios en premercado (`HORA_INICIO_US = 4:00 ET`) pero en realidad
**no ejecutaba nada de verdad** ahí: las órdenes no llevaban el flag `outsideRth`, obligatorio
en IBKR para operar fuera de la sesión regular (9:30-16:00 ET). Sin él, una orden a esas horas
se queda pendiente sin ejecutar hasta la apertura oficial. Y el bot tampoco tenía ningún tramo
de postmercado (16:00-20:00 ET) — se consideraba cerrado justo al cierre regular.

**Decisión del usuario**: activar tanto pre como postmercado, pero con dos matices:
1. En **ambos** tramos, las órdenes deben ser **limitadas al precio exacto** (con
   `outsideRth=True`), nunca a mercado — la liquidez es mucho menor y una orden a mercado
   podría ejecutarse a un precio muy distinto del analizado.
2. En **postmercado, solo se vende, nunca se compra** (decisión explícita, y al revés de lo
   que se implementó en un primer momento: no abrir posiciones nuevas con la liquidez tan baja
   de esa franja, pero sin bloquear la salida de una posición que ya toque cerrar). En
   premercado sí se compra y se vende con normalidad (ambas con orden límite).

**Importante — las ventanas de seguridad NO se movieron**: `en_ventana_sin_compra` (últimos
90 min antes del cierre) y `en_ventana_venta_forzada` (últimos 15 min antes del cierre) siguen
ancladas al **cierre regular** (16:00 ET), sin cambios — decisión explícita del usuario para no
alterar la gestión de riesgo ya probada. El postmercado (16:00-20:00 ET) es una franja
*adicional* donde se puede vender, sin las protecciones pensadas para el final de la sesión
regular.

Piezas clave:
- `HORA_CIERRE_EXTENDIDO_US = 20:00 ET`: nuevo límite de `es_horario_operativo("US")`
  (antes era `HORA_CIERRE_US = 16:00 ET`, que ahora solo se usa para las ventanas de
  seguridad, no para saber si el mercado está "abierto").
- `en_postmercado_us()`: True entre 16:00-20:00 ET. Usado en `revisar_compras` para saltarse
  por completo cualquier intento de compra en US en ese tramo (se sigue analizando/vendiendo
  con normalidad).
- `fuera_de_sesion_regular_us()`: True en pre **o** postmercado (falso en sesión regular).
  Usado tanto en `revisar_compras` como en `revisar_ventas` para decidir orden límite vs
  mercado (en ventas puede darse en cualquiera de los dos tramos, ya no solo en premercado).

## Festivos del mercado US (NYSE/Nasdaq) — sept. 2026, petición del usuario

Petición del usuario: *"sabes que el bot puede identificar los días que el mercado no va a
estar abierto? por ejemplo, hoy es festivo en US"* (caso real: Labor Day, 7 de septiembre de
2026). Antes, `es_horario_operativo("US")` solo comprobaba fin de semana — en un día festivo
de mercado (entre semana), el bot habría seguido intentando comprar/vender con normalidad.

`festivos_nyse(year)` calcula por **regla** (no una lista fija que haya que mantener a mano
cada año) los 10 festivos anuales de NYSE/Nasdaq:
- Año Nuevo, Martin Luther King Jr. Day (3er lunes de enero), Washington's Birthday (3er
  lunes de febrero), Good Friday (viernes antes de Pascua — requiere calcular la fecha de
  Pascua con el algoritmo de Meeus/Jones/Butcher), Memorial Day (último lunes de mayo),
  Juneteenth (19 de junio, festivo NYSE solo desde 2022), Independence Day (4 de julio),
  Labor Day (1er lunes de septiembre), Thanksgiving (4o jueves de noviembre) y Navidad (25 de
  diciembre).
- **Regla de observancia** si el festivo cae en fin de semana: sábado → se observa el
  viernes anterior; domingo → se observa el lunes siguiente (regla estándar de NYSE).
- `es_festivo_us(fecha)` consulta el resultado (cacheado por año, no se recalcula cada vez).

`es_horario_operativo("US")`, `en_postmercado_us()`, `fuera_de_sesion_regular_us()`,
`proxima_apertura("US")` y `justo_cerro_mercado("US")` ya tienen en cuenta el festivo — como
`minutos_hasta_cierre()` (y por tanto `en_ventana_sin_compra`/`en_ventana_venta_forzada`) ya
dependían de `es_horario_operativo()`, no hizo falta tocarlos aparte.

**Limitación que sigue igual, documentada explícitamente**: esto solo cubre US. **HK y KR NO
tienen festivos calculados** — sus calendarios dependen en buena parte del calendario lunar
chino/coreano (Año Nuevo Lunar, Chuseok...) y no son calculables por una regla simple como la
de NYSE; haría falta una lista mantenida a mano cada año. Si se quiere cubrir HK/KR, la forma
más simple sería una lista estática de fechas por año (a diferencia de US, que no necesita
mantenimiento). Verificado el cálculo de US contra el calendario oficial 2025 y 2026 completo
(incluyendo el caso real de Labor Day 2026).

**Hallazgo adicional (visto en producción, agosto 2026)**: las fracciones de acción NO
funcionan vía API fuera de la sesión regular, **ni por `cashQty` ni por cantidad directa**
(error 10243 "Please use desktop version to place this order" con los dos métodos, para
varios valores distintos en pre/postmercado). Por eso, en `revisar_compras`, cuando
`fraccionable and fuera_de_sesion_regular_us()` (`fracciones_no_disponibles`), se salta
directamente el Plan A (`cashQty`) y el Plan B (cantidad fraccionaria directa) y se va
derecho al Plan C (acciones enteras) — evita 2 órdenes rechazadas por señal, y con
presupuestos pequeños puede significar que la señal se omita si no llega ni para 1 acción
entera (no hay nada que hacer ahí, es una limitación real de la plataforma fuera de horario
regular).
- `crear_orden_limitada`/`crear_orden_limitada_cash` aceptan ahora `fuera_horario_regular=True`
  para activar `outsideRth` en la orden.

## Historial de fecha de apertura (`historial_compras.json`)

Archivo JSON local (fuera de git, en `.gitignore`), en la misma carpeta que `bot_completo.py`.
Guarda, por cada valor, la fecha en la que se abrió la posición **desde cero**. Existe porque
`reqExecutions()` de IBKR solo devuelve las ejecuciones del **día actual** — sin este archivo,
el resumen de cierre mostraba "?" como fecha de apertura para cualquier posición comprada en
días anteriores.

- Se registra/actualiza solo cuando se confirma una compra que abre una posición nueva (no
  se tenía nada de ese valor antes).
- **No se toca** en compras adicionales sobre una posición ya abierta (promediar a la baja):
  la fecha sigue siendo la de la apertura original.
- **No se borra explícitamente al vender** — simplemente queda ahí como fecha histórica hasta
  que se vuelve a comprar ese valor desde cero (momento en el que se sobreescribe). Esto es
  intencional: así el resumen de cierre de mercado, generado varias horas después del cierre,
  todavía puede mostrar la fecha de apertura correcta de una posición que se cerró ese mismo día.
- Funciones clave: `cargar_historial_compras`, `guardar_historial_compras`,
  `registrar_apertura_de_posicion`, `obtener_apertura_registrada`.
- Si el archivo se borra o se mueve a otro ordenador, simplemente se pierde el historial
  acumulado (vuelve a mostrar "?" hasta la siguiente compra de cada valor) — no rompe nada.
- En la tabla de "Operaciones cerradas hoy" del resumen, este historial es solo el **fallback**:
  se prioriza la fecha calculada de `reqExecutions()` (ver bug #13 en la lista de abajo), para
  no mostrar la apertura de una ronda de compra posterior a la venta que se está resumiendo.

## Historial de operaciones ejecutadas (`historial_operaciones_ibkr.json`) y `cartera_ibkr.py`

Archivo JSON local nuevo (agosto 2026, fuera de git), distinto del anterior (ese solo guarda la
fecha de apertura; este guarda **cada compra y venta ejecutada con éxito**, con cantidad, precio,
comisión estimada, coste medio y beneficio % en el caso de las ventas). Existe porque
`reqExecutions()` de IBKR solo devuelve el día actual, así que no sirve para consultar el
historial de operaciones cerradas de días anteriores — este archivo sí acumula indefinidamente.

- Se rellena solo (`registrar_operacion_historial()`) justo después de confirmar que una orden
  quedó `Filled`, en los 3 puntos de ejecución de `revisar_ventas`/`revisar_compras` (venta
  forzada, venta por MACD bajista, compra). Usa la cantidad/precio REALES de la orden
  (`trade.orderStatus.filled`/`avgFillPrice`) cuando están disponibles, con la cantidad/precio
  previstos como fallback.
- Solo registro: no participa en ninguna decisión de trading, así que un fallo al escribir el
  archivo (p. ej. disco lleno) no aborta el ciclo, solo se registra en el log.
- Solo empieza a acumular desde que se desplegó esta función — no hay datos retroactivos de
  operaciones anteriores a agosto 2026.

**`cartera_ibkr.py`** es un script nuevo, aparte del bot, que consulta el estado de cartera A
DEMANDA sin tocar el bot en marcha (se conecta a IB Gateway con `clientId=9`, distinto del `1`
que usa `bot_completo.py`, para poder correr a la vez). Muestra las posiciones abiertas de todos
los mercados activos (con beneficio/pérdida no realizado en moneda local y en EUR) y las
operaciones cerradas en un rango de fechas configurable (hoy por defecto; `--ayer`, `--semana`,
o `--desde`/`--hasta`), leyendo este historial. Es de solo lectura.

## Totales en el resumen de cierre de mercado

Además de las tablas de detalle por símbolo (que se mantienen igual), el resumen ahora muestra:
- **Posiciones abiertas**: fila `TOTAL` con el invertido y beneficio/pérdida no realizado ya
  existían; se añadió el total invertido también en **USD** (antes solo en EUR).
- **Operaciones cerradas hoy**: fila nueva `TOTAL ganancia hoy (<mercado>)` con la suma de la
  ganancia neta del día en **USD y EUR** (no incluye filas `N/D` sin datos suficientes, como VZ).

## Aviso de modo de cuenta (DEMO vs REAL)

`obtener_modo_cuenta` / `avisar_modo_cuenta`: al conectar (y tras cada reconexión), el bot
consulta `ib.managedAccounts()` y detecta si la cuenta es demo o real por el ID (convención
de IBKR: las cuentas de paper trading siempre empiezan por `DU`). Se imprime un aviso bien
visible con `#` de por medio, y además una marca corta `[DEMO/PAPER TRADING (cuenta ...)]` o
`[REAL - DINERO REAL (cuenta ...)]` en la línea de "Iniciando nuevo ciclo" de cada ciclo, para
que sea imposible perder de vista el modo con solo mirar el log reciente.

## Avisos de Telegram ante fallos (sept. 2026, petición del usuario: "vigila el bot y avísame si algo falla")

Hasta ahora `notificar_telegram()` solo se usaba para compras/ventas/resúmenes — cualquier
fallo real (conexión caída, datos de mercado caídos, congelación, error fatal del bucle
principal) solo quedaba en el log, así que había que ir a mirarlo a mano para enterarse. Se
añadieron avisos por Telegram en los puntos donde algo va mal de verdad:

- **Cortacircuitos de datos caídos** (`pedir_velas`, ver más abajo): aviso al activarse
  (una sola vez, no uno por cada valor que falla) y aviso de recuperación en cuanto vuelve a
  haber datos.
- **Reconexión con IB Gateway fallida** tras `REINTENTOS_RECONEXION` intentos: aviso (una
  sola vez mientras siga caída, `_aviso_reconexion_fallida_emitido`) y aviso de recuperación
  al reconectar.
- **Congelación del proceso** (`vigilante_congelacion`): aviso justo antes de forzar el
  cierre (`os._exit(1)`) — como el vigilante corre en su propio hilo, este aviso sí puede
  salir aunque el hilo principal esté congelado.
- **Error fatal fuera del ciclo principal**: aviso con el tipo de excepción antes de
  reiniciar.

Los avisos de "1 sola vez mientras dure el problema" (no repetir en cada ciclo) siguen el
mismo patrón que ya usaba el log (`_aviso_datos_caidos_emitido`), añadiendo el envío a
Telegram en el mismo punto en que ya se ponía la bandera. Mismo tratamiento en
`bot_alpaca.py` (fatal del bucle principal, congelación) — Alpaca no tiene un cortacircuitos
de datos equivalente (no hace falta, ver "Peticiones de datos" en `ALPACA_NOTES.md`) ni
reconexión explícita (usa HTTP normal, sin sesión persistente que reconectar).

## Pantalla del PC: el bot NO debe forzarla a quedarse encendida (sept. 2026)

Petición del usuario: *"el bot no apaga la pantalla del PC, no permitas que el PC hiberne o
se apague mientras corre el bot, pero el bot no tiene que afectar a lo que marque el PC sobre
la pantalla"*. `evitar_suspension_windows()` usaba `SetThreadExecutionState` con las banderas
`ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED | ES_AWAYMODE_REQUIRED` — `ES_DISPLAY_REQUIRED`
fuerza la pantalla a quedarse encendida, más allá de lo que pida el bot (que el sistema no se
suspenda/hiberne, para que el bot no se pare). Se quitó `ES_DISPLAY_REQUIRED`: ahora solo se
evita la suspensión/hibernación del SISTEMA (`ES_SYSTEM_REQUIRED` + `ES_AWAYMODE_REQUIRED`),
la pantalla sigue la configuración de energía normal de Windows sin que el bot la fuerce.
Mismo cambio en `bot_alpaca.py` (aunque ahí no aplica en la práctica, corre en el servidor
AWS/Linux — se mantiene por si se ejecuta alguna vez en Windows).

## Vigilante de congelación del proceso — IMPORTANTE: requiere supervisor externo

Se vio en producción un episodio real de **~10,7 horas colgado sin ningún log**, tras un
`WinError 10054` (corte de red). El hilo principal se quedó bloqueado dentro de una llamada
bloqueante a IBKR (probablemente `reqContractDetails`) que nunca devolvió ni lanzó excepción
— ningún `try/except` de nuestro código puede detectar eso, porque el hilo está literalmente
parado, no lanzando errores.

Se añadió un **hilo vigilante en segundo plano** (`vigilante_congelacion`, arrancado al inicio
de `main()`) que comprueba cada minuto cuánto tiempo ha pasado desde la última "señal de vida"
(`_ultimo_latido`, que se refresca en cada `log()` y en cada tramo de `esperar_pumpeando`). Si
pasan más de `UMBRAL_CONGELACION_SEGUNDOS` (20 min) en silencio, fuerza el cierre del proceso
con `os._exit(1)`.

**Esto NO reinicia el bot por sí solo** — el bucle de reintento que ya tiene el script
(`if __name__ == "__main__": while True: ...`) vive en el **mismo proceso** que se acaba de
matar, así que no sirve de nada aquí. Para que el bot se recupere solo tras esto, **hace falta
un supervisor externo**. Se añadió `run.bot.bat` (relanza `python bot_completo.py`
automáticamente si el proceso termina por cualquier motivo) — el usuario debería lanzar el bot
con este `.bat` en vez de `python bot_completo.py` directamente, para que el vigilante sea
realmente útil.

### El hilo interno NO es del todo fiable — caso real en producción

Se vio en producción que el hilo `vigilante_congelacion` **no saltó solo**: el bot se congeló
a las 20:01, y el aviso `[VIGILANTE]` no apareció hasta que el usuario pulsó **Ctrl+C** a mano
mucho después. Motivo: si el hilo principal se queda atascado dentro de una llamada de bajo
nivel que nunca cede el turno (el **GIL** de Python — el intérprete solo puede ejecutar un hilo
Python a la vez), **ningún otro hilo del mismo proceso puede ejecutarse tampoco**, ni siquiera
el propio vigilante. Un hilo dentro del mismo `python.exe` no es inmune a que ese mismo
`python.exe` esté paralizado.

### La solución real: vigilante EXTERNO (`vigilante_externo.ps1`)

Para tener un vigilante de verdad inmune a esto, tiene que ser un **proceso de Windows aparte**,
no un hilo dentro de Python. Se añadió:

- `bot_completo.py` ahora escribe, además de refrescar `_ultimo_latido` en memoria:
  - **`latido_bot.txt`**: la hora actual, cada vez que hay actividad (máximo cada 10s, para no
    escribir en disco en cada log).
  - **`bot.pid`**: el PID del proceso, escrito una vez al arrancar (`escribir_pid()` en `main()`).
- **`vigilante_externo.ps1`**: script de PowerShell independiente que corre cada minuto, revisa
  cuándo se modificó `latido_bot.txt` por última vez y, si pasan más de 25 minutos (deliberadamente
  algo más que el umbral del vigilante interno, 20 min, para darle a este la primera oportunidad),
  mata el proceso por su PID (`Stop-Process -Id <pid> -Force`). Al morir el proceso, `run.bot.bat`
  lo relanza solo.

**Cómo usarlo**: dejar corriendo `run.bot.bat` en una ventana y, en otra ventana aparte,
`powershell -ExecutionPolicy Bypass -File vigilante_externo.ps1`. Ambos deben estar corriendo a
la vez para tener protección completa. Ideal: configurar `vigilante_externo.ps1` como Tarea
Programada de Windows que arranque solo al iniciar sesión, para no depender de acordarse de
abrirlo a mano cada vez.

`latido_bot.txt` y `bot.pid` están en `.gitignore` (son estado de ejecución, no código).

**Sin `run.bot.bat` + `vigilante_externo.ps1` corriendo los dos a la vez, sigue existiendo el
riesgo de que una congelación por GIL se quede sin detectar** — el hilo interno solo cubre
congelaciones "normales" (bucles que sí ceden el turno de vez en cuando); el externo cubre el
resto.

## Plan A/B/C ante rechazo de fracciones en la API (error 10244 / 10243)

No todos los valores/cuentas admiten el mecanismo `cashQty` (importe en efectivo) que usa el
bot para fracciones vía API — a veces por instrumento (visto en demo con `ORCL`, `PLTR`, `CAT`,
`NFLX`, `INTC`), a veces por CUENTA COMPLETA (visto en la cuenta REAL: rechazado en TODOS los
valores probados, `GS` y `PFE`). El rechazo es `Error 10244: La cantidad de efectivo no puede
utilizarse en esta orden`.

**Hallazgo importante (comprobado a mano en cuenta real, agosto 2026)**: cuando `cashQty` falla,
NO significa que la cuenta no admita fracciones de verdad. Se comprobó comprando manualmente
0.5 acciones de PFE desde la app de IBKR, tanto con orden límite como a **mercado**, indicando
la cantidad fraccionaria **directamente** (no como importe en efectivo) — y funcionó sin
problema. El fallo es específico del mecanismo `cashQty`, no de las fracciones en sí.

Por eso ahora hay una cadena de reintentos de 3 pasos, tanto en compras como en ventas:

- **Plan A** — `cashQty` (importe en efectivo): el método preferido, funciona en la mayoría de
  casos (p.ej. toda la cuenta demo salvo excepciones puntuales).
- **Plan B** — si Plan A falla con `Error 10244`: se reintenta con la **cantidad fraccionaria
  original puesta directamente** como `totalQuantity` (p.ej. `3.544` acciones), sin redondear.
  Esto es lo que ahora funciona en la cuenta real.
- **Plan C** — si Plan B también falla (`Error 10243`, "no se puede introducir la orden de
  tamaño fraccionario a través de la API"): último recurso, se reintenta con **acciones
  ENTERAS** (redondeando hacia abajo el presupuesto disponible). Si el presupuesto no llega ni
  para 1 acción entera, se omite con un aviso claro en el log.

`orden_rechazada_por_codigo(trade, {codigos...})` detecta estos códigos en el registro de la
orden (`trade.log`) para decidir si pasar al siguiente plan. En ventas solo se implementaron
los Planes A y B (no hay Plan C de "vender solo la parte entera y dejar un resto fraccionario
sin vender" — si algún día hace falta, avisar).

## Comisiones estimadas (tarifas reales de IBKR, plan "tiered", Nivel I)

Ajustado en agosto 2026 con las tarifas reales consultadas en interactivebrokers.ie (el
usuario confirmó que su cuenta usa el plan **"tiered" (por niveles)**, no "fixed"). Antes se
usaba una estimación genérica de 0.07% + mínimo 1€ que **infravaloraba mucho** el coste real,
sobre todo en fracciones de US y en HK/KR.

| Mercado | Tarifa | Mínimo por orden |
|---|---|---|
| US, acciones **enteras** | 0.0035 USD/acción | 0.35 USD (tope máx.: 1% del valor negociado) |
| US, **fraccionarias** | 1% del valor negociado | 0.01 USD |
| HK | 0.05% del valor negociado | ~2.25 USD equivalente |
| KR | 0.06% del valor negociado | 4000 KRW (KR no tiene plan "fixed", solo tiered) |

`estimar_comision(valor_operacion, currency, cantidad=None)` calcula la comisión de **una
sola** operación (compra O venta) — para el coste de ida y vuelta hay que sumar dos llamadas,
una por cada lado (ya no se usa un único mínimo compartido para toda la operación, como se
hacía antes: cada orden real paga su propio mínimo en IBKR). El parámetro `cantidad` es
necesario en US para distinguir acciones enteras de fraccionarias vía
`es_cantidad_fraccionaria()`; si no se indica, se asume fraccionaria (el caso más habitual del
bot en US).

**Importante — sigue siendo una aproximación, no la cifra exacta al céntimo**: estas tarifas
son solo la comisión propia de IBKR. No incluyen las "comisiones de terceros" que IBKR
repercute aparte (tasas de bolsa, de compensación, cargos normativos — p.ej. el impuesto de
timbre de Hong Kong), que no están cuantificadas aquí. El beneficio neto que calcula el bot es
algo optimista frente al real, especialmente en HK y KR.

**Hallazgo importante sobre el capital pequeño (~300€, límite de exposición 15% ≈ 45 $ por
posición)**: con los mínimos por orden de HK (~2.25 $) y KR (~2.85 $, 4000 KRW), una sola
operación de ida y vuelta se puede comer **~10-13% del valor de la posición solo en
comisiones mínimas**, antes de contar ganancias/pérdidas de mercado — operar en HK/KR es
poco viable con un capital tan pequeño, más allá del problema de los lotes fijos de HK ya
documentado. Ver conversación de agosto 2026 para el detalle completo del cálculo.

## Criptomonedas (PAXOS/ZEROHASH, vía IBKR) — añadido septiembre 2026

Petición explícita del usuario: ya tenía el permiso de cripto activado en IBKR y había hecho
una operación a mano antes de pedir que el bot lo soportara.

**IMPORTANTE — dos proveedores distintos con conId diferente para la misma moneda**: IBKR
ofrece cripto a través de dos exchanges/proveedores distintos: `"PAXOS"` (el original, 4
monedas: BTC/ETH/LTC/BCH) y `"ZEROHASH"` (más reciente, más monedas: BTC, ETH, LTC, BCH,
LINK, MATIC, SOL...). Cuál usa una cuenta concreta depende de sus suscripciones de datos de
mercado (Client Portal → Configuración de cuenta → Suscripciones de datos de mercado).

**Historia real de la depuración de este bug en producción (sept. 2026, cuenta U25302975)** —
se deja documentada entera porque cada paso descarto una hipotesis con evidencia real y la
secuencia importa para no repetir los mismos pasos en falso si vuelve a pasar:
1. Con `exchange="PAXOS"` (valor original): `reqHistoricalData` se quedaba colgado con
   `TimeoutError` en los 3 intentos para BTC, sin ningún error de permisos, mientras que
   las acciones US funcionaban con normalidad en el mismo ciclo.
2. Una captura de pantalla de la página de suscripciones de datos de la usuaria mostraba
   "ZEROHASHE Cryptocurrency" → se interpretó (incorrectamente, ver paso 4) que la cuenta
   usaba ZEROHASH, y se cambió `EXCHANGE_CRYPTO` a `"ZEROHASH"`.
3. El `TimeoutError` PERSISTIÓ igual tras el cambio de exchange. Se añadió `on_error_ib()`
   (enganchado a `ib.errorEvent`) para dejar de operar a ciegas: sin este logging, cualquier
   error real de la API de IBKR era invisible, solo se veía el timeout genérico. Con el
   logging se descubrió la verdadera causa del timeout original: `reqHistoricalData` exige
   `whatToShow='AGGTRADES'` para contratos `secType='CRYPTO'` (el resto de mercados usa
   `'TRADES'`, que simplemente no funciona para cripto). `pedir_velas()` ahora elige
   `what_to_show` según `contrato.secType`.
4. Con AGGTRADES + exchange="ZEROHASH": la **venta** de la posición real de la usuaria (el
   contrato de `ib.positions()` llega con `exchange=""` y se completa vía
   `ib.qualifyContracts()` a partir de su conId real — ver más abajo) SÍ obtuvo precio
   correctamente. Pero la **compra** (contrato construido a mano en `ACTIVOS_CRYPTO` con
   `exchange="ZEROHASH"`, conId resuelto 541686651) falló con un error explícito y sin
   ambigüedad: `Error 162: No market data permissions for ZEROHASH CRYPTO`. Se interpretó
   (paso en falso, ver paso 5) que la cuenta debía estar en PAXOS.
5. Se cambió `EXCHANGE_CRYPTO` a `"PAXOS"` (conId resuelto 479624278): la **compra** volvió a
   fallar, esta vez con `Error 162: No market data permissions for PAXOS CRYPTO`. Es decir: NI
   "PAXOS" NI "ZEROHASH", tal cual los resuelve IBKR por defecto para BTC/USD sin más contexto,
   tienen datos en esta cuenta — y el conId de esos dos intentos (541686651 y 479624278) es
   DISTINTO del conId real de la posición de la usuaria (confirmado en logs), que es un
   *tercer* contrato cuyo exchange nunca se llegó a ver por texto. No hay forma fiable de
   adivinar ese exchange a mano.
6. **Solución definitiva**: dejar de adivinar el exchange del todo. `EXCHANGE_CRYPTO` se deja
   en `""` (vacío) y `crear_contrato()` ya no lo usa directamente — en su lugar,
   `descubrir_exchange_cripto(ib)` busca entre las posiciones abiertas alguna de CRYPTO ya
   resuelta por IBKR (completando su `exchange` vía `qualifyContracts()` a partir de su conId
   real si hiciera falta, igual que en el paso 4) y devuelve ese exchange REAL, que se cachea
   en `_exchange_cripto_cache` (variable de proceso) y se reutiliza para construir el contrato
   de CUALQUIER cripto de `ACTIVOS_CRYPTO` — incluidas monedas que la cuenta no tiene abiertas
   todavía (ETH/LTC/BCH), asumiendo que el mismo exchange vale para las 4 (razonable: las
   suscripciones de datos de cripto de IBKR son por proveedor, no por moneda suelta). Si la
   cuenta no tiene AÚN ninguna posición de cripto abierta (primer arranque, cero compras
   nunca), la caché se queda a `None` y se usa el `activo["exchange"]` de siempre (vacío) como
   última alternativa — en ese caso concreto, la primera compra de cripto puede fallar hasta
   que exista una posición (manual o del propio bot) que ancle el exchange correcto.

Moraleja para el futuro: si cripto vuelve a dar timeout o error de datos, mirar PRIMERO el
error real en el log (gracias a `on_error_ib` ya no es un `TimeoutError` ciego) — pero NO
asumir que ese error apunta al otro proveedor sin más: como se vio en los pasos 4-5, "sin
datos para ZEROHASH" no implica "datos para PAXOS", puede ser un tercer contrato totalmente
distinto. La única fuente fiable es el conId de una posición real ya abierta.

**Monedas**: `ACTIVOS_CRYPTO` = BTC, ETH, LTC, BCH, SOL, LINK. Se empezó solo con las 4
primeras por prudencia (son las que soporta el proveedor original, Paxos, y las más probadas
en la API de IBKR); SOL y LINK se añadieron después a petición explícita del usuario (sept.
2026), ya con el mecanismo de descubrimiento de exchange en marcha (ver arriba) — no hizo
falta ningún cambio adicional, solo ampliar la lista de tickers (mismo
`exchange=EXCHANGE_CRYPTO`, `currency="USD"`).

**Contrato de una posición CRYPTO sin `exchange` (error 321/200)**: a diferencia de las
acciones, el contrato que devuelve `ib.positions()` para una posición CRYPTO llega con el
campo `exchange` vacío. Rellenarlo a mano con un exchange adivinado (`EXCHANGE_CRYPTO`) causó
un error DISTINTO (`Error 200: No security definition has been found`, porque el conId real de
la posición no encajaba con el exchange forzado). La solución correcta, aplicada en
`revisar_ventas` y reutilizada por `descubrir_exchange_cripto()`, es dejar que IBKR complete el
contrato él mismo a partir de su conId (`ib.qualifyContracts(contrato)`) cuando `exchange`
viene vacío — así no importa qué proveedor use la cuenta, el conId ya lo identifica sin
ambigüedad. El exchange descubierto en la cuenta real resultó ser `"ZEROHASHE"` (con "E" al
final — un carácter distinto de `"ZEROHASH"`, la primera hipótesis probada).

**Ninguna orden de cripto se llegaba a colocar: `Error 10052, Invalid time in force` (bug real
de producción, sept. 2026)**: con el exchange ya descubierto correctamente, TODAS las compras
(y, se puede deducir, las ventas reales — nunca se había confirmado un `Filled` real de cripto
hasta este punto) fallaban con este error nada más enviarlas. Causa: `LimitOrder()` de
`ib_async` deja el campo `tif` (time-in-force) vacío (`''`) por defecto si no se especifica.
Para acciones esto no da ningún problema (IBKR lo trata como `'DAY'` implícito), pero el
exchange de cripto real de esta cuenta (`ZEROHASHE`) lo rechaza explícitamente.

Primer intento de arreglo: `tif='GTC'` (la documentación general de IBKR dice que las órdenes
LMT de cripto admiten DAY/GTC/IOC, y GTC parecía la opción lógica para un mercado 24/7 sin
"fin de día de sesión" real). **Este intento también falló**: la cuenta lo rechazó con
`Error 201: "The crypto buy order must be Minutes or IOC"` — GTC no es válido para COMPRAR
cripto en esta cuenta concreta, pese a lo que dice la documentación general de
PAXOS/ZEROHASH. Arreglo definitivo: `tif='IOC'` (Immediate-or-Cancel) — encaja bien además con
cómo ya funciona el bot (coloca la orden al precio actual y comprueba el resultado al momento
vía `esperar_estado_final_orden`, sin depender de que una orden se quede "viva" esperando).

Moraleja (aplica dos veces en este mismo bug): al añadir soporte para un tipo de activo nuevo,
no basta con confirmar que el CONTRATO se resuelve bien (conId, exchange) — los valores por
defecto de la ORDEN (`tif` y similares) que "simplemente funcionan" para un tipo de activo
pueden no ser válidos para otro, Y ADEMÁS la documentación general de IBKR sobre qué valores
"admite" un tipo de orden no garantiza que una cuenta/exchange concreto los acepte todos: el
error real de la cuenta (aquí, el 201) es la única fuente fiable, otra vez.

**Con el `tif` ya arreglado, LTC/BCH/SOL/LINK seguían sin comprarse: `Error 202, Order Canceled
- reason: Invalid order` (bug real de producción, sept. 2026, en DOS partes)**: BTC sí compraba
bien, pero el resto de monedas no.

1. Primer sospechoso: la CANTIDAD pedida. `revisar_compras()` redondeaba siempre a un número
   fijo de decimales (`DECIMALES_FRACCION_CRIPTO = 6`) igual para todas las criptomonedas, sin
   tener en cuenta que cada una tiene su propio incremento mínimo válido en el exchange real de
   la cuenta. Se arregló con `obtener_detalles_cripto(ib, contrato)` (variante de la ya
   existente `obtener_incremento_lote()`, usada para lotes de HK, pero SIN redondear a
   enteros — en cripto `minSize`/`sizeIncrement` son fraccionarios) + `redondear_a_incremento()`,
   que redondea la cantidad calculada HACIA ABAJO al múltiplo válido más cercano. **El error
   PERSISTIÓ igual tras este cambio** — la cantidad no era (o no era solo) el problema.
2. Causa real: el PRECIO. `precio_actual` (el cierre de la última vela, con la precisión que
   traiga el feed de datos) se pasaba tal cual como precio límite de la orden, sin redondear al
   "tick" de precio válido de ese contrato — y eso da exactamente el mismo "Error 202: Invalid
   order", indistinguible del problema de cantidad sin mirar el campo `minTick`. BTC no sufría
   ninguno de los dos problemas por pura coincidencia con sus propios valores de incremento y
   tick, no porque el código los tuviera en cuenta.

`obtener_detalles_cripto()` ahora devuelve tres valores — `(minSize, sizeIncrement, minTick)` —
en una sola llamada a `ib.reqContractDetails()`, y se añadió `redondear_precio_a_tick()`
(redondea al múltiplo MÁS CERCANO, a diferencia de `redondear_a_incremento()` que redondea
hacia abajo: para el precio no hay que proteger un presupuesto, solo caer en un escalón
válido). Se aplica tanto al precio de COMPRA como al de VENTA de cripto. Si algún valor no se
pudo consultar, se deja tal cual (mismo comportamiento que antes, sin regresión). Moraleja:
"Invalid order" es un error tan genérico que puede señalar CUALQUIER campo de la orden — no
asumir que el primer campo sospechoso (cantidad) es el único culpable solo porque encaja con la
primera hipótesis.

**Límite de exposición TOTAL en cripto: 30% del equity de la cuenta (límite real de IBKR, no un
bug, sept. 2026)**: con precio y cantidad ya arreglados, una compra de BCH fue rechazada con
`Error 201: "...would cause your crypto account(s) to exceed the lesser of: 30% of your total
account equity... and USD 3 million"`. Esto es una política propia de IBKR (probablemente
regulatoria, un límite de riesgo para cuentas retail en cripto), independiente de
`LIMITE_EXPOSICION_PCT` (que limita cada VALOR individual al 15%, pero no pone techo al
conjunto de toda la cripto — con 6 criptomonedas a un 15% cada una, la exposición total podría
llegar en teoría al 90% de la cartera). Se añadió `LIMITE_EXPOSICION_CRYPTO_TOTAL_PCT = 25`
(con margen de seguridad bajo el 30% real, para no ir pegado al límite exacto y encadenar
rechazos) y `calcular_exposicion_total_cripto_usd(posiciones)` (suma el valor a COSTE —
`avgCost * cantidad`, no al precio actual, para no tener que pedir el precio de cada
criptomoneda solo para esta comprobación — de TODAS las posiciones de cripto abiertas). Se
comprueba en `revisar_compras()` ANTES de intentar la orden: si la exposición actual más la
nueva compra superaría el límite, se omite con un aviso claro en vez de dejar que IBKR la
rechace repetidamente cada ciclo.

**`/cartera` y `/hoy` de Telegram fallaban para BTC con `Error 366: "No historical data query
found"` (bug real de producción, sept. 2026)**: el arreglo de "contrato CRYPTO con `exchange`
vacío" (ver más abajo, aplicado a `revisar_ventas()` en `bot_completo.py`) NUNCA se replicó en
`cartera_ibkr.py::formatear_posiciones_abiertas()` — que abre su PROPIA conexión de solo
lectura (`clientId=9`) y llama a `ib.positions()` de forma independiente, así que sufre
exactamente el mismo problema del contrato sin `exchange` que el bot principal, pero en un sitio
de código distinto que no se había tocado. Arreglado replicando el mismo parche (`if mercado ==
"CRYPTO" and not contrato.exchange: ib.qualifyContracts(contrato)`) también ahí. Moraleja: un
fix aplicado en un sitio no protege automáticamente a otro código que toca el mismo dato por su
cuenta — `cartera_ibkr.py` y `telegram_bot_ibkr.py` no pasan por `revisar_ventas()`, así que no
se benefician de sus arreglos a menos que se apliquen explícitamente ahí también. Se creó
`tests/test_cartera_ibkr.py` (antes sin ningún test) para cubrir este caso.

**Horario**: IBKR tiene dos niveles de cuenta con horarios distintos:
- **Crypto Basic** (por defecto en la mayoría de cuentas nuevas): domingo 3:00 AM ET a
  viernes 4:00 PM ET (cerrado la mayor parte del fin de semana).
- **Crypto Plus**: 24/7, fines de semana incluidos.

El usuario no sabía cuál tenía y pidió asumir la que permite 24/7 → `CRYPTO_24_7 = True`.
`es_horario_operativo_cripto()` implementa también el horario "Basic" completo (funciones
`proxima_apertura_cripto()`, chequeo viernes/sábado/domingo) por si algún día se confirma que
la cuenta es en realidad "Basic" — solo hay que poner `CRYPTO_24_7 = False`.

**Por qué no se pudo tratar como "un mercado más" sin más cambios**: la cripto vía Paxos
cotiza en **USD**, la misma divisa que las acciones de US — pero todo el código existente
(`CURRENCY_A_MERCADO`, agrupación de posiciones en `revisar_ventas`, filtrado en
`generar_resumen_cierre_mercado`, elección de tarifa en `estimar_comision`) distinguía
mercados **por divisa**. Sin corregir esto, las posiciones de cripto se habrían mezclado con
las de US en todos los sitios que agrupan por divisa. Se resolvió con dos helpers nuevos que
miran primero `contract.secType`:
- `mercado_de_posicion(pos)` — para un objeto `Position` de `ib.positions()`.
- `contrato_pertenece_a_mercado(contrato, mercado)` — para un `Contract` suelto (usado al
  filtrar `ib.reqExecutions()` en el resumen de cierre).

**Construcción de órdenes — mucho más simple que en acciones**: a diferencia de las acciones
(donde una cantidad fraccionaria vía API es rechazada con el error 10243, obligando a todo el
mecanismo de `cashQty` + Plan A/B/C, ver sección dedicada más arriba), en cripto las órdenes
**LMT admiten `totalQuantity` fraccionario de forma nativa y directa** (confirmado en la
documentación oficial de IBKR: LMT usa quantity/totalQuantity, solo las órdenes MKT de cripto
usan cashQty — y aquí no se usan órdenes MKT para cripto, todo es LMT). Por eso
`crear_orden_limitada_cripto()` es una función mínima sin ningún fallback, y `revisar_compras`/
`revisar_ventas` tienen una rama dedicada y aislada para `mercado == "CRYPTO"` (con un
`continue` al final) en vez de intentar encajar la lógica de cripto dentro de la cadena
Plan A/B/C de acciones, que no le aplica en absoluto.

**Comisión**: 0.18% del valor operado (la tarifa más alta del rango 0.12%-0.18% que cita IBKR,
por prudencia), mínimo 1.75 USD, con tope del 1% del valor operado (protege a las operaciones
pequeñas: con el capital actual, ~40-45 $ por operación, el tope del 1% —unos 0.40-0.45 $—
gana casi siempre al mínimo de 1.75 $, así que la comisión real suele ser bastante más baja
que el mínimo citado por IBKR). `estimar_comision_cripto(valor_operacion)` implementa esto por
separado de `estimar_comision()` (que sigue siendo solo para acciones).

**Sin ventana de "venta forzada"**: `en_ventana_venta_forzada("CRYPTO")` siempre da `False`
porque `"CRYPTO"` no está en `CIERRE_POR_MERCADO` (no tiene un único cierre diario del que
calcular minutos-hasta-cierre) — las ventas de cripto van siempre por la lógica normal de MACD
5min, nunca por venta forzada de última hora. Es un comportamiento correcto y esperado, no un
hueco a rellenar: no tiene sentido un concepto de "última hora antes del cierre" en un mercado
continuo.

**Resumen diario automático por Telegram (añadido sept. 2026, petición del usuario)**: cripto
no tiene cierre diario real, así que `justo_cerro_mercado()` (basado en `CIERRE_POR_MERCADO`)
nunca dispara para `"CRYPTO"`. Se añadió `justo_hora_resumen_cripto()`, que dispara en su lugar
a una hora fija (`HORA_RESUMEN_DIARIO_CRYPTO = 23:55 ET`), con el mismo margen de 4h que
`justo_cerro_mercado()` por si el bot estuvo desconectado justo a esa hora — con una salvedad:
como la hora fijada está pegada a medianoche, el margen de 4h cae en el día SIGUIENTE, así que
la función calcula la última ocurrencia PASADA de las 23:55 (la de hoy si ya pasó, si no la de
ayer) en vez de asumir siempre la fecha de hoy (a diferencia de `justo_cerro_mercado()`, cuyos
cierres son todos de tarde y no tienen este problema de "cruce de medianoche"). Cuando dispara,
`generar_resumen_cierre_mercado(ib, "CRYPTO")` ahora también manda un mensaje HTML compacto por
Telegram (posiciones abiertas + ventas de hoy + ganancia total) vía `notificar_telegram()` —
esto es exclusivo de `"CRYPTO"`: para US/HK/KR el resumen se sigue viendo solo en el log, ya que
esos mercados se pueden consultar a demanda desde el móvil con `/cartera`, `/hoy`, etc. de
`telegram_bot_ibkr.py`.

Para consultar posiciones/operaciones de cripto A DEMANDA (no solo el resumen diario), usar
`cartera_ibkr.py` o `/cartera`, `/hoy`, `/ayer`, `/semana` de `telegram_bot_ibkr.py` (ya
corregidos para distinguir cripto de US igual que el bot principal).

**Bucle principal (`main()`)**: con `CRYPTO_24_7 = True`, `es_horario_operativo("CRYPTO")`
siempre es `True`, así que `hay_mercado_abierto` en `main()` nunca cae a `False` — el bot deja
de dormir horas fuera del horario de US/HK/KR y pasa a ciclar continuamente las 24 horas,
aunque solo actúe sobre cripto en esos huecos (las acciones se siguen filtrando por su propio
`es_horario_operativo` de siempre). Si algún día se pone `CRYPTO_24_7 = False`,
`segundos_hasta_pre_apertura()` ya tiene en cuenta la próxima apertura semanal de cripto
(`proxima_apertura_cripto()`) para no sobre-dormir el fin de semana completo cuando cripto
reabre el domingo antes que ningún mercado de acciones.

**Cadencia propia para cripto: 1 minuto en vez de 4 (añadido sept. 2026, petición del
usuario)**: cripto es 24/7 y más rápida que las acciones, así que un ciclo cada 4 minutos
(`INTERVALO_SEGUNDOS`, el intervalo de US/HK/KR) puede dejar escapar movimientos cortos.
`revisar_ventas()`, `revisar_compras()` y `ciclo_completo()` aceptan ahora un parámetro
`mercados` opcional (un conjunto de mercados a revisar; `None` = todos, comportamiento de
siempre) para poder revisar SOLO cripto o SOLO US/HK/KR en una llamada. `main()` mantiene dos
"próximas revisiones" (`proxima_revision_cripto`, `proxima_revision_otros`, en
`time.monotonic()`) y en cada vuelta del bucle dispara cada grupo de forma independiente en
cuanto le toca Y su mercado está abierto — cripto cada `CRYPTO_INTERVALO_SEGUNDOS` (60s),
US/HK/KR cada `INTERVALO_SEGUNDOS` (4 min) sin cambios. La espera entre vueltas del bucle
(`esperar_pumpeando`) se calcula como el tiempo hasta la MÁS PRÓXIMA de las dos revisiones
pendientes (ignorando la de un grupo si su mercado está cerrado ahora mismo, para no esperar
activamente a una ventana que no va a abrir). No hizo falta tocar `analizar_activo()`: sigue
pidiendo las 7 temporalidades completas en cada llamada (también en el ciclo rápido de 1 min);
a esta escala (6 criptos) no se acerca a los límites de "pacing" de IBKR para
`reqHistoricalData`, así que no se optimizó pidiendo menos.

**Umbral de beneficio más bajo para cripto (añadido sept. 2026, petición del usuario)**:
`UMBRAL_BENEFICIO_CRYPTO_PCT = 0.3` (nueva constante, separada de `UMBRAL_BENEFICIO_PCT = 0.5`
que sigue aplicando a acciones sin cambios), usada en la rama CRYPTO de `revisar_ventas()` en
vez del umbral general. El umbral ya se compara NETO de comisión (`beneficio_pct` ya resta la
comisión estimada antes de comparar), así que un 0.3% neto sigue siendo ganancia real, no solo
cubrir gastos — no hizo falta ningún ajuste adicional en el cálculo de comisión.

**Atajo de compra propio de cripto: velas de 1/3/10/20 min (añadido sept. 2026, petición del
usuario)**: además del atajo general de 4 temporalidades cortas (1/5/15/30 min, ver
`NOMBRES_4_CORTAS`/`cuatro_cortas_alcistas`), cripto comprueba TAMBIÉN estas otras 4
temporalidades propias — si las 4 salen alcistas, compra directamente, **independientemente**
de lo que diga el análisis general de 7 temporalidades (es un atajo adicional, no un
reemplazo: `decision = "COMPRA"` si `cuatro_cortas_alcistas OR atajo_cripto`). IBKR no tenía
definidas velas de 3/10/20 min en `TEMPORALIDADES` (esa lista es compartida con acciones), así
que se añadió `TEMPORALIDADES_CRIPTO_ATAJO_EXTRA` (solo 3/10/20 min — la de 1 min NO está ahí:
se reutiliza el resultado ya calculado en `detalle["1 minuto"]` del análisis general, mismo
barSize y mismo cálculo de MACD, para no pedirla dos veces a IBKR) y la función
`atajo_cripto_alcista(ib, contrato, un_minuto_alcista)`, con corte temprano: si el 1 minuto
reutilizado ya es `None` o `False`, no hace falta pedir las otras 3 (las 4 tienen que ser
alcistas). Se llama desde `analizar_activo()` solo cuando `activo["mercado"] == "CRYPTO"` —
para acciones ni se comprueba.

## Control por Telegram del bot de IBKR (`telegram_bot_ibkr.py`) — añadido septiembre 2026

Petición explícita del usuario: quería gestionar `bot_completo.py` (real, IBKR) desde el
móvil, igual que ya podía con Alpaca (`telegram_bot.py`). Se le explicó primero la diferencia
clave frente a Alpaca: **IBKR no es una API en la nube** — hace falta IB Gateway/TWS
ejecutándose en algún ordenador (no hace falta con la ventana abierta en pantalla, pero sí
encendido y con la sesión iniciada) para que el bot pueda conectarse. El usuario eligió
empezar por la opción sencilla: seguir con el PC encendido y añadir Telegram como capa de
control/consulta por encima, en vez de migrar IB Gateway a una VM en la nube (más trabajo,
por la reautenticación/2FA periódica de IBKR). Si en el futuro quiere independizarse del todo
del PC, esa migración a la nube queda pendiente como fase 2.

**Diferencias frente a `telegram_bot.py` (Alpaca)**: aquella versión corre en Linux/AWS con
`systemd` (`systemctl start/stop/is-active`) y lee el log con `journalctl`. Windows no tiene
ninguno de los dos, así que `telegram_bot_ibkr.py` usa mecanismos propios:

- **`/estado`**: no hay `systemctl is-active`. Se lee el PID guardado en `bot.pid` (el mismo
  archivo que ya usaba `vigilante_externo.ps1`) y se comprueba con `tasklist` si ese proceso
  sigue vivo en Windows. Además compara la fecha de modificación de `latido_bot.txt` con
  `UMBRAL_CONGELACION_SEGUNDOS` para distinguir "corriendo bien" (🟢) de "el proceso vive pero
  lleva mucho sin dar señales, probablemente congelado" (🟠) de "no hay ningún proceso con ese
  PID" (🔴).
- **`/arrancar`**: lanza `run.bot.bat` en una ventana de CMD nueva y detached
  (`subprocess.Popen('start "" run.bot.bat', shell=True)`), en vez de arrancar
  `bot_completo.py` directamente — así se conserva TODA la infraestructura de recuperación ya
  existente (el propio bucle de reintento de `run.bot.bat`, el vigilante interno
  `vigilante_congelacion`, y si el usuario lo tiene corriendo, `vigilante_externo.ps1`) en vez
  de reinventar la supervisión de procesos en Python. Antes de lanzar, borra cualquier
  `detener_bot.flag` que pudiera haber quedado de una parada anterior (ver más abajo).
- **`/parar`**: NO mata el proceso a la fuerza (`taskkill`) — eso podría interrumpir una orden
  real a medio colocar. En vez de eso, deja un archivo de señal (`detener_bot.flag`) que:
  1. `bot_completo.py` comprueba en cada vuelta de su bucle principal (como máximo cada ~30s,
     gracias al chequeo añadido dentro de `esperar_pumpeando()`) y, si lo ve, hace un `return`
     limpio de `main()` (con su `try/finally` de siempre, así que sigue desconectando de IB
     Gateway con normalidad).
  2. `run.bot.bat` comprueba el mismo archivo justo después de que `python bot_completo.py`
     termine: si existe, lo borra y sale del bucle (`goto :fin`) en vez de reiniciar el bot a
     los 10s como hace siempre ante cualquier otro tipo de cierre (crash, congelación...). Esta
     es la clave que distingue "parada limpia pedida por el usuario" de "el bot se cayó solo,
     hay que reiniciarlo".
  3. Al arrancar de nuevo (`main()`), si por lo que sea sigue existiendo el flag (p.ej. se
     arrancó `python bot_completo.py` a mano sin pasar por `/arrancar`, que ya lo borra), se
     ignora con un aviso en el log — un arranque nuevo nunca debe autopararse de inmediato.
- **`/actualizar`** (añadido sept. 2026, petición del usuario: desplegar sin necesitar un
  cliente SSH, igual que ya tenía `/actualizar` en `telegram_bot.py`/Alpaca — pero aquí la
  implementación es distinta a propósito). En Alpaca, `systemctl restart` para y arranca en
  el mismo comando. **Corrección (oct. 2026):** se asumía aquí que eso era "prácticamente sin
  ventana de riesgo" porque el reinicio es rápido, pero no era así — `bot_alpaca.py` no tenía
  ningún manejador de `SIGTERM` (lo que `systemctl restart` envía primero), así que el proceso
  se mataba en el instante exacto en que llegaba la señal, sin ninguna garantía de que no fuera
  a mitad de registrar una compra/venta en el historial. Esto se confirmó como causa raíz real
  de huecos de historial (T y MA, ver más abajo) y ahora `bot_alpaca.py` tiene el mismo
  mecanismo cooperativo que ya tenía `bot_completo.py` (ver sección nueva más abajo). Aquí
  (IBKR) parar sigue siendo **cooperativo y
  asíncrono** (el mismo mecanismo de `/parar` de arriba: puede tardar hasta 30-60s en hacer
  efecto de verdad). Lanzar `run.bot.bat` de nuevo ANTES de que el proceso viejo muera del
  todo dejaría **dos instancias del bot corriendo a la vez con dinero real** — el riesgo más
  serio a evitar. Se planteó una versión bloqueante (esperar activamente, consultando el PID,
  a que el proceso viejo muriera antes de arrancar uno nuevo), pero el usuario prefirió una
  versión **en DOS PASOS**, sin ninguna espera automática:
  1. `git pull` en el repo (si falla, o si no había cambios nuevos, avisa y no toca el bot).
  2. Si el bot estaba corriendo, pide la parada (mismo mecanismo que `/parar`, `parar_bot()`)
     y **no arranca nada por su cuenta** — el mensaje de respuesta dice explícitamente que hay
     que confirmar con `/estado` que ya paró, y entonces mandar `/arrancar` a mano.
  3. Si el bot ya estaba parado de antemano (no había nada que parar), arranca directamente
     con el código nuevo (`arrancar_bot()`), sin pasos intermedios.
- **`/log`**: no hay `journalctl`. `bot_completo.py` ahora también escribe cada línea de
  `log()` a un archivo (`bot_completo.log`, en la misma carpeta), además de la consola de
  siempre — con una rotación simple (se trunca a la mitad si supera 5 MB, no crece sin límite
  en un bot 24/7). `/log` lee las últimas líneas de ese archivo y aplica el mismo filtrado de
  ruido rutinario y formato español de números que ya usaba `telegram_bot.py` para Alpaca
  (lista `FRAGMENTOS_RUIDO_LOG`, adaptada a los mensajes propios de `bot_completo.py`).
- **`/cartera`, `/hoy`, `/ayer`, `/semana`**: reutilizan `cartera_ibkr.py`, al que se le
  añadieron versiones `formatear_*()` (igual que ya tenía `cartera_alpaca.py`) que devuelven
  texto listo para Telegram (`html=True`, tablas `<pre>` monoespaciadas) en vez de solo
  imprimir por `print()`. `formatear_posiciones_abiertas()` necesita una conexión `ib` propia
  ya abierta (pide precios en vivo) — `telegram_bot_ibkr.py` abre y cierra esa conexión en cada
  comando, con el mismo `clientId=9` de siempre (`cartera.CLIENT_ID_CARTERA`), distinto del
  `clientId=1` del bot en marcha, para poder consultar sin interferir. **Importante**: estos
  cuatro comandos fallan con un error de conexión si IB Gateway no está abierto/con sesión
  iniciada en ese momento (se muestra el error tal cual en la respuesta de Telegram) —
  `/estado`, `/arrancar` y `/parar` en cambio NO necesitan IB Gateway abierto, solo miran
  archivos y procesos locales de Windows.

**Notificaciones automáticas de compra/venta**: se añadió `notificar_telegram()` y
`formato_es()` a `bot_completo.py` (copiados tal cual del patrón ya probado en
`bot_alpaca.py`) y se enganchó una llamada justo después de cada `registrar_operacion_historial()`
que confirma una operación ejecutada — los 2 puntos de compra (acciones y cripto) y los 3 de
venta (normal, forzada, cripto). Si `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` no están puestas en
el entorno, `notificar_telegram()` simplemente no hace nada (el bot funciona igual sin
Telegram, es un extra opcional) — por eso no rompió ningún test existente al añadirlo.
**Pendiente/no incluido en esta primera fase**: un resumen automático diario por Telegram (como
sí tiene Alpaca) no se implementó para IBKR — el resumen de cierre de mercado
(`generar_resumen_cierre_mercado`) solo corre para US/HK/KR (no cripto, ver más arriba) y solo
imprime por log, no está conectado a `notificar_telegram()`. Se puede añadir si el usuario lo
pide.

**Cómo ejecutarlo**: variables de entorno `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` (el mismo bot
de Telegram que ya tenía creado para Alpaca puede reutilizarse, o crear uno nuevo con
@BotFather — un chat puede hablar con varios bots distintos sin problema), luego
`python telegram_bot_ibkr.py` en una ventana de CMD aparte en el mismo PC que IB Gateway. Debe
correr en la MISMA máquina (`/arrancar`, `/parar` y `/log` actúan sobre archivos/procesos
locales de esa máquina, no tendría sentido correrlo en otro sitio). Para que arranque solo sin
tener que acordarse, se puede añadir como Tarea Programada de Windows al iniciar sesión (igual
que se sugiere para `vigilante_externo.ps1`).

## Formato de `/cartera`/`/hoy`/`/ayer`/`/semana` unificado con Alpaca (sept. 2026)

Petición del usuario: que el bot de IBKR dé la misma información y el mismo formato que el de
Alpaca (`cartera_alpaca.py`), que se había ido puliendo durante esta sesión (tabla alineada,
columna de precio, tiempo abierta la posición, % sobre lo invertido...). Se actualiza
`cartera_ibkr.py` para que `formatear_posiciones_abiertas()` y `formatear_operaciones_cerradas()`
usen la misma tabla:

```
  Merc. Ticker   Cant.  Precio       %     EUR
🟢 US    AAPL         2  105,00  +4,00%   +7,89
  abierta desde 11 SEP (3h)

🟢 HK    700         10   52,00  +4,00%   +2,02
  abierta desde 11 SEP (3h)
```

Diferencias necesarias frente a Alpaca (IBKR opera en varios mercados/monedas a la vez, Alpaca
solo en USD):
- Se añade una columna **"Merc."** (US/HK/KR/CRYPTO) que Alpaca no necesita.
- La columna de importe es **EUR** en vez de USD — es la única moneda común a todos los mercados
  que opera IBKR (USD, HKD, KRW), así que tiene más sentido que fijar un USD que no aplicaría a
  HK/KR.
- `_fecha_apertura_posicion()` (para el "abierta desde") es igual que en `cartera_alpaca.py`
  pero **sin** el filtro por modo REAL/PAPER: IBKR no guarda ese campo en el historial (la cuenta
  paper/real se distingue por el puerto de conexión al que se conecta `ib.connect()`, no por un
  campo en cada registro), así que no hace falta ni tiene sentido filtrar por eso aquí. Se agrupa
  por `clave_historial(mercado, ticker)` en su lugar, para no mezclar un mismo ticker de
  mercados distintos (aunque en la práctica no debería colisionar).
- El resto (cantidad a máximo 4 decimales, fecha "DD MES", línea en blanco entre operaciones, %
  TOTAL sobre lo invertido) es idéntico a Alpaca.

### `/version` en `telegram_bot_ibkr.py` (sept. 2026)

Mismo comando ya añadido a `telegram_bot.py`/Alpaca: `consultar_version()` hace
`git log -1 --format="%h %ad %s"` en `RUTA_BASE` y devuelve el resultado tal cual. Importa aún
más aquí que en Alpaca — `/actualizar` en IBKR no reinicia nada por su cuenta tras el `git pull`
(hay que confirmar con `/estado` y mandar `/arrancar` a mano), así que `/version` es la forma más
directa de comprobar qué código quedó realmente en marcha tras ese proceso manual.

## Tipo de cambio EUR/USD en tiempo real (añadido sept. 2026, petición del usuario)

Petición explícita: "que el par EUR/USD que utiliza el bot sea el vigente en el momento" —
antes `TIPO_CAMBIO_EUR_USD` era un valor fijo (1.14) que había que actualizar a mano. Se aclaró
primero un matiz importante: el tamaño REAL de cada operación (el que de verdad se envía a
IBKR) nunca ha dependido de este valor — se calcula siempre en USD nativo a partir del valor de
la cuenta y `LIMITE_EXPOSICION_PCT`, sin pasar por EUR en ningún momento. `TIPO_CAMBIO_EUR_USD`
solo afecta a (a) el techo de seguridad `IMPORTE_EUROS` (que en la práctica casi nunca llega a
aplicar, ver tabla de arriba) y (b) las conversiones para MOSTRAR importes en EUR en
Telegram/`cartera_ibkr.py`. Aun así, tenía sentido que ese valor fuera el real de mercado en
vez de uno fijo desactualizado.

**Implementación**: `actualizar_tipo_cambio_eur_usd(ib)` pide el precio de un contrato de forex
(`Forex('EURUSD')`, `secType='CASH'`) vía `pedir_velas()`, y actualiza la variable global
`TIPO_CAMBIO_EUR_USD` con el último cierre. Throttlada a lo sumo cada
`INTERVALO_ACTUALIZACION_TIPO_CAMBIO_SEGUNDOS` (30 min) para poder llamarla sin miedo en cada
vuelta del bucle principal (`main()`, justo antes de comprobar los resúmenes de cierre) sin
pedir datos de más — un tipo de cambio no varía lo bastante rápido como para necesitar más
frecuencia. Si falla (sin permisos de datos de forex, sin conexión, etc.) se deja el valor
anterior tal cual y solo se registra un aviso en el log, sin lanzar ninguna excepción.

**`pedir_velas()` necesitó un tercer caso de `whatToShow`**: los contratos de forex
(`secType='CASH'`) no tienen "TRADES" como las acciones ni "AGGTRADES" como cripto — se piden
con `whatToShow='MIDPOINT'` (el precio medio entre bid y ask, el estándar para FX). La función
ahora elige entre `'AGGTRADES'`/`'MIDPOINT'`/`'TRADES'` según `contrato.secType`.

`TIPO_CAMBIO_USD_HKD` y `TIPO_CAMBIO_USD_KRW` siguen fijos a mano (no se ha pedido lo mismo
para ellos); si en el futuro se quiere lo mismo para HKD/KRW, el patrón es el mismo
(`Forex('USDHKD')`/`Forex('USDKRW')` + la misma función de refresco, generalizada).

## Bugs importantes encontrados y corregidos (orden cronológico)

1. **Cuelgues por desconexión en esperas largas**: `time.sleep()` congelaba el bucle de
   eventos de `ib_async` e impedía detectar cortes de conexión. → esperas en tramos de 30s
   con `ib.sleep()` (`esperar_pumpeando`), reconexión con hasta 5 reintentos.
2. **Venta por MACD bajista**: cambiada de orden límite a **orden a mercado** (a petición
   del usuario).
3. **Un fallo en un valor abortaba todo el ciclo**: si una posición o señal de compra
   lanzaba una excepción inesperada, se perdía el resto del escaneo (incluidas COMPRAS
   enteras si el fallo era en VENTAS). → try/except individual por posición/señal.
4. **Regla de compra "4 cortas alcistas"**: atajo añadido a petición del usuario (ver arriba).
5. **`revisar_ventas` no comprobaba el horario de mercado antes de vender**: causaba
   intentos de venta fuera de horario que IBKR cancelaba, con el log mostrando
   engañosamente "PreSubmitted" (no reflejaba la cancelación real). → se añadió el
   chequeo de horario, igual que ya tenía `revisar_compras`.
6. **Estado de orden leído demasiado pronto**: esperaba 3s fijos tras colocar la orden;
   IBKR a veces manda un aviso benigno (`Error 10349`, "TIF ajustado a DAY") con un estado
   transitorio `Cancelled` que NO es el resultado final (la orden puede acabar `Filled`
   segundos después). → `esperar_estado_final_orden`: espera activa hasta un estado
   terminal o 10s máximo.
7. **Cortacircuitos ante caída de datos de mercado**: visto en producción, tras un corte
   de conectividad (`Error 1100`) el bot se quedó **~3 horas** reintentando 3×15s por cada
   valor sin ningún dato real (TWS/Gateway había perdido la conexión con los "market data
   farms" de IBKR aunque el socket API seguía respondiendo). → tras 8 valores seguidos sin
   ningún dato, deja de reintentar y avisa una vez (`UMBRAL_FALLOS_SEGUIDOS_DATOS`).
8. **Posible cuelgue en `reqExecutions`**: un episodio real de ~38 minutos sin ningún log
   (ni siquiera el "Iniciando nuevo ciclo") coincidió con la ventana de generación del
   resumen de cierre de mercado US. No se pudo reproducir ni arreglar de raíz (parece un
   problema de IBKR/TWS), pero se añadió un log justo antes de `ib.reqExecutions()` para
   localizarlo con precisión si se repite.
9. **BUG CRÍTICO — órdenes fraccionarias nunca se ejecutaban**: IBKR rechaza (`Error 10243`)
   cualquier orden con cantidad de acciones fraccionaria en `totalQuantity` enviada por
   API. Desde que se activaron las fracciones en US, **ninguna compra fraccionaria se había
   ejecutado nunca** (todas quedaban `Cancelled`). → se arregló usando el campo `cashQty`
   de IBKR (importe en efectivo, no nº de acciones) para toda orden fraccionaria, tanto en
   compras como en ventas. **Sigue sin verificarse contra una compra fraccionaria real** tras
   el arreglo — pendiente de confirmar en la próxima que se dispare.
10. **El estado de la orden puede mentir**: caso real confirmado con una venta de JPM que
    el log marcó como `Cancelled` (0 acciones vendidas), pero que en realidad **sí se
    ejecutó** — se vio en el resumen de cierre de mercado, que usa `reqExecutions()`
    (fuente de verdad de IBKR), no el objeto `Trade` que sigue nuestro código. Pasa cuando
    IBKR cancela la orden original por dentro (p.ej. tras ajustar el TIF) y la reenvía como
    una orden de reemplazo que nuestro código nunca llega a rastrear. → cuando una orden no
    confirma `Filled`, ahora se vuelve a consultar la posición real en IBKR unos segundos
    después y se compara con la cantidad de antes, dando un veredicto fiable en el log.
11. **Fecha de apertura "?" para posiciones de días anteriores**: `reqExecutions()` de IBKR
    solo cubre el día actual, así que el resumen de cierre no podía saber cuándo se compró
    por primera vez un valor comprado en un día anterior. → historial persistente local
    (`historial_compras.json`), ver sección dedicada más arriba.
12. **Vigilante interno no despertaba solo (GIL)**: ver sección dedicada más arriba
    ("La solución real: vigilante EXTERNO"). → `vigilante_externo.ps1`.
13. **Fila de operación cerrada con "Abierta desde" DESPUÉS de "Cerrada a las" (caso real:
    QCOM)**: en la tabla de "Operaciones cerradas hoy", la fecha de apertura mostrada
    siempre venía del historial persistente (`historial_compras.json`), que guarda la
    apertura de la posición **actual/más reciente** de ese símbolo. Si el bot volvía a
    comprar el mismo valor el mismo día, DESPUÉS de haber cerrado una ronda anterior, el
    historial ya tenía la fecha de esa compra nueva y posterior — así que la fila de la
    venta antigua mostraba una "Abierta desde" con hora **posterior** a "Cerrada a las"
    (visto en producción: QCOM "Abierta desde 17:18" / "Cerrada a las 15:13"). → en esa
    tabla concreta ahora se prioriza la compra calculada a partir de `reqExecutions()`
    (ya filtrada a compras anteriores a esa venta) sobre la fecha del historial; solo se
    usa el historial si no hay ninguna compra de hoy que explique la venta (posición
    arrastrada de un día anterior). La tabla de posiciones **abiertas** no tenía este
    problema (solo hay una ronda en curso por definición) y sigue igual.
14. **`VZ` sin fecha de apertura (`N/D`)**: cuando ni `reqExecutions()` (solo cubre hoy) ni
    el historial persistente tienen ningún registro de compra para ese símbolo, no hay
    forma de saber cuándo se abrió — típicamente porque la posición ya existía en la
    cuenta antes de que existiera el historial, o se abrió fuera del bot. **No es un bug
    recuperable**: no hay dato que mostrar. Se mostrará bien la próxima vez que ese valor
    se compre de cero (quedará registrado en el historial en ese momento).
15. **BUG CRÍTICO — el máximo del trailing stop se olvidaba en cada reinicio del bot (caso
    real, sept. 2026)**: `_maximo_beneficio_neto_por_posicion` y `_scale_out_realizado`
    (ver "Reglas de venta" más arriba) vivían solo en memoria. Caso real detectado por el
    usuario: BCH/USD llegó a +3.45% neto y LINK/USD a +6.99%, y horas después habían
    retrocedido a +1.05% y +5.32% respectivamente (mucho más de los 0.3 puntos de
    `TRAILING_STOP_VENTA_PCT`) sin que el bot vendiera nada. Causa: entre medias hubo varios
    reinicios del bot (despliegues de esta misma sesión de trabajo), y cada reinicio ponía
    `_maximo_beneficio_neto_por_posicion` a `{}` de nuevo — el bot "olvidaba" el máximo real
    ya visto y empezaba a trackear desde el valor que tuviera la posición en ese momento, así
    que el retroceso real (desde el máximo histórico) nunca se comparaba con el umbral. →
    se persiste este estado a disco (`estado_venta_bot_completo.json`, fuera del repo vía
    `.gitignore`) mediante `cargar_estado_venta()` (llamado una vez en `main()` al arrancar)
    y `_guardar_estado_venta()` (llamado tras cada actualización del máximo o de la salida
    parcial, dentro de `decidir_accion_venta()`/`cerrar_seguimiento_venta()`), de forma que
    un reinicio ya no borra el progreso del trailing stop. **Importante**: esto no recupera
    retroactivamente el máximo ya perdido de una posición que estuviera abierta antes de
    desplegar este arreglo — para esas, el trailing volverá a trackear desde el valor
    vigente en el siguiente reinicio, no desde el pico histórico ya olvidado.
16. **Error 321 "Please enter exchange" al generar el resumen de cierre de CRYPTO (caso real,
    sept. 2026)**: mismo problema de fondo que ya se había arreglado en `revisar_ventas()`
    (ver más abajo la explicación completa del PAXOS-vs-ZEROHASH), pero sin el arreglo
    aplicado en `generar_resumen_cierre_mercado()`: el contrato CRYPTO que devuelve
    `ib.positions()` trae `exchange` vacío, y al pedir el precio actual con `pedir_velas()`
    para calcular el beneficio no realizado de cada posición, IBKR rechazaba la petición con
    el error 321, causando 3 reintentos de 15s (~90s perdidos) por cada criptomoneda en
    cartera solo para mostrar el resumen al arrancar el bot. → se añadió el mismo
    `ib.qualifyContracts(pos.contract)` (si `exchange` viene vacío) justo antes de pedir el
    precio, igual que ya hacía `revisar_ventas()`.
17. **Ventas confirmadas por IBKR pero invisibles para `/hoy` (caso real, sept. 2026: venta de
    SMCI confirmada por la propia app de IBKR — notificación "Sold 1 SMCI @ 41.15" — pero
    `/hoy` seguía mostrando "Ventas: 0 operaciones")**: mismo problema de fondo que el bug #10
    ("el estado de la orden puede mentir"), pero solo la mitad arreglado. Cuando una orden de
    VENTA no confirmaba `Filled`, `verificar_posicion_tras_orden_no_confirmada()` sí detectaba
    en el log que la posición había bajado de verdad, pero el código se quedaba ahí — nunca
    llamaba a `registrar_operacion_historial()` (la fuente de `/hoy`/`/ayer`/`/semana`, ver
    `historial_operaciones_ibkr.json`) ni a `notificar_telegram()` ni a
    `cerrar_seguimiento_venta()`. Las COMPRAS ya tenían el tratamiento correcto
    (`compra_confirmada = cantidad_tras_compra > cantidad_antes_compra`, con registro
    retroactivo); las VENTAS no. Además, dos de los tres puntos de venta (cripto y el trailing
    stop principal) pasaban la cantidad *a vender* como referencia "antes" en vez de la
    posición *completa* antes de la orden — con una venta PARCIAL esto habría comparado contra
    la mitad equivocada. → nueva función `_registrar_venta_a_posteriori()`: cuando se detecta
    que la posición sí bajó, calcula la cantidad realmente vendida por diferencia
    (`cantidad_antes - cantidad_ahora`), registra la operación (con el precio actual como mejor
    aproximación disponible, ya que no hay `avgFillPrice` fiable por esta vía), avisa por
    Telegram, y solo cierra el seguimiento del trailing stop si la posición quedó en ~0 (venta
    total real, no la acción originalmente intentada). Aplicado en los 3 puntos de venta
    (acciones, cripto, venta forzada), todos ahora pasando la posición completa como
    referencia. Este bug es específico de IBKR — Alpaca no tiene este mecanismo de
    verificación porque su API de estado de órdenes no presenta el mismo problema.
18. **El % de beneficio notificado/registrado podía tener el signo CONTRARIO al real (caso
    real, sept. 2026, mismo bug en `bot_alpaca.py`: una venta de META parecía con beneficio
    positivo en Telegram, pero comparando con la app de Alpaca se había vendido más barato de
    lo comprado — una pérdida real)**: `beneficio_pct` se calculaba UNA vez al principio del
    ciclo, contra `precio_actual` (el cierre de la última vela, el precio de referencia usado
    para DECIDIR si vender) — y ese mismo valor, ya desfasado, se reutilizaba después para el
    mensaje de Telegram y para `registrar_operacion_historial()`, aunque para entonces ya se
    conocía el precio REAL de ejecución (`avgFillPrice`/`filled_avg_price`, el que de verdad
    cobra o paga el bróker). Si había slippage entre la decisión y la ejecución de una orden a
    mercado (frecuente en momentos de caída rápida, que es justo cuando más se vende), el %
    mostrado podía no coincidir con lo que realmente pasó — incluso con el signo cambiado. →
    en los 3 puntos de venta de cada bot, el % ya no se calcula una sola vez: se recalcula
    (`beneficio_pct_real`/`beneficio_pct_bruto_real`) contra el precio REAL de ejecución justo
    antes de notificar y registrar, así que tanto Telegram como `/hoy`/`/ayer`/`/semana`
    reflejan lo que económicamente pasó de verdad, no la estimación previa a la orden.
19. **La venta principal (trailing/refuerzo) SEGUÍA pudiendo ejecutarse con pérdidas, pese al
    suelo `MARGEN_MINIMO_VENTA_PCT` (caso real, sept. 2026: SMCI vendida con -0,23% de
    beneficio)**: el bug anterior (#18) arregló que el `%` MOSTRADO reflejara la realidad, pero
    no arregló la causa de fondo. `MARGEN_MINIMO_VENTA_PCT` solo se comprueba en el momento de
    **decidir** vender, con `precio_actual` (el precio de referencia, ya con cierto desfase). La
    orden en sí se mandaba **A MERCADO**, sin ningún límite de precio — así que si el precio
    seguía cayendo entre la decisión y la ejecución real (justo lo que pasa en una caída rápida,
    que es cuando más se activa el trailing stop), la venta podía ejecutarse bastante más barata
    de lo decidido, incluso por debajo del suelo, aunque en el momento de decidir sí lo cumplía.
    → la venta principal en sesión regular (tanto `VENTA_PARCIAL` como `VENTA_TOTAL`, no la
    venta forzada, que sigue siendo a mercado a propósito para garantizar la salida antes del
    cierre) pasa de orden A MERCADO a **orden LIMITADA + IOC**, con el mismo margen de protección
    que ya usaba cripto (`MARGEN_ORDEN_LIMITADA_VENTA_PCT`, 0,2% por debajo del precio de
    referencia, vía `calcular_precio_limite_venta()`). Así, el precio real de ejecución nunca
    puede ser peor que ese límite — si el mercado se mueve más rápido que eso, la orden IOC
    simplemente no se ejecuta ese ciclo (la posición se mantiene, se reevalúa en el siguiente) en
    vez de venderse más barata de lo aceptable. Esto reduce el margen de slippage posible de
    "sin límite" a como mucho ~0,2 puntos adicionales sobre el suelo de 0,5% — no lo elimina por
    completo (la decisión sigue basándose en un precio de referencia con cierto desfase), pero
    lo acota a un margen pequeño y conocido en vez de dejarlo abierto.

20. **Churn de scale-out + recompra casi inmediata (sept. 2026, detectado al revisar el
    historial real de Alpaca, mismo cambio en `bot_alpaca.py`)**: el trailing stop vendía la
    mitad de una posición (scale-out) y el bot recompraba el mismo ticker segundos después,
    porque el trailing stop y el MACD son señales independientes que no se consultaban entre sí
    — el trailing stop solo mira el retroceso desde el máximo de esa posición, sin saber si el
    MACD de fondo seguía diciendo "alcista".
    → `decidir_accion_venta()` acepta ahora `macd_alcista_fn` (callable perezoso, llamado solo
    justo antes de decidir un scale-out): si el MACD corto (`macd_5min_alcista_2_velas()`, la
    versión "alcista" de la ya existente `macd_5min_bajista_2_velas()`) sigue claramente
    alcista, el scale-out se **aplaza** (no se marca como hecho, se reintenta el siguiente
    ciclo). El trailing stop TOTAL (la red de seguridad final) **no** usa este veto a propósito
    — sigue disparando solo por precio, sin esperar confirmación de un indicador lento.

21. **`/log` no filtraba las líneas rutinarias/decorativas de CRIPTO en ninguno de los dos
    bots (sept. 2026, visto en una captura real de `/log` de Alpaca)**: aparecían sin filtrar
    paredes de `====...====`, "Iniciando nuevo ciclo de revision CRIPTO.", "COMPRAS: analizando
    6 criptomonedas en lote..." y "Esperando Ns hasta la siguiente revision...".
    Dos causas distintas:
    - `log()` antepone SIEMPRE `[fecha hora] ` a cada mensaje, incluidas las líneas puramente
      decorativas — así que la línea real en el archivo nunca es solo `===...`, sino
      `[2026-... ] ===...`, y esos caracteres del timestamp rompían la comprobación de
      `_es_linea_separadora()` ("¿son *todos* los caracteres `=`/`#`/`-`?"). Se quita ese
      prefijo (`_PATRON_TIMESTAMP_PREFIJO`) antes de comprobarlo.
    - `FRAGMENTOS_RUIDO_LOG` tenía fragmentos demasiado específicos de ACCIONES ("analizando 30
      valores en lote", "Iniciando nuevo ciclo de revision." con el punto pegado) que no
      coincidían con las variantes de CRIPTO ("...criptomonedas en lote...", "...revision
      CRIPTO." con una palabra de mercado antes del punto). Se generalizan a fragmentos sin el
      número/mercado fijo ("en lote", "Iniciando nuevo ciclo de revision" sin punto) y se añade
      "hasta la siguiente revision", que no estaba en absoluto en la lista de Alpaca.

## Notificaciones de compra/venta en varias líneas, con tiempo abierta (sept. 2026)

Petición del usuario, a partir de una captura de las notificaciones reales de Telegram
("ordena un poco más la info del log. Y además, cuando pongas el mensaje de que se ha vendido,
dime desde cuándo lleva la posición abierta"):

- Las notificaciones de compra/venta (`notificar_telegram(...)`, en los 6 puntos donde se
  llamaba con un párrafo denso en una sola línea, en cada bot) pasan a varias líneas
  (`formatear_notificacion_compra()`/`formatear_notificacion_venta()`, nuevas en `bot_alpaca.py`
  y `bot_completo.py`): Ticker, Cantidad, Precio, Total y (en las ventas) Beneficio, cada uno en
  su propia línea.
- Las ventas incluyen además cuánto llevaba abierta la posición, en el mismo formato "abierta
  desde DD MES, Xh Ymin" que ya se usa en `/cartera`.
- En `bot_alpaca.py` esto reutiliza el mismo mecanismo que `cartera_alpaca.py` (recorrer el
  historial, acumulando con cada COMPRA y descontando con cada VENTA, filtrando por el mismo
  modo REAL/PAPER que ahora mismo — mismo bug que ya se corrigió ahí, evitado aquí desde el
  principio).
- En `bot_completo.py`/IBKR **no** hace falta reimplementar ese recorrido: ya existía
  `registrar_apertura_de_posicion()`/`obtener_apertura_registrada()` (un registro aparte,
  `historial_compras.json`, usado hasta ahora solo por `generar_resumen_cierre_mercado()`), así
  que las notificaciones de venta simplemente lo reutilizan.

Ejemplo (Alpaca):
```
🔴 VENTA PARCIAL <b>T</b>
Cantidad: 0,4340 acciones
Precio: 26,71 USD
Total: 11,59 USD
Beneficio: +1,07% (+0,12 USD) (abierta desde 08 SEP, 6d 23h)
```

**Actualización (24 sept. 2026, petición del usuario)**: el "Beneficio" de las ventas ahora
incluye también el importe en dinero, no solo el %, en ambos bots — `formatear_notificacion_
venta()` recibe un nuevo parámetro `beneficio_usd`/`beneficio_moneda` (calculado por cada llamador
a partir de `cantidad_ejecutada * (precio_real - coste_medio)`, restando la comisión total en los
casos donde aplica — cripto en Alpaca, todo en IBKR). En IBKR el importe se muestra en la divisa
de la propia posición (USD/HKD/KRW/EUR...), igual que ya hacía la línea "Total".

## Comprobación periódica de historial incompleto (sept. 2026, bug real: compra de T no registrada)

**Caso real**: una compra REAL de T se ejecutó de verdad en Alpaca (confirmado con el extracto
de "Activity" de la propia Alpaca) pero nunca quedó registrada en
`historial_operaciones_alpaca.json` — probablemente porque la orden tardó en confirmarse como
"filled" más de lo que espera el bot antes de rendirse. El beneficio mostrado en las ventas
seguía siendo correcto (se calcula con el precio medio en tiempo real de la propia Alpaca, no
con el historial), pero el hueco en el historial solo se descubrió días después, mirando la
tabla a mano.

En vez de perseguir esa condición de carrera exacta (difícil de reproducir), se añadió una
comprobación periódica en **ambos bots**:

- `bot_alpaca.py`: `verificar_historial_completo()`, cada `INTERVALO_REVISION_HISTORIAL_SEGUNDOS`
  (30 min). Compara, para cada posición abierta en Alpaca, la cantidad real contra la cantidad
  neta (compras menos ventas, mismo modo REAL/PAPER) que explica el historial local.
- `bot_completo.py`/IBKR: `verificar_historial_completo(ib)`, mismo intervalo. Compara cada
  posición abierta en IBKR (agrupando por `clave_historial(mercado, ticker)`, vía
  `mercado_de_posicion()`) contra `historial_operaciones_ibkr.json`. Aquí no hace falta filtrar
  por modo REAL/PAPER: esa distinción la da el puerto de `ib.connect()` (paper trading usa un
  puerto distinto), no un campo del historial.

Si la cantidad real es mayor que la que explica el historial, se avisa por Telegram
(`⚠️ Historial incompleto: TICKER`), una sola vez por ticker (o ticker+mercado en IBKR) mientras
el hueco siga abierto — se resetea solo si la posición se cierra o el historial se pone al día.

**Actualización (23 sept. 2026)**: al activar esta comprobación en Alpaca, tras un reinicio del
bot se descubrió que el hueco afectaba a **muchos más tickers** de los que se pensaba (T, WMT,
SMCI, CVX, META, AAPL, GOOGL, XOM, QCOM, INTC, C, DIS, WFC, y varios de cripto con diferencias
minúsculas de redondeo). Además, como la lista de "ya avisado" vivía solo en memoria, cada
reinicio del bot volvía a soltar TODOS los avisos pendientes de golpe.

Petición del usuario ("que el bot coja los datos de Alpaca/IBKR"): en vez de solo avisar, la
función **autocorrige** el historial insertando una operación sintética (marcada con un campo
`nota`, para distinguirla de una operación real) que cierra exactamente la diferencia:
- Si la cuenta tiene MÁS de lo que el historial explica → COMPRA sintética.
- Si tiene MENOS (incluida una posición ya cerrada del todo) → VENTA sintética.

El precio de la operación sintética usa el precio **en vivo** de la posición si sigue abierta
(`Position.current_price` en Alpaca; IBKR no expone un precio en vivo barato en el objeto de
posición, así que ahí siempre se usa el último precio conocido) o, si ya no hay posición
abierta, el **último precio conocido de ese ticker en el propio historial** (mejor aproximación
disponible — nunca hay forma de saber el precio real de una operación que nunca se registró). Al
corregir la cantidad en el momento, el hueco no reaparece en el siguiente ciclo — ya no hace
falta ninguna lista de "ya avisado" (se ha eliminado `_TICKERS_AVISADOS_HISTORIAL_INCOMPLETO`/
`_CLAVES_AVISADAS_HISTORIAL_INCOMPLETO`).

Nota importante: esto **no inventa un beneficio/pérdida real** — las operaciones sintéticas no
llevan `beneficio_pct`, y el P/L en vivo de `/cartera` sigue viniendo siempre del precio medio
real de Alpaca/IBKR, nunca del historial. Solo se corrige la *cantidad* para que el historial
vuelva a ser internamente consistente (afecta a "abierta desde" y a los totales de `/hoy`/
`/semana`, no al dinero).

**Actualización (30 sept. 2026)**: el usuario preguntó por una fila de `/hoy` con círculo gris
(⚪) y "N/D" en % y USD (caso real: una VENTA sintética de LINK/USD) — confuso porque parecía una
venta real sin datos. `formatear_operaciones_cerradas()` (en ambos `cartera_*.py`) ahora detecta
el campo `nota` (que solo llevan las operaciones sintéticas) y muestra `[ajuste automático]` en
vez de `N/D`, para que quede claro de un vistazo que no es una operación real.

## Cooldown de recompra tras una venta total (sept. 2026, bug real: META/TSLA recomprados al mismo precio)

**Caso real** (Alpaca, 23 sept. 2026): el bot vendía una posición completa y, en el mismo ciclo o
el siguiente, la recompraba casi al mismo precio (o ligeramente peor) — y después el precio
bajaba, dejando la recompra en pérdidas. Causa: la venta (trailing stop, o "2 velas de 5min
bajistas") y la compra (alineación de varias temporalidades, que tolera que solo una temporalidad
corta esté en contra) son sistemas independientes que pueden solaparse por el mismo motivo de
fondo — no es un bug de cálculo, las dos reglas nunca se pensaron juntas.

**Solución, en ambos bots**: cooldown de `COOLDOWN_RECOMPRA_MINUTOS` (**15 min**, decisión del
usuario) tras una venta TOTAL, saltado solo si el precio ya subió lo suficiente desde la venta
(`UMBRAL_RECOMPRA_TRAS_VENTA_ACCIONES_PCT = 0.5`, `UMBRAL_RECOMPRA_TRAS_VENTA_CRIPTO_PCT = 1.0`)
— así no se pierde una subida real, solo se bloquea la recompra "boba" al mismo precio o peor.

- `bot_alpaca.py`: `registrar_venta_total(ticker, precio)` (llamado justo tras confirmar una
  VENTA_TOTAL con precio real conocido, en vez de `cerrar_seguimiento_venta()` directamente)
  anota `_ultima_venta_total[ticker] = {fecha_hora, precio}`. `puede_comprar_tras_venta(ticker,
  precio_actual)` se consulta al principio del bucle de señales de compra (acciones y cripto,
  distinguidas por `es_cripto(ticker)`).
- `bot_completo.py`/IBKR: misma lógica, pero la clave es `clave_historial(mercado, ticker)`
  (`"MERCADO:TICKER"`) en vez de solo el ticker, y el umbral de cripto se decide mirando si la
  clave empieza por `"CRYPTO:"`.

En ambos casos, el estado se persiste en `ARCHIVO_ESTADO_VENTA` (igual que el trailing stop,
sobrevive a reinicios), y la poda genérica de posiciones ya cerradas (sin precio/hora fiable de
venta, podría ser una venta manual fuera del bot) sigue usando `cerrar_seguimiento_venta()`
directamente, sin anotar cooldown.

## Efectivo disponible en /cartera y avisos de caída por umbral (sept. 2026)

Dos peticiones del usuario, implementadas en **ambos bots**:

1. **Efectivo disponible**: "quiero que el bot me avise también del cash que hay disponible
   para invertir". Se añade una línea `Efectivo disponible: X USD/EUR` al final de `/cartera`
   (`formatear_posiciones_abiertas()`, tanto texto plano como HTML) y al resumen diario
   automático que ya se manda por Telegram — reutilizando `obtener_efectivo_disponible_usd()`
   (Alpaca) / `obtener_fondos_disponibles_usd(ib)` (IBKR), que ya existían para el propio bucle
   de compras. En IBKR se convierte a EUR con `valor_en_eur()` para cuadrar con el resto de
   importes que muestra `/cartera` ahí.
2. **Avisos de caída por umbral**: "que me avise con un mensaje cuando una posición haya bajado
   más de un 3,5%, un 5%, un 6,5% y un 8%". `UMBRALES_AVISO_CAIDA_PCT = [-3.5, -5.0, -6.5, -8.0]`
   y `verificar_umbral_caida()` (llamada en cada ciclo de `revisar_ventas()`/
   `revisar_ventas_cripto()`, para TODAS las posiciones, no solo las que van a venderse) avisan
   por Telegram la PRIMERA vez que el beneficio neto de una posición cruza cada umbral — es
   puramente informativo, no afecta a ninguna decisión de compra/venta (el trailing stop sigue
   siendo el único mecanismo que actúa de verdad). El estado (`_umbrales_caida_avisados`, clave
   -> lista de umbrales ya avisados) se persiste en `ARCHIVO_ESTADO_VENTA` igual que el resto del
   trailing stop, y se olvida en `cerrar_seguimiento_venta()` cuando la posición se cierra del
   todo — si se vuelve a comprar el mismo valor más adelante, los avisos empiezan de cero. Si el
   precio recupera y vuelve a caer por debajo del mismo umbral sin que la posición se haya
   cerrado, NO se repite el aviso.

## Cosas que NO son bugs (para no perder tiempo re-investigándolas)

- **`Error 10349` ("Order TIF was set to DAY based on order preset")**: aviso rutinario y
  benigno de IBKR. El texto de log que lo acompaña (`Canceled order: Trade(...)`) muestra
  un estado `Cancelled` **transitorio**, no el resultado final. Confirmado con múltiples
  muestras en producción: casi siempre la orden acaba `Filled` segundos después.
- **`Error 1100` / `Error 1102`**: pérdida/recuperación de conectividad entre IBKR y
  TWS/Gateway. El bot se recupera solo la mayoría de las veces (reconexión automática).
  Si persiste (timeouts de datos durante horas), puede hacer falta reiniciar TWS/Gateway
  manualmente, no solo el script de Python (se comprobó que reiniciar solo el script no
  arregla una caída de los market data farms).
- **Ráfagas de `Error handling fields... KeyError` con traceback de `ib_async`**: fallo
  interno de la librería al recibir respuestas tardías de peticiones antiguas tras una
  reconexión. No rompe el bot, es ruido.
- **`Warning 2161`**: control regulatorio de IBKR que limita el precio inicial de órdenes
  a mercado agresivas en Corea. Informativo, no accionable.

## Decisiones explícitas del usuario (no cambiar sin preguntar)

- Ciclo cada 4 minutos (pidió esto explícitamente; 3 minutos se desaconsejó por el tamaño
  de las listas de valores).
- Venta por MACD bajista: a mercado, no límite.
- Regla de compra: atajo de "4 cortas alcistas" compra directo.
- Si una orden se cancela de verdad (no el aviso benigno), **no se reintenta automáticamente**
  — se deja que el siguiente ciclo (4 min después) reevalúe la señal desde cero.

## Migrar el bot de IBKR a un servidor en la nube (sept. 2026, petición del usuario)

Petición del usuario: dejar de depender de que el PC esté encendido para tener corriendo
`bot_completo.py`, `telegram_bot_ibkr.py`, IB Gateway y el vigilante externo. Se decide empezar
por mover **`bot_completo.py` + `telegram_bot_ibkr.py`** al mismo servidor EC2 que ya usa
Alpaca (como servicios nuevos, separados de los de Alpaca) — IB Gateway se queda de momento en
el PC, será el siguiente paso.

### Cambios en el código (ya hechos)

1. **`IBKR_HOST`** (nueva variable de entorno en `bot_completo.py`, por defecto `127.0.0.1`):
   antes la conexión a IB Gateway estaba fija a `127.0.0.1` en 4 sitios (`bot_completo.py` x2,
   `cartera_ibkr.py`, `telegram_bot_ibkr.py`), asumiendo que todo corría en la misma máquina que
   IB Gateway. Ahora se puede apuntar a la IP del PC (o la de un futuro servidor que aloje IB
   Gateway) sin tocar código — solo hay que poner `IBKR_HOST=<ip-del-pc>` en el `.env` del
   servidor en la nube. `cartera_ibkr.py` y `telegram_bot_ibkr.py` leen `bot.IBKR_HOST`, no
   tienen su propia variable.
2. **Parada limpia compatible con `systemd`**: `bot_completo.py` registra un manejador de
   `SIGTERM` (`_manejar_sigterm()`) que simplemente crea el mismo archivo de señal que ya usa
   `/parar` (`ARCHIVO_DETENER`) — así, `systemctl stop bot-ibkr` dispara la misma parada
   cooperativa de siempre (el bucle principal la ve en su siguiente vuelta, máx. 30s, sin
   interrumpir una orden a medio colocar) en vez de que systemd mate el proceso de golpe tras su
   timeout. En Windows esta señal nunca llega, así que no cambia nada ahí.
3. **`telegram_bot_ibkr.py` funciona en los DOS entornos** (`EN_LINUX = platform.system() !=
   "Windows"`, detectado automáticamente):
   - **Windows** (como hasta ahora): `run.bot.bat` + archivo de PID + archivo de señal de
     parada, sin systemd. `/actualizar` sigue en DOS PASOS (parar y esperar confirmación manual
     con `/estado` + `/arrancar`) porque ahí parar no es atómico.
   - **Linux** (nuevo): usa `systemctl` para `bot-ibkr`, igual que `telegram_bot.py`/Alpaca —
     `/estado`, `/arrancar`, `/parar` son directos y atómicos, y `/actualizar` reinicia
     `bot-ibkr` con `systemctl restart` (sin la espera de 30-60s de Windows) y programa además
     el reinicio diferido de su propio servicio (`telegram-bot-ibkr`), igual que
     `_reiniciar_telegram_bot_diferido()` en Alpaca.

### Desplegar en el servidor (pendiente de hacer)

1. Clonar el repo en el EC2 (o reutilizar el checkout de Alpaca si están en la misma máquina,
   pero en una carpeta separada — no mezclar los `.env`, el historial ni los archivos de estado
   de los dos bots).
2. Variables de entorno nuevas en el `.env` de IBKR: `IBKR_HOST=<ip-o-hostname-del-pc>`,
   además de `TELEGRAM_BOT_TOKEN`/`TELEGRAM_CHAT_ID` (puede ser el mismo bot de Telegram que
   Alpaca, o uno nuevo).
3. Sudoers, igual que Alpaca pero con los nombres de servicio de IBKR:
   ```bash
   sudo visudo -f /etc/sudoers.d/telegram-bot-ibkr
   ```
   ```
   ubuntu ALL=(ALL) NOPASSWD: /usr/bin/systemctl start bot-ibkr, /usr/bin/systemctl stop bot-ibkr, /usr/bin/systemctl restart bot-ibkr, /usr/bin/systemctl restart telegram-bot-ibkr
   ```
4. Servicio systemd de `bot_completo.py` (`/etc/systemd/system/bot-ibkr.service`):
   ```ini
   [Unit]
   Description=Bot de trading IBKR
   After=network.target

   [Service]
   Type=simple
   User=ubuntu
   WorkingDirectory=/home/ubuntu/IBKR
   EnvironmentFile=/home/ubuntu/IBKR/.env
   ExecStart=/home/ubuntu/IBKR/venv/bin/python /home/ubuntu/IBKR/bot_completo.py
   Restart=always
   RestartSec=10

   [Install]
   WantedBy=multi-user.target
   ```
5. Servicio systemd de `telegram_bot_ibkr.py` (`/etc/systemd/system/telegram-bot-ibkr.service`):
   igual que el de arriba, pero `ExecStart=.../python /home/ubuntu/IBKR/telegram_bot_ibkr.py`.
6. `sudo systemctl daemon-reload && sudo systemctl enable bot-ibkr telegram-bot-ibkr && sudo systemctl start bot-ibkr telegram-bot-ibkr`.

### Configurar IB Gateway/TWS para aceptar conexiones remotas (pendiente de hacer, en el PC)

Por defecto IB Gateway/TWS solo acepta conexiones desde `127.0.0.1` (la misma máquina). Para que
`bot_completo.py` en la nube pueda conectarse desde fuera:

1. En IB Gateway/TWS: **Configure → Settings → API → Settings**.
2. Marcar **"Enable ActiveX and Socket Clients"** (ya debería estar marcado, es lo que usa el
   bot ahora mismo en local).
3. **Desmarcar** "Allow connections from localhost only" (si está marcada, es la que bloquea
   todo lo que no sea `127.0.0.1`).
4. En **"Trusted IPs"**, añadir la IP pública **fija** del servidor EC2 (si el EC2 no tiene IP
   elástica/fija asignada, asignar una — una IP que cambie en cada reinicio del servidor rompería
   esto silenciosamente). **No dejar el campo vacío ni poner un rango amplio** — la API de IBKR
   no tiene autenticación propia más allá de esta lista de IPs, así que es el único control de
   acceso real.
5. En el router/firewall del PC: abrir (redirigir) el puerto de la API (4002 para el Gateway de
   paper, 4001 para real — el bot usa 4002 ahora mismo) hacia el PC, **solo permitiendo la IP del
   EC2** si el router lo permite (no abrirlo a todo internet).
6. Reiniciar IB Gateway/TWS para que los cambios de "Trusted IPs" surtan efecto.
7. Probar la conexión desde el EC2 antes de mover nada más: con `IBKR_HOST` puesto a la IP
   pública del PC, ejecutar `python3 cartera_ibkr.py` en el EC2 y comprobar que devuelve las
   posiciones reales sin error de conexión.

**Riesgo a tener en cuenta**: expones el puerto de trading de IBKR a internet (aunque
restringido a una IP). Si la IP pública del PC cambia (router doméstico sin IP fija) o la del EC2
cambia, la conexión se corta con un error claro (no en silencio) — pero conviene revisarlo si
algo deja de funcionar tras un corte de luz/reinicio del router.

## Bug real: compra a posteriori registraba la cantidad ESTIMADA, no la REAL (oct. 2026)

Caso real detectado por el usuario: una COMPRA de NVDA se notificó por Telegram con 0,1628
acciones, pero más tarde `verificar_historial_completo()` tuvo que corregir el historial porque
Alpaca tenía realmente 0,3851 acciones — un hueco de 0,2223 que solo se descubrió horas después
(y con un precio aproximado, el de mercado en ese momento, no el precio real de esa compra).

**Causa raíz**: cuando el estado de una orden de COMPRA no confirma `filled`/`Filled` a tiempo
pero `verificar_orden_no_confirmada()` (Alpaca) / `verificar_posicion_tras_orden_no_confirmada()`
(IBKR) detecta que la posición sí aumentó de verdad, el código antiguo seguía llamando a
`obtener_ejecucion_real(trade.id, ...)` (Alpaca) o leía `trade.orderStatus.filled` (IBKR) para
saber cuánto se había comprado — pero es el **mismo** `trade.id`/orden cuyo estado ya sabemos que
no es fiable en esa rama, así que su cantidad de ejecución también podía ser poco fiable (null,
o un fill parcial) y el código caía en la cantidad ESTIMADA antes de colocar la orden
(`importe_a_usar / precio_actual`), no en la cantidad REALMENTE ejecutada.

Es el mismo problema que `_registrar_venta_a_posteriori()` ya resolvía correctamente en el lado
de las ventas (usa la diferencia real de posición, no el id de la orden) — pero el lado de las
compras nunca tuvo el mismo tratamiento.

**Fix** (`bot_alpaca.py` y `bot_completo.py`, acciones y cripto en ambos): en la rama "no
confirmada a tiempo pero la posición sí cambió", la cantidad que se registra en el historial y se
notifica por Telegram es ahora `cantidad_tras_compra - cantidad_antes_compra` (la diferencia real
de posición, igual que en las ventas), usando el precio de referencia (`precio_actual`/
`precio_compra_cripto`) como mejor aproximación disponible al precio real de ejecución (no hay
forma de saberlo con certeza en esta vía, igual que en las ventas a posteriori). El mensaje de
Telegram incluye el mismo sufijo `[confirmado a posteriori: el estado de la orden no fue
fiable]` que ya se usaba en las ventas, para que quede claro que es una aproximación.
`formatear_notificacion_compra()` (ambos bots) gana un parámetro `sufijo` opcional para esto.

Con el fix, este hueco ya no debería producirse — la compra queda bien registrada en el momento,
sin depender de que `verificar_historial_completo()` lo detecte y corrija horas después con un
precio aproximado. Test de regresión en `tests/test_bot_alpaca.py` (caso WMT, cantidad estimada
deliberadamente distinta de la cantidad real de la posición tras la orden).

## Atajo de compra: 1 hora añadida a NOMBRES_CORTAS_ATAJO (oct. 2026)

Contexto: con `/cartera` mostrando casi todas las posiciones en rojo durante una semana de
caída generalizada del mercado, el usuario sospechó que la señal de entrada compraba en
momentos subóptimos (no un tema de stop-loss, sino de "no entrar en el momento óptimo").

**Causa identificada**: el atajo rápido de `decidir_senal()` (`bot_alpaca.py`) /
`analizar_activo()` (`bot_completo.py`) solo exigía que las 4 temporalidades MÁS rápidas
(1min, 5min, 15min, 30min) estuvieran alcistas, dejando **1 hora completamente fuera** —
la única temporalidad "puente" entre el ruido de minutos y la tendencia real del día/semana.
En una semana con tendencia bajista de fondo, 1min-30min cruzan a alcista constantemente por
simples rebotes de ruido; el atajo compraba igual con solo que día/semana no estuvieran
explícitamente en contra.

**Fix**: `NOMBRES_4_CORTAS` renombrada a `NOMBRES_CORTAS_ATAJO` y ampliada a 5 temporalidades
(incluye "1 hora"), en ambos bots.

**Alcance real del fix (importante, para no sobreestimarlo)**: el resultado final de
`decidir_senal()` con "1h bajista pero día/semana CONOCIDOS y alcistas" **no cambia** — sigue
siendo COMPRA, pero ahora a través de la excepción independiente de "1 de 7 en contra y es
una temporalidad corta" (retroceso normal, ya aceptada por el usuario en sept. 2026), no del
atajo. Donde el fix SÍ cambia el resultado es en el caso combinado: 1h bajista **y además**
falta el dato de una temporalidad larga (`None`, p.ej. un fallo puntual al pedir las velas
semanales) — antes el atajo disparaba igualmente (se evalúa ANTES que la comprobación de
datos faltantes), comprando sin haber podido confirmar ninguna tendencia de fondo; ahora cae
correctamente en `SIN_DATOS`. Es una mejora real pero más acotada de lo que podría parecer a
primera vista — no evita, por sí sola, comprar durante un rebote de ruido de corto plazo
mientras 1h ya está claramente bajista y día/semana SÍ tienen datos (ese caso sigue
permitiéndose a propósito, por la regla de "retroceso normal").

Tests de regresión en `tests/test_bot_alpaca.py` y `tests/test_bot_completo.py` (casos:
1h bajista con largas conocidas -> COMPRA igual pero por otro camino; 1h bajista + larga sin
dato -> SIN_DATOS, antes compraba a ciegas).

## Bug real: "abierta desde" anclaba la fecha de un ajuste automático, no la de la compra real (oct. 2026)

Caso real detectado por el usuario: `/cartera` mostraba T, WMT y XOM como "abierta desde 24 SEP",
pero al reconstruir el historial real de Alpaca (pedido por SSH al servidor) se confirmó que:
- T se compró de verdad el **15 sept** (0,867953083 acciones) — una compra que nunca se registró en
  el historial local (el bug ya conocido de "compra de T no registrada", documentado más arriba).
- El 24 sept corrió `verificar_historial_completo()`, detectó el hueco (Alpaca tenía la posición,
  el historial no la explicaba) y lo reconcilió con una **COMPRA sintética** (marcada con `"nota"`)
  usando el precio de mercado **de ese día**, no el precio/fecha real de la compra original.
- `_fecha_apertura_posicion()` (`cartera_alpaca.py`) / `_texto_apertura_desde()` (`bot_alpaca.py`) /
  `_fecha_apertura_posicion()` (`cartera_ibkr.py`) trataban esa COMPRA sintética igual que una
  compra real al recorrer el historial — si era la que hacía que `cantidad_actual` pasara de ~0 a
  positivo, su fecha se usaba como "apertura", anclando el display a la fecha de la CORRECCIÓN
  (24 sept) en vez de la fecha real de la compra (15 sept) — 9 días de diferencia en este caso.

**Fix** (los 3 sitios): si la COMPRA que "abre" la racha actual tiene `"nota"` (es un ajuste
automático, no una operación real ejecutada por el bot), NO se usa su fecha como apertura — se deja
`fecha_apertura` en `None` (desconocida) en vez de anclarla a una fecha equivocada. Su cantidad SÍ
se sigue sumando con normalidad (sigue siendo necesaria para rastrear cuándo la posición se cierra
del todo); solo cambia si esa compra concreta cuenta como "apertura fiable" para el display. Con
`fecha_apertura is None`, el código existente ya omite la línea de "abierta desde" en vez de
mostrar nada (mismo comportamiento que cuando no hay ninguna compra previa registrada).

Nota: el usuario preguntó si en vez de esto `/cartera` podría pedirle la fecha de apertura
directamente a Alpaca — no es posible, la API de posiciones de Alpaca no expone ningún campo de
"fecha de apertura", solo cantidad y precio medio actuales; por eso el bot siempre lo ha calculado
reconstruyendo su propio historial.

Tests de regresión en `tests/test_bot_alpaca.py`, `tests/test_cartera_alpaca.py` y
`tests/test_cartera_ibkr.py` (COMPRA con `"nota"` que abre la racha -> no se muestra "abierta
desde", en vez de una fecha equivocada).

## Revisión general de bugs (oct. 2026) — dos fallos reales con impacto en dinero

Tras varios casos reales reportados por el usuario (WMT, T, MA con fechas de "abierta desde"
mal calculadas, algunas por ajustes automáticos que no correspondían a ningún hueco real —
confirmado comparando con el extracto real de Activity de Alpaca vía SSH), se pidió una
revisión general del código en busca de más bugs. Se encontraron y arreglaron dos:

### 1. El límite de exposición total en cripto no se actualizaba bien dentro del mismo ciclo

**Alpaca** (`revisar_compras_cripto()`): `exposicion_cripto_actual_usd` solo se incrementaba en
la rama "la orden no confirmó 'filled' a tiempo", y además fuera de la comprobación de si de
verdad se compró algo. Si la compra se ejecutaba con normalidad (`estado == "filled"`, el caso
habitual), el contador nunca se actualizaba — dos señales de compra cripto en el mismo ciclo
podían superar juntas el límite del 20% sin que el bot lo detectara, porque la segunda veía el
valor de ANTES de la primera compra.

**IBKR** (compras CRYPTO en `revisar_compras()`): mismo problema por otra vía — `posiciones_actuales`
se pide una sola vez al principio del ciclo y nunca se refresca, así que
`calcular_exposicion_total_cripto_usd(posiciones_actuales)` da siempre el mismo valor dentro del
ciclo, aunque ya se hayan comprado otras criptos.

**Fix**: en ambos bots, se lleva aparte el importe ya comprado de cripto en ESTE ciclo
(`exposicion_cripto_ya_comprada_este_ciclo_usd` en IBKR; incremento directo de
`exposicion_cripto_actual_usd` en Alpaca) y se suma al cálculo de exposición, actualizándose tras
CADA compra real (ambas ramas: filled y confirmada a posteriori), con la cantidad realmente
comprada. Tests de regresión: 2 señales de cripto en el mismo ciclo, cada una por debajo del
límite pero juntas por encima -> solo se coloca 1 orden.

### 2. `verificar_historial_completo()` se fiaba de una única lectura de posiciones

Caso real: WMT recibió una corrección automática el 24 sept sin que hubiera ningún hueco real —
confirmado comparando con el extracto de Activity de Alpaca de esas fechas (sin ninguna
operación de WMT), lo que hizo que "abierta desde" mostrara una fecha equivocada 9 días después
(ver sección "Bug real: 'abierta desde' anclaba la fecha de un ajuste automático..." más abajo).
La función se fiaba de una ÚNICA lectura de `obtener_posiciones()`/`ib.positions()` antes de
corregir de forma permanente — si esa lectura puntual del bróker era transitoriamente
inconsistente, el hueco detectado era falso pero se corregía igual.

**Fix** (ambos bots): se exige que el MISMO hueco (mismo ticker/clave, diferencia de cantidad
prácticamente igual) se vea en DOS comprobaciones SEGUIDAS (~30 min aparte, el intervalo que ya
tenía configurado) antes de corregir. La primera vez solo se anota como pendiente
(`_huecos_pendientes_confirmacion`), sin tocar el historial ni avisar por Telegram. Un hueco real
(como el de T, con una compra que de verdad faltó por registrar) sigue corrigiéndose, con un
ciclo de retraso; uno transitorio desaparece solo en la siguiente comprobación y nunca llega a
corregirse. Tests de regresión en ambos bots: hueco que se confirma en 2 comprobaciones ->
corrige; hueco que desaparece en la 2a comprobación -> nunca corrige.

### Caso MA (oct. 2026): no todas las correcciones automáticas son falsos positivos

A diferencia de WMT, al investigar MA (compra sintética 0,0467 el 14 oct) se confirmó que SÍ
había un hueco real: antes de esa fecha no existía ninguna compra REAL de MA en el historial
(las 11 compras de principios de sept. son de una época de pruebas en PAPER, correctamente
excluidas del cálculo REAL), así que Alpaca tenía de verdad esas acciones sin que el historial
las explicara — el mismo tipo de fallo original (compra ejecutada que nunca se registró), no un
falso positivo. El fix del punto 2 no "arregla" este tipo de hueco real (sigue corrigiéndose,
solo con un ciclo de retraso) — está pensado para evitar corregir con datos transitorios, no
para dejar de corregir huecos reales.

## Revisión de la lógica de venta (oct. 2026) — dos bugs reales con impacto en dinero

Revisión dedicada a la lógica de venta (trailing stop, salida parcial/scale-out), pedida por el
usuario tras la revisión general anterior. Dos bugs reales encontrados y arreglados en ambos bots:

### 1. El scale-out se podía quedar bloqueado para siempre si la primera orden no se ejecutaba

`decidir_accion_venta()` marcaba `_scale_out_realizado.add(clave)` en el momento de **decidir**
la venta parcial, antes incluso de colocar la orden — el propio código ya documentaba que las
órdenes IOC/DAY de venta a veces no llegan a ejecutarse ese ciclo si el precio se mueve rápido,
pero nada revertía la marca si la orden no se ejecutaba. Resultado: si el primer intento de
scale-out fallaba, `decidir_accion_venta()` nunca volvía a proponer `VENTA_PARCIAL` para esa
posición — el "asegurar el 50% de la ganancia" quedaba desactivado en silencio para siempre, con
todo el beneficio dependiendo solo del trailing stop normal.

**Fix**: `decidir_accion_venta()` ya NO marca `_scale_out_realizado` al decidir — solo lo hace el
llamador (`revisar_ventas()`/`revisar_ventas_cripto()`), mediante la nueva función
`marcar_scale_out_realizado(clave)`, y SOLO tras confirmar que la venta parcial se ejecutó de
verdad (rama `filled`, o la rama "confirmada a posteriori" si `_registrar_venta_a_posteriori()`
devuelve `True`). Si la orden no se ejecuta, la posición queda disponible para reintentar el
scale-out en el siguiente ciclo. `_registrar_venta_a_posteriori()` (ambos bots) ahora devuelve
`True`/`False` según si registró una venta real, en vez de no devolver nada.

### 2. La venta parcial en HK/KR no redondeaba al lote mínimo del exchange

Al comprar, el bot sí consulta `obtener_incremento_lote()` para respetar los lotes fijos de Hong
Kong (p.ej. múltiplos de 100 acciones). Pero la venta parcial calculaba `int(cantidad * 0.5)` sin
ningún redondeo al incremento del exchange — una posición de 1430 acciones (lotes de 100) daría
una venta parcial de 715, que no es múltiplo de 100 y probablemente IBKR la rechace.

**Fix** (`bot_completo.py`): para mercados no fraccionables (HK/KR), la cantidad parcial se
redondea hacia abajo al múltiplo de `sizeIncrement` más cercano (`obtener_incremento_lote()`),
igual que ya hace `redondear_a_incremento()` en cripto. Combinado con el bug #1 (ahora corregido),
una venta rechazada por este motivo ya no bloqueaba el scale-out para siempre tampoco.

Tests de regresión en ambos bots: orden de scale-out que no se ejecuta -> el siguiente ciclo SI
reintenta (antes se quedaba bloqueado); venta parcial en HK con una cantidad que daría un número
no múltiplo de 100 sin el fix -> la cantidad final SI es múltiplo del lote.

## Revisión de la lógica de compra (oct. 2026) — el cooldown de recompra se podía saltar sin protección de precio

Revisión dedicada a la lógica de compra (cooldown de recompra, límites de exposición, caja
disponible), pedida por el usuario tras las dos revisiones anteriores (verificación de
historial/exposición cripto, y lógica de venta). Un bug real confirmado en ambos bots; el resto
de puntos revisados (reserva optimista de caja y de `MAX_POSICIONES_ABIERTAS` dentro de un mismo
ciclo de `revisar_compras()`) ya estaban bien implementados.

### El bypass del cooldown de recompra se decidía con un precio ya desactualizado, sin proteger la compra

`puede_comprar_tras_venta()` existe para evitar "recomprar al mismo precio o peor justo después de
vender" — permite saltarse el cooldown si el precio actual ya subió lo suficiente sobre el precio
de venta. Pero la compra resultante, en sesión regular, era una **orden a mercado sin ningún
límite de precio** (`MarketOrderRequest`/`MarketOrder`) — a diferencia de las ventas, que ya se
habían cambiado a órdenes limitadas por este mismo motivo de slippage. Si el precio bajaba entre
la decisión y la ejecución, la compra podía acabar ejecutándose por debajo del precio de venta
original: exactamente la "recompra boba" que el cooldown existe para evitar, sin que nada lo
detectara ni lo impidiera.

**Fix**: `puede_comprar_tras_venta()` ahora devuelve un tercer valor, `bypass_cooldown` (`True`
solo cuando la compra se autoriza específicamente por el salto de precio del cooldown, no cuando
nunca hubo cooldown o expiró por tiempo). Cuando es `True`, la compra usa una orden **LIMITADA al
precio de la decisión** en vez de a mercado — mismo patrón ya usado para compras fuera de sesión
regular — acotando el peor caso al precio que justificó el bypass. No es una garantía matemática
de "nunca por debajo del precio de venta" (un límite de compra es un techo de precio, no un
suelo — para eso haría falta una orden stop, un cambio de arquitectura mayor que no se ha hecho
aquí), pero reduce mucho el margen de slippage frente a una orden a mercado sin ningún límite.

En IBKR, las compras de CRYPTO ya usaban órdenes limitadas siempre (`crear_orden_limitada_cripto()`)
y no necesitaban este fix; solo afectaba a acciones (US/HK/KR).

Tests de regresión en ambos bots: `puede_comprar_tras_venta()` marca `bypass_cooldown` correctamente
en cada caso, y `revisar_compras()` extremo a extremo confirma que la recompra tras el bypass usa
una orden limitada al precio de la decisión, no a mercado.

### Puntos revisados sin encontrar problema

- Reserva optimista de caja (`efectivo_disponible_usd`/`fondos_disponibles_usd`) y de
  `MAX_POSICIONES_ABIERTAS` dentro de un mismo ciclo: ya se descuentan/actualizan correctamente
  tras cada compra real, para que la siguiente señal del mismo ciclo vea los límites ya reducidos.
- El límite de exposición POR POSICIÓN INDIVIDUAL (`LIMITE_EXPOSICION_PCT`) no tiene el mismo tipo
  de bug que el límite TOTAL de cripto (cada ticker se procesa una sola vez por ciclo, no hay
  agregación entre señales que necesite refrescarse).
- Posible desfase de caja ENTRE el ciclo de cripto y el de acciones (llamadas separadas que corren
  una detrás de otra en el mismo paso del bucle): identificado como una hipótesis razonable pero
  no confirmada -dependería de latencia real de la API del bróker en reflejar un fill reciente,
  algo que no se puede verificar solo leyendo el código-, se deja anotado sin arreglar.

## Revisión del watchdog de congelación y recuperación tras caída/reinicio (oct. 2026)

Petición del usuario: seguir buscando la **causa raíz** de los huecos de historial de T (15
sept.) y MA (14 oct.) -ya mitigados con el debounce de `verificar_historial_completo()` de la
sección anterior, pero sin saber todavía POR QUÉ se producían esos huecos en primer lugar-.

### Bug real encontrado y corregido: `bot_alpaca.py` no tenía ningún manejador de `SIGTERM`

`bot_completo.py` (IBKR) ya tenía desde la migración a la nube un mecanismo de parada
cooperativa: un archivo de señal (`detener_bot.flag`/`ARCHIVO_DETENER`) que el bucle principal
comprueba entre ciclos, nunca a mitad de una orden, y un manejador de `SIGTERM` que crea ese
archivo en vez de dejar que el proceso muera de inmediato. `bot_alpaca.py` **no tenía nada de
esto** -se confirmó con un `grep` que no encontró ni una sola referencia a `SIGTERM` ni a
ningún mecanismo de parada cooperativa en todo el archivo-.

Esto importa porque `/actualizar` en `telegram_bot.py` (Alpaca) llama directamente a
`systemctl restart bot-alpaca`. `systemctl restart` manda primero `SIGTERM` y, si el proceso no
termina solo, lo mata por la fuerza tras un plazo de gracia. Sin un manejador, Python no hace
nada especial con `SIGTERM` por defecto: el proceso se termina en el acto, en cualquier punto en
el que estuviera el código en ese instante -incluido a mitad de registrar una compra/venta en el
historial, justo el tipo de corte que podía dejar una compra real ejecutada en el bróker sin su
entrada correspondiente en el historial local-. Esto coincide con el patrón observado: tanto T
como MA tenían compras reales sin registrar, y el usuario había pedido un `/actualizar` el mismo
día en ambos casos. Se confirma como la hipótesis de más alta confianza para la causa raíz de
estos huecos (no se puede demostrar con un 100% de certeza sin logs de systemd de ese instante
exacto, ya rotados, pero es la explicación que mejor encaja con la evidencia disponible).

**Fix**: se replicó en `bot_alpaca.py` el mismo mecanismo que ya tenía `bot_completo.py`:
`ARCHIVO_DETENER`, `peticion_de_parada_pendiente()`, `_manejar_sigterm()` (registrado con
`signal.signal(signal.SIGTERM, _manejar_sigterm)` en `main()`), un chequeo del flag al principio
de cada vuelta del bucle principal -nunca a mitad de una orden- que hace un `break` limpio y
borra el flag, y limpieza de un flag residual de una sesión anterior al arrancar. Con esto, un
`systemctl restart bot-alpaca` (lo que hace `/actualizar`) ahora espera a que termine el ciclo en
curso antes de cerrar, igual que ya pasaba en IBKR.

**Corrección de una nota anterior**: la sección de migración de IBKR a la nube (más arriba en
este documento) decía que en Alpaca el reinicio era "prácticamente sin ventana de riesgo" porque
para y arranca en el mismo comando `systemctl restart` -esa frase asumía, sin haberlo
comprobado, que el proceso se cerraba de forma ordenada; en realidad no había ningún manejador de
señal, así que la ventana de riesgo sí existía y es justo lo que se acaba de corregir aquí-.

### Otros hallazgos de esta revisión, evaluados y no priorizados

- **Carrera del propio `vigilante_congelacion()` con una orden a mitad de colocar**: ese hilo
  vigilante llama a `os._exit(1)` sin ninguna coordinación si el heartbeat lleva más de
  `UMBRAL_CONGELACION_SEGUNDOS` (20 min) sin actualizarse. En teoría podría cortar a mitad de una
  orden real, igual que el bug de `SIGTERM` de arriba. Pero el margen es mucho más amplio aquí
  (20 min vs. el límite de 10s de `esperar_estado_final_orden()` y el timeout de 30s de
  `HTTP_TIMEOUT_SEGUNDOS` en cada llamada a la API, con un `log()` -que refresca el heartbeat- en
  cada intento de orden), así que esta carrera exigiría una congelación real y prolongada del
  bot justo durante una orden, un caso mucho más raro que un reinicio rutinario por
  `/actualizar`. Se deja anotado como riesgo residual, no como causa probable de los huecos
  observados.
- **Sin reconciliación con el bróker al arrancar**: tras un reinicio (rutinario o por caída), el
  bot no compara el historial local contra las posiciones reales del bróker hasta el primer
  ciclo normal de `verificar_historial_completo()` -y con el debounce nuevo, hace falta que el
  hueco persista en 2 comprobaciones (~30-60 min) antes de corregirse-. Es una ventana más
  pequeña que el bug de `SIGTERM` ya corregido, pero sigue siendo un borde conocido sin arreglar
  en ambos bots.

Tests de regresión (ambos nuevos, en `test_bot_alpaca.py`): `peticion_de_parada_pendiente()`
devuelve `False` sin archivo de parada y `True` tras `_manejar_sigterm()`; `_manejar_sigterm()`
crea el archivo correctamente.

## Bug real encontrado y corregido: notificaciones de Telegram que desaparecen sin rastro (oct. 2026)

Caso real reportado por el usuario: a las 15:48 y 15:58 el bot compró WMT por un total de 90,08
USD, pero el `/cartera` de las 15:10 mostraba solo 14,76 USD de efectivo disponible -y entre
medias no había llegado ningún aviso de VENTA por Telegram-. El usuario confirmó contra el
Activity real de Alpaca (captura de pantalla) que sí hubo una venta real: **CVX, 0,420833095
unidades, +94,36 USD, a las 15:35:10** -exactamente el efectivo que faltaba, y justo antes de las
dos compras de WMT-. Esa venta nunca llegó como mensaje a Telegram.

**Causa**: `notificar_telegram()` solo capturaba excepciones de `requests.post()` (fallos de
RED: timeout, DNS, conexión caída). Pero si Telegram responde con un error PROPIO (HTTP 4xx/5xx
-mensaje mal formado para `parse_mode: HTML`, rate limit 429 por mandar varios avisos seguidos,
chat bloqueado...-), `requests.post()` **no lanza ninguna excepción por eso** -hay que comprobar
`response.ok`/`response.status_code` explícitamente, cosa que no se hacía-. Resultado: el aviso
se perdía sin dejar ni rastro, ni siquiera en el log del propio bot, mientras que la venta en sí
(ya ejecutada en el bróker, ya registrada en el historial local) seguía siendo 100% real.

**Fix** (idéntico en ambos bots, mismo código duplicado): `notificar_telegram()` ahora comprueba
`respuesta.ok` tras el `requests.post()` y, si Telegram rechazó el mensaje, lo registra en el log
con el código HTTP y el cuerpo de la respuesta (aunque sigue sin lanzar excepción hacia el
llamador, que era el comportamiento buscado a propósito -no interrumpir el ciclo de trading por
un fallo de notificación-). No recupera avisos ya perdidos, pero a partir de ahora un fallo de
este tipo queda visible en `/log` en vez de desaparecer en silencio.

## Bug real encontrado y corregido: el propio fix de SIGTERM rompió el timeout de /actualizar (oct. 2026)

Efecto colateral real, visto en producción justo al desplegar el fix de SIGTERM de más arriba: el
usuario ejecutó `/actualizar` y Telegram respondió "Código actualizado, pero falló el reinicio de
bot-alpaca: ... TimeoutExpired: Command ['sudo', 'systemctl', 'restart', 'bot-alpaca'] timed out
after 20 seconds".

**Causa**: `ejecutar_systemctl()` en `telegram_bot.py` llamaba a `subprocess.run(...,
timeout=20)`. Antes del fix de SIGTERM, `systemctl restart` mataba el proceso viejo al instante
(sin manejador, moría en el acto) y arrancaba el nuevo enseguida, así que 20s sobraba de sobra.
Con el apagado cooperativo nuevo, el proceso viejo puede tardar hasta un ciclo completo
(`INTERVALO_SEGUNDOS` = 130s) en salir limpiamente -es exactamente el comportamiento buscado,
pero rompe el timeout, que ya era demasiado corto antes de que eso importara-. El reinicio seguía
completándose bien de fondo (el repo ya estaba actualizado, como se ve en la respuesta), pero el
mensaje de error confundía al usuario.

**Fix**: `timeout_segundos = 20 if accion == "start" else 160` -`start` no tiene que esperar
ningún apagado cooperativo, se queda rápido; `stop`/`restart` (los que SÍ pueden esperar un ciclo
completo) suben a 160s, con margen sobre los 130s de `INTERVALO_SEGUNDOS`-.

## Ajuste de MARGEN_ORDEN_LIMITADA_VENTA_PCT: 0.2% -> 0.15% (oct. 2026)

Petición del usuario, a raíz de revisar un caso real: una venta de CVX (3 días en cartera, apenas
se movió de precio) acabó con un beneficio casi nulo (+$0.03, +0,03%) pese a que la decisión de
vender exigía al menos un 0,5% de beneficio. La causa no es un bug -la venta usa a propósito una
orden LIMITADA, no a mercado, para no vender nunca por debajo del límite fijado (ver el bug real
de sept. 2026 con META/SMCI que motivó ese cambio, más arriba en este documento)-, pero si la
orden tarda uno o varios ciclos en rellenarse, el precio real de ejecución puede quedar bastante
por debajo del precio que había cuando se decidió vender, comiéndose buena parte del margen.

Se consideró volver a vender a mercado, pero se descartó explícitamente (reintroduciría el riesgo
ya solucionado de vender en pérdidas por slippage). En su lugar, se estrecha el margen del límite
(más pegado al precio de decisión -> se rellena antes, capturando más del beneficio que había en
el momento de decidir), a cambio de algo más de riesgo de que la orden no llegue a ejecutarse si
el precio cae muy rápido ese mismo ciclo. Mismo cambio en ambos bots.

Tests actualizados en ambos bots (`calcular_precio_limite_venta`, USD y KRW con el tick de KRX).

## Bug real encontrado y corregido: órdenes "no confirmadas" que se rellenaban solas y quedaban huérfanas (oct. 2026)

Caso real reportado por el usuario: una venta de DIS (0,1742 acciones, 22 oct., confirmada por
correo de Alpaca a las 15:58 EDT) nunca apareció en Telegram ni en el historial -solo se descubrió
~50 minutos después por el aviso de "Historial corregido automáticamente" de
`verificar_historial_completo()`-. El mismo patrón explicaba también por qué una compra/venta de
TSLA del mismo día mostraba "abierta desde 23 SEP" en vez de la fecha real (el historial local
nunca vio una venta intermedia que sí ocurrió de verdad, así que el saldo reconstruido nunca
llegaba a 0 entre medias) y por qué DIS no mostraba línea de "abierta desde" en absoluto en
`/cartera`.

**Causa**: `verificar_orden_no_confirmada()` (ver el bug real de sept. 2026, caso AAPL, más
arriba) reintenta hasta `ESPERA_MAXIMA_CONFIRMACION_TARDIA_SEGUNDOS` (60s) comprobando si la
posición cambió de verdad pese a que el estado de la orden no confirmó "filled". Si pasados esos
60s la posición TODAVÍA no había cambiado, se daba la orden por "no ejecutada" y se abandonaba
**sin cancelarla** -seguía viva en el libro de Alpaca, fuera ya de cualquier seguimiento del bot-.
Si esa orden (una LIMITADA DAY, que puede quedarse abierta horas) acababa rellenándose por su
cuenta más tarde, esa ejecución real quedaba completamente huérfana: ni registrada en el
historial ni avisada por Telegram, solo descubierta mucho después por la reconciliación
periódica y debounced de `verificar_historial_completo()` -que corrige la cantidad, pero no
conoce ni el precio ni la fecha real de la ejecución, así que usa una fecha/precio aproximados-.

**Fix**: `verificar_orden_no_confirmada()` acepta ahora un `orden_id` opcional y, si al cabo de
los 60s la posición sigue sin cambiar, cancela esa orden explícitamente (`cancel_order_by_id()`)
antes de devolver el control -igual que ya hace `cancelar_ordenes_abiertas()` antes de la
SIGUIENTE orden del mismo ticker, pero sin tener que esperar a que llegue una señal nueva para
ese ticker-. Los 6 puntos donde se llama a esta función (ventas y compras, acciones y cripto)
pasan ahora el id de la orden recién colocada. Solo afecta a `bot_alpaca.py` -`bot_completo.py`
(IBKR) usa un mecanismo de confirmación de órdenes distinto (eventos de `ib_async`, no polling
REST) y no tiene esta función-.

Tests de regresión nuevos: con `orden_id`, al confirmar que la posición no cambió, se cancela esa
orden concreta; sin `orden_id` (compatibilidad con llamadas existentes), no se intenta cancelar
nada.

## Bug real encontrado y corregido: `cancelar_ordenes_abiertas()` no comprobaba si la orden vieja se rellenaba al cancelarla (oct. 2026)

Petición del usuario, a raíz de revisar el bug de DIS de más arriba: "¿qué más revisarías?" ->
mirar si el mismo patrón (una ejecución real que queda huérfana porque la función que debería
detectarla se rinde sin comprobar bien) existía en otro sitio. Lo había: `cancelar_ordenes_abiertas()`
(llamada antes de CUALQUIER orden nueva, para liberar la cantidad retenida por una orden vieja sin
rellenar) cancelaba la orden y daba por hecho que la cancelación había funcionado, sin comprobar
si Alpaca la había rellenado (total o parcialmente) justo antes de que la cancelación surtiera
efecto -una carrera real entre "cancelar" y "rellenar" que Alpaca no garantiza que gane siempre el
cancelar-. Esa ejecución quedaba tan huérfana como la de DIS: ni registrada ni avisada, solo
visible horas después vía `verificar_historial_completo()`.

**Fix**: tras cancelar, se comprueba el estado final de la orden vieja. Si acabó "filled" (ganó la
carrera del todo) o si quedó "canceled" pero con `filled_qty > 0` (relleno parcial antes de
cancelar el resto), se registra un AVISO inmediato en el log con el detalle. **No se auto-registra
la ejecución aquí** -a propósito: esta función no sabe si la señal que viene justo después es
compra o venta, ni el coste medio para calcular beneficio, y en `revisar_ventas()` la variable
`cantidad` (usada luego como base para detectar cambios de posición) se captura ANTES de llamar a
esta función, así que auto-registrar aquí descuadraría esa cuenta más adelante en el mismo ciclo-.
La reconciliación real la sigue haciendo `verificar_historial_completo()`, igual que con DIS, pero
ahora al menos queda constancia inmediata en el log de que algo así ha pasado, en vez de
desaparecer sin ningún rastro hasta la corrección automática.

Tests de regresión nuevos: relleno total ("filled"), relleno parcial (`filled_qty>0` con estado
"canceled") y cancelación limpia (sin relleno) -cada caso con su aviso correspondiente, o sin
ningún aviso en el caso limpio-.

## Ajuste de LIMITE_EXPOSICION_CRYPTO_TOTAL_PCT: 20% -> 15% (nov. 2026)

Petición del usuario tras preguntar cuál era el límite máximo de exposición total a cripto
(conjunto de todas las monedas, sobre el valor total de la cartera). Solo en `bot_alpaca.py`
-`bot_completo.py` (IBKR) tiene su propio valor independiente (25%), no tocado aquí, no se
mencionó en la petición-.

## Revisión de la lista de valores operados en Alpaca (nov. 2026)

Petición del usuario: revisar `ACTIVOS`/`ACTIVOS_CRYPTO` de `bot_alpaca.py` contra la situación
actual del mercado, a raíz de ver la cartera acumulando posiciones en pérdidas sin que el bot
pudiera cerrarlas (sin stop-loss, ver más arriba). El diagnóstico real no fue "estas empresas van
mal" -ninguna está en crisis-, sino un desajuste de perfil: varios valores de bajo beta ("value"/
dividendo: F, T, KO, JNJ, PFE, GE) rara vez se mueven lo suficiente intradía como para llegar al
umbral que activa el trailing stop (+0,5%), así que tendían a quedarse semanas estancados, sin
beneficio ni pérdida que el bot pudiera cerrar -el problema de fondo, pero agravado por elegir
valores que ya de por sí no encajan con una estrategia de salida rápida-.

**Cambios en `ACTIVOS`** (solo `bot_alpaca.py`, no se tocó `bot_completo.py`/IBKR):
- Quitados: `F`, `T`, `KO`, `JNJ`, `PFE`, `GE`.
- Añadidos: `LLY`, `ORCL`, `CRM`, `MU`, `UBER`, `COIN` -grandes, muy líquidas, pero con más
  recorrido intradía real que las quitadas-.

**Cambios en `ACTIVOS_CRYPTO`**: quitada `LINK/USD` (de las 6 monedas, la que más tiempo llevaba
en tendencia bajista sostenida según la investigación). Sin sustituta directa -no se añadió otra
moneda sin confirmar antes que Alpaca la soporta de verdad para trading-.

Tests actualizados: la cobertura de `_normalizar_simbolo_cripto()`/normalización de posiciones de
cripto sin barra (bug real, sept. 2026) usaba `LINK/USD` apoyándose en que estuviera en la lista
de producción; ahora fuerza una lista local con `LINK/USD` para no perder esa cobertura aunque ya
no esté en `ACTIVOS_CRYPTO`.

## Límites propios para "alto riesgo" (apalancados/muy volátiles) + primer stop-loss del bot (nov. 2026)

Petición explícita del usuario, a raíz del caso real de SOXL (comprado dos veces seguidas justo
antes de un giro brusco del sector de semiconductores, sin ningún mecanismo para cortar la
pérdida -ver más arriba-): para los productos apalancados/muy volátiles, nunca más de un **2%**
de la cartera por posición individual, nunca más de un **6%** del total conjunto, y un **stop-loss
del 3%**.

**`ACTIVOS_ALTO_RIESGO`** (nov. 2026, confirmado con el usuario): `TQQQ`, `SOXL`, `SMCI` y **toda**
la cripto (`ACTIVOS_CRYPTO` completo -ya es más volátil por naturaleza que la mayoría de
acciones-).

**Límites nuevos**:
- `LIMITE_EXPOSICION_ALTO_RIESGO_PCT = 2`: límite por posición individual, sustituye al
  `LIMITE_EXPOSICION_PCT` general (15%) solo para estos valores. Aplicado en `revisar_compras()`
  (TQQQ/SOXL/SMCI) y en `revisar_compras_cripto()` (ahí aplica SIEMPRE, toda la cripto es alto
  riesgo).
- `LIMITE_EXPOSICION_ALTO_RIESGO_TOTAL_PCT = 6`: límite CONJUNTO sobre la suma de TODAS las
  posiciones de alto riesgo juntas (acciones y cripto mezcladas), vía
  `calcular_exposicion_alto_riesgo_usd()`. Se comprueba en ambos ciclos (acciones y cripto), cada
  uno calculándolo en vivo contra el bróker al principio de su propio ciclo -mismo patrón que
  `exposicion_cripto_actual_usd`, sin problema de concurrencia porque ambos ciclos corren
  secuencialmente en el mismo hilo (ver la revisión de la hipótesis de desfase cripto/acciones,
  más arriba, que concluyó que no hay condición de carrera real aquí)-. El límite de cripto en
  solitario (`LIMITE_EXPOSICION_CRYPTO_TOTAL_PCT`, 15%) se mantiene sin tocar, pero en la práctica
  el nuevo límite conjunto del 6% es el que manda, al ser más estricto.
- `STOP_LOSS_ALTO_RIESGO_PCT = 3`: **primer stop-loss real de todo el bot**. Hasta ahora,
  `decidir_accion_venta()` tenía un suelo que impedía vender NUNCA en negativo
  (`MARGEN_MINIMO_VENTA_PCT`, ver más arriba) -deliberado, para el resto de la cartera, pero
  incompatible con productos apalancados que pueden caer muy rápido-. Para
  `ACTIVOS_ALTO_RIESGO`, se comprueba ANTES que el resto de la lógica (ni siquiera hace falta que
  el trailing esté armado): si `beneficio_pct <= -3%`, fuerza `VENTA_TOTAL` sin más.

Tests de regresión nuevos: el stop-loss dispara en SOXL a -3% pero NO en un ticker normal (AAPL)
con -8% (conserva el comportamiento de siempre fuera de este grupo); el límite por posición trunca
el importe de SOXL a 2% cuando es menor que el importe estándar; el límite conjunto bloquea una
compra aunque el límite individual de ESE ticker en concreto no esté agotado. El test existente de
"2 señales de cripto en el mismo ciclo" (regresión de `exposicion_cripto_actual_usd`, oct. 2026) se
actualizó a 4 señales/cartera más grande, porque con el nuevo límite por posición del 2% ya no era
posible reproducir el escenario original con solo 2 señales -el límite por posición es ahora
siempre más estricto que el límite conjunto de cripto en solitario para tan pocas señales-.

## Bug real encontrado y corregido: "1 hora en contra" se trataba como ruido de 1 minuto (nov. 2026)

Petición del usuario: verificó manualmente (con un gráfico real de Coca-Cola, MACD en 5min/15min/
30min/1h/4h/1día/1semana) cuál sería su propio criterio de entrada -"compraría sin duda si 5min,
15min, 30min y 1h están todas alcistas; si además 1 día lo está, probablemente también; si además
1 semana, sin duda"- y pidió comprobar si `decidir_senal()` sigue ese mismo criterio.

**Encontrado**: la excepción de "1 de 7 temporalidades en contra, pero es una CORTA -> se trata
como un simple retroceso de ruido y se compra igual" trataba **1 hora exactamente igual que 1
minuto**. O sea: si 1 hora era la ÚNICA temporalidad bajista (con 1min/5min/15min/30min/1día/1
semana todas alcistas), el bot compraba igualmente, tratando el giro de 1h como ruido -cuando en
realidad 1h es, según el propio criterio del usuario, una temporalidad que debe estar alineada SIN
excepción, no una que se pueda saltar como el minuto.

**Fix**: se saca "1 hora" de esa excepción -ahora, si 1h es la única en contra, se bloquea
(`BLOQUEADO_TF_LARGA`), igual que si la única en contra fuera diaria o semanal-. El resto de
cortas (1min/5min/15min/30min) siguen pudiendo saltarse como "retroceso normal" si son las únicas
en contra, sin cambios ahí.

No se ha tocado `bot_completo.py` (IBKR) -esta sesión ha sido exclusivamente sobre Alpaca-, aunque
tiene la misma lógica duplicada y podría beneficiarse del mismo fix si se decide aplicarlo allí
también.

Tests actualizados: el caso "1h bajista con largas conocidas" cambia de esperar `COMPRA` a esperar
`BLOQUEADO_TF_LARGA`; test nuevo confirmando que 30 minutos (no 1h) SIGUE beneficiándose de la
excepción de retroceso normal sin cambios.

## Ajuste de LIMITE_EXPOSICION_PCT: 15% -> 5% (nov. 2026)

Petición del usuario, tras preguntar cuál era el límite máximo por posición individual. Solo
afecta al límite GENERAL (`bot_alpaca.py`); el límite propio de "alto riesgo" (2% individual / 6%
conjunto, ver más arriba) no se toca, sigue siendo más estricto que este para TQQQ/SOXL/SMCI/
cripto.

## "TOTAL cuenta" + beneficio frente a una referencia fija en /cartera (dic. 2026)

Petición del usuario: poder medir el rendimiento desde un punto de partida fijo (el valor de
"Your portfolio" en la app de Alpaca el día que se pide, 605,14 USD el 2 dic. 2026) sin tener que
vender las posiciones ya abiertas para "empezar de cero" -alternativa a la idea de liquidar todo
que se habló unas semanas antes, descartada porque perdía el historial de las posiciones ya
abiertas-.

**`cartera_alpaca.py`**: nuevo archivo persistente `referencia_cartera_alpaca.json` (mismo patrón
que `historial_operaciones_alpaca.json`), creado automáticamente la primera vez que se lee
(`_obtener_referencia_cartera()`) con el valor y fecha iniciales (`VALOR_REFERENCIA_INICIAL_USD =
605.14`, `FECHA_REFERENCIA_INICIAL = "2026-12-02"`) -a partir de ahí, el archivo **nunca se
sobreescribe solo**, la referencia se queda fija hasta que alguien la cambie a mano borrando o
editando el archivo-.

`/cartera` (y `/carterapaper`) ahora añaden dos líneas nuevas al final, tanto en texto plano como
en HTML:
- **TOTAL cuenta**: valor actual de las posiciones (no el coste de compra) + efectivo disponible
  -el equivalente real al "Your portfolio" de Alpaca, distinto del "TOTAL invertido" que ya se
  mostraba (ese es coste de compra, no valor de mercado)-.
- **Beneficio desde la referencia del DD MES (X USD)**: diferencia entre TOTAL cuenta y el valor
  de referencia fijo, en USD, EUR y %.

Tests nuevos: la primera llamada crea el archivo de referencia con el valor inicial; el cálculo de
TOTAL cuenta y el beneficio frente a la referencia es correcto en ambos formatos; una segunda
llamada con una cartera distinta NO cambia el valor de referencia ya guardado.

**Ajuste visual (misma petición, 2ª vuelta)**: el usuario pidió quitar decimales y hacerlo más
legible de un vistazo -de paso, señaló que la conversión EUR/USD "no le cuadraba"; se confirmó que
no es un bug de este cálculo, es que `TIPO_CAMBIO_EUR_USD` (1.14) es una constante fija que se
actualiza a mano, no un tipo de cambio en vivo (ver su propio comentario junto a la constante) -
dentro del rango real reciente (~1.09-1.16), pero aproximado por diseño-. Las dos líneas nuevas
ahora se redondean a 0 decimales y usan el mismo emoji 🟢/🔴 de semáforo que ya usan las filas de
posiciones individuales, en vez de solo texto.

**Ajuste visual (3ª vuelta)**: también sin decimales en **TOTAL invertido / P/L / Efectivo
disponible** (el resumen de arriba, no solo las dos líneas nuevas) -se deja intacta la tabla de
posiciones individuales fila por fila, con sus 4 decimales de cantidad y precio, solo cambian los
totales agregados-. La línea de la referencia pasa de "vs. referencia del 02 DIC" a un formato más
corto, "vs. 02 dic '26" -fecha en minúsculas con el año abreviado, formato nuevo SOLO para esta
línea (no toca `_formatear_fecha_corta()`, que sigue usándose tal cual en "abierta desde" en
varios otros sitios).

## Comando `/eurodolar`: actualiza TIPO_CAMBIO_EUR_USD con el ultimo dato disponible (dic. 2026)

Petición del usuario: `TIPO_CAMBIO_EUR_USD` era una constante fija (1.14) que solo se podía
actualizar editando el código a mano -y se había quedado desfasada: el valor real reciente
rondaba 1.08-1.12, no 1.14-.

**`bot_alpaca.py`**: `TIPO_CAMBIO_EUR_USD` sigue teniendo ese mismo valor por defecto, pero ahora
se sobreescribe al arrancar el proceso con el último valor guardado en `tipo_cambio_eur_usd.json`
(`ARCHIVO_TIPO_CAMBIO_EUR_USD`), si existe. Nueva función `actualizar_tipo_cambio_eur_usd(valor)`:
actualiza la constante en memoria de **ese proceso** y la persiste a disco para que el siguiente
proceso que arranque (p.ej. `bot_alpaca.py` tras un `/actualizar`) también la recoja.

**`telegram_bot.py`**: nuevo comando `/eurodolar` -pide el último dato a la API pública de
Frankfurter (frankfurter.app, sin clave, datos de referencia del BCE) y llama a
`bot.actualizar_tipo_cambio_eur_usd()`-. Importante limitación arquitectónica, igual que con
cualquier otro ajuste de constante hecho esta sesión: `telegram_bot.py` y `bot_alpaca.py` son
procesos SEPARADOS que no comparten memoria -`/eurodolar` actualiza el valor que usa
`telegram_bot.py` (para `/cartera`, `/hoy`, etc.) al instante, pero el bot de trading
(`bot_alpaca.py`) no lo recoge hasta su propio próximo reinicio (`/actualizar` o `/arrancar`), ya
que solo lee sus constantes una vez al arrancar-. El mensaje de respuesta de `/eurodolar` deja esto
explícito para que no genere confusión.

Si la consulta a la API falla (red caída, timeout, respuesta inesperada), se avisa claramente y
NO se toca el valor anterior -mismo patrón de "nunca romper el bucle principal por un fallo
externo" que el resto de comandos-.

Tests nuevos: `actualizar_tipo_cambio_eur_usd()`/`_cargar_tipo_cambio_eur_usd_guardado()` en
`bot_alpaca.py`; `/eurodolar` con la API simulada (éxito) y con un fallo de red simulado (no
revienta, no cambia el valor) en `telegram_bot.py`.

**Cambio de fuente a la API oficial del BCE (misma petición, 2ª vuelta)**: el usuario señaló que
el valor que estaba devolviendo `/eurodolar` (vía frankfurter.app) no coincidía con el dato
oficial de ayer del Banco Central Europeo, y pidió explícitamente sacarlo de la web del BCE. Ahora
`/eurodolar` prueba primero la **API oficial del BCE** (SDMX REST,
`data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A`, pidiendo el último dato en CSV -mucho
más simple de parsear que el JSON nativo SDMX, anidado en `dataSets/series/observations`-); si esa
API no responde, cae a frankfurter.app como respaldo (que también redistribuye datos del BCE, pero
con su propio retraso de caché). El mensaje de respuesta deja explícito qué fuente se usó
realmente ("BCE (oficial)" o "frankfurter.app, respaldo tras fallar el BCE"), para que quede claro
si alguna vez se está usando el respaldo.

Importante: el BCE solo publica este dato sobre las 16:00 CET los días laborables TARGET (no fines
de semana ni festivos), así que "el último disponible" puede legítimamente ser de un día anterior,
no necesariamente el de hoy -eso no es un fallo del comando, es cómo funciona la publicación
oficial-.

Se valoró extraerlo de Alpaca directamente, pero se descartó: Alpaca no tiene un endpoint de datos
de forex confirmado para el tipo de cuenta de este bot, y la API del BCE es la fuente más
autorizada posible de todas formas (es literalmente el organismo que fija la referencia).

Tests actualizados: éxito con el BCE (y confirma que el mensaje identifica la fuente como "BCE
(oficial)"), caída del BCE con respaldo funcionando (confirma que el mensaje avisa de que se usó
el respaldo), y caída de ambas fuentes (avisa, no cambia el valor).

**`/actualizar` ahora también refresca el tipo de cambio (misma petición, 3ª vuelta)**: el usuario
quería un único comando diario en vez de acordarse de mandar `/eurodolar` aparte -la mayoría de
los días no hay cambios de código que desplegar, pero sigue queriendo el tipo de cambio fresco-.
`actualizar_codigo()` ahora llama también a `actualizar_tipo_cambio_eur_usd()` **siempre**,
independientemente de si `git pull` trajo cambios o no (solo se salta si el propio `git pull`
falla o lanza una excepción, ya que entonces no tiene sentido seguir con nada más). El resultado se
añade al final del mensaje de respuesta en cualquiera de las ramas (con cambios, sin cambios, fallo
de reinicio...).

Tests actualizados: las dos ramas de `/actualizar` que SÍ llegan a refrescar el tipo de cambio
("con cambios" y "sin cambios") ahora simulan `requests.get` para no hacer una consulta de red real
durante los tests, y comprueban que el valor nuevo aparece en el mensaje en ambos casos.

## Preguntas abiertas / sin decidir

- ¿Desactivar HK y/o KR para la cuenta real de 300€, dado que probablemente no puedan
  operar por los lotes mínimos?
- ¿Subir `INTERVALO_SEGUNDOS` por encima de 4 min ahora que HK tiene 28 valores?
- El PR #1 sigue abierto sin fusionar a `main`.

## Cómo retomar el trabajo en una conversación nueva

1. Pide que se añada el repo (`inverapas-lang/Bot-Intradia-Repositorio`) si no está ya.
2. Trabajar sobre la rama `claude/bot-development-steps-tr4a6x` (no crear una rama nueva).
3. Leer este archivo primero, luego `bot_completo.py` y el historial de commits (`git log`)
   si hace falta más detalle de una decisión concreta.
4. Antes de tocar código, correr `python3 tests/test_bot_completo.py` para confirmar que
   se parte de una base que pasa.
5. Tras cualquier cambio: compilar (`python3 -m py_compile bot_completo.py`), correr los
   tests, hacer commit y push a la misma rama (se refleja solo en el PR #1).
6. El usuario descarga manualmente `bot_completo.py` actualizado a su máquina Windows tras
   cada cambio — no hay despliegue automático.

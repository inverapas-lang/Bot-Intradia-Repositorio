"""
BOT ALPACA - hermano de bot_completo.py (IBKR), pensado para correr EN
PARALELO a el. Misma logica de señales (MACD multi-temporalidad) y las
mismas reglas de compra/venta, pero conectado a Alpaca en vez de a IBKR,
y limitado al mercado de EE.UU. (Alpaca no cubre HK ni KR).

Por que Alpaca: API oficial pensada para trading algoritmico (no hace falta
tener una app de escritorio abierta como con IB Gateway -esto es una API
REST/HTTPS normal-, lo que lo hace mucho mas facil de mover a un servidor
en la nube mas adelante), comision 0 EUR en acciones/ETFs de US, y
fracciones de accion soportadas de forma nativa via API. Se asume 0 EUR de
comision tanto en compras como en ventas (a peticion expresa del usuario;
en la realidad Alpaca repercute tasas regulatorias minimas de SEC/FINRA en
ventas, insignificantes para el tamaño de cartera actual, ver ALPACA_NOTES.md).

Diferencias clave frente al mercado en fracciones, respecto a IBKR:
  - Alpaca SI admite fracciones de verdad por API (a diferencia de los
    problemas que dimos con cashQty en IBKR). Las ordenes A MERCADO admiten
    `qty` fraccionario o `notional`, siempre con time_in_force DAY.
  - Las ordenes fuera de la sesion regular (pre/postmercado, extended_hours)
    exigen tipo LIMITADO con time_in_force DAY (o GTC) -Alpaca rechaza
    ordenes a mercado fuera de la sesion regular directamente-. Desde que
    Alpaca amplio el soporte de fracciones (marzo 2024), estas ordenes
    LIMITADAS con extended_hours=True SI admiten `qty` fraccionario -ya no
    exigen cantidad entera-, asi que una posicion fraccionaria SI se puede
    comprar o vender en pre/postmercado con una orden limitada normal.

Requiere las variables de entorno ALPACA_API_KEY y ALPACA_SECRET_KEY (ver
ALPACA_NOTES.md). Por defecto conecta al entorno PAPER (simulado); hace
falta poner ALPACA_PAPER=false explicitamente para operar con dinero real.

Se detiene con Ctrl+C. Todo el log se imprime en pantalla con fecha y hora.

IMPORTANTE: este script envia ordenes REALES en cuanto ALPACA_PAPER=false.
Revisa bien la configuracion (IMPORTE_EUROS, LIMITE_EXPOSICION_PCT, lista
de activos) antes de dejarlo corriendo desatendido.
"""

import json
import os
import signal
import threading
import time
from datetime import date, datetime, time as dt_time, timedelta, timezone
from zoneinfo import ZoneInfo

import pandas as pd
import requests

try:
    from alpaca.trading.client import TradingClient
    from alpaca.trading.requests import MarketOrderRequest, LimitOrderRequest, GetOrdersRequest
    from alpaca.trading.enums import OrderSide, TimeInForce, QueryOrderStatus
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.historical.crypto import CryptoHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest, CryptoBarsRequest
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
except ImportError as e:
    raise SystemExit(
        "Falta instalar el SDK de Alpaca. Ejecuta: pip install alpaca-py\n"
        f"(error original: {e})"
    )

# --- Credenciales (variables de entorno, nunca hardcodeadas en el codigo) ---
ALPACA_API_KEY = os.environ.get("ALPACA_API_KEY", "")
ALPACA_SECRET_KEY = os.environ.get("ALPACA_SECRET_KEY", "")
# Por defecto PAPER (simulado). Hay que poner la variable de entorno
# ALPACA_PAPER=false explicitamente para operar con dinero real -asi no hay
# manera de acabar en real "por accidente" con un valor por defecto mal puesto.
ALPACA_PAPER = os.environ.get("ALPACA_PAPER", "true").strip().lower() != "false"

if not ALPACA_API_KEY or not ALPACA_SECRET_KEY:
    raise SystemExit(
        "Faltan las variables de entorno ALPACA_API_KEY y/o ALPACA_SECRET_KEY. "
        "Ver ALPACA_NOTES.md para como obtenerlas y configurarlas."
    )

# --- Notificaciones a Telegram (opcional) ---
# Si no se configuran estas dos variables, notificar_telegram() simplemente no
# hace nada -el bot funciona igual sin Telegram, esto es un extra opcional-.
# Ver ALPACA_NOTES.md para como crear el bot de Telegram y conseguir estos valores.
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
TELEGRAM_TIMEOUT_SEGUNDOS = 10


def formato_es(numero, decimales=2, signo=False):
    """Formatea un numero al estilo español (punto para miles, coma para
    decimales: 1234.5 -> '1.234,50'), para los mensajes de Telegram y la
    consulta de cartera -pensados para un usuario en España, no en el
    formato anglosajon por defecto de Python (1,234.50)."""
    negativo = numero < 0
    texto = f"{abs(numero):,.{decimales}f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    if negativo:
        return f"-{texto}"
    return f"+{texto}" if signo else texto


def notificar_telegram(mensaje):
    """Envia un mensaje a Telegram (compra/venta ejecutada, resumen diario).
    No lanza excepcion nunca hacia el llamador: un fallo de red o de
    configuracion aqui no debe interrumpir ni un ciclo de trading ni el
    guardado del historial, solo se registra en el log normal.

    BUG REAL DE PRODUCCION (oct. 2026, caso real: venta de CVX a las 15:35
    que SI se ejecuto -cash y historial correctos, confirmado contra el
    Activity de Alpaca- pero de la que el usuario nunca recibio aviso): antes
    solo se capturaba una excepcion de `requests.post()` (fallo de RED:
    timeout, DNS...), pero si Telegram respondia con un error propio (HTTP
    4xx/5xx -mensaje mal formado, rate limit 429, chat bloqueado...-),
    `requests` NO lanza excepcion por si solo para eso, asi que el aviso
    desaparecia sin dejar ni rastro en el log."""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        respuesta = requests.post(
            f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage",
            data={"chat_id": TELEGRAM_CHAT_ID, "text": mensaje, "parse_mode": "HTML"},
            timeout=TELEGRAM_TIMEOUT_SEGUNDOS,
        )
        if not respuesta.ok:
            log(f"Telegram rechazo la notificacion (HTTP {respuesta.status_code}): {respuesta.text[:300]}")
    except Exception as e:
        log(f"No se pudo enviar la notificacion a Telegram: {type(e).__name__}: {e}")

# --- Timeout por defecto para TODAS las peticiones HTTP a Alpaca ---
# BUG REAL visto en produccion (agosto 2026): el SDK alpaca-py (v0.44.0) no
# pone NINGUN timeout por defecto en sus peticiones HTTP (usa requests.Session
# internamente, y sin `timeout` explicito requests espera indefinidamente).
# Un simple corte de red momentaneo mientras se colocaba una orden dejo al
# bot congelado durante mas de 3 HORAS -exactamente el mismo tipo de fallo
# que ya vimos con IBKR (una llamada bloqueante que nunca vuelve), solo que
# aqui a nivel HTTP en vez de socket API-. Como el hilo principal se queda
# literalmente parado dentro de la llamada de red, ni siquiera el vigilante
# interno (hilo daemon) puede reaccionar -mismo problema del GIL que con
# IBKR-. La solucion de raiz aqui es mas directa que con IBKR: forzar un
# timeout razonable en cada peticion HTTP, para que un corte de red se
# traduzca en una excepcion normal (que el try/except de cada ticker ya
# maneja) en vez de una espera infinita.
HTTP_TIMEOUT_SEGUNDOS = 30


def _forzar_timeout_por_defecto(cliente, segundos=HTTP_TIMEOUT_SEGUNDOS):
    """Envuelve el metodo request() de la sesion HTTP interna de un cliente
    de alpaca-py para que SIEMPRE lleve un timeout, aunque la libreria no lo
    ponga por defecto."""
    peticion_original = cliente._session.request

    def peticion_con_timeout(*args, **kwargs):
        kwargs.setdefault("timeout", segundos)
        return peticion_original(*args, **kwargs)

    cliente._session.request = peticion_con_timeout

# --- Horarios de US (identico a bot_completo.py) ---
ZONA_NY = ZoneInfo("America/New_York")
HORA_INICIO_US = dt_time(4, 0)             # 4:00 ET (inicio del premercado)
HORA_APERTURA_REGULAR_US = dt_time(9, 30)  # 9:30 ET (apertura de la sesion regular)
HORA_CIERRE_US = dt_time(16, 0)            # 16:00 ET (cierre regular; sigue siendo la
                                            # referencia de "no comprar antes del cierre" y
                                            # "venta forzada antes del cierre")
HORA_CIERRE_EXTENDIDO_US = dt_time(20, 0)  # 20:00 ET (fin del postmercado)

# --- Festivos del mercado US (NYSE/Nasdaq) - peticion del usuario, sept.
# 2026: "el bot puede identificar los dias festivos en US para no operar
# ese dia?". Misma logica que bot_completo.py (ver ahi la explicacion
# completa): calculados por REGLA, no una lista fija que haya que
# mantener a mano cada año.
def _domingo_pascua(year):
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    mes = (h + l - 7 * m + 114) // 31
    dia = ((h + l - 7 * m + 114) % 31) + 1
    return date(year, mes, dia)


def _n_esimo_dia_semana(year, month, weekday_objetivo, n):
    d = date(year, month, 1)
    primero = d + timedelta(days=(weekday_objetivo - d.weekday()) % 7)
    return primero + timedelta(weeks=n - 1)


def _ultimo_dia_semana(year, month, weekday_objetivo):
    siguiente_mes = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    d = siguiente_mes - timedelta(days=1)
    while d.weekday() != weekday_objetivo:
        d -= timedelta(days=1)
    return d


def _fecha_observada_nyse(d):
    if d.weekday() == 5:
        return d - timedelta(days=1)
    if d.weekday() == 6:
        return d + timedelta(days=1)
    return d


_cache_festivos_nyse = {}


def festivos_nyse(year):
    if year in _cache_festivos_nyse:
        return _cache_festivos_nyse[year]
    festivos = {
        _fecha_observada_nyse(date(year, 1, 1)),               # Año Nuevo
        _n_esimo_dia_semana(year, 1, 0, 3),                     # MLK Day
        _n_esimo_dia_semana(year, 2, 0, 3),                     # Washington's Birthday
        _domingo_pascua(year) - timedelta(days=2),              # Good Friday
        _ultimo_dia_semana(year, 5, 0),                         # Memorial Day
        _fecha_observada_nyse(date(year, 7, 4)),                # Independence Day
        _n_esimo_dia_semana(year, 9, 0, 1),                     # Labor Day
        _n_esimo_dia_semana(year, 11, 3, 4),                    # Thanksgiving (jueves=3)
        _fecha_observada_nyse(date(year, 12, 25)),              # Navidad
    }
    if year >= 2022:
        festivos.add(_fecha_observada_nyse(date(year, 6, 19)))  # Juneteenth (festivo NYSE desde 2022)
    _cache_festivos_nyse[year] = festivos
    return festivos


def es_festivo_us(fecha):
    """True si `fecha` (date, no datetime) es festivo de NYSE/Nasdaq."""
    return fecha in festivos_nyse(fecha.year)


MINUTOS_SIN_COMPRAR_ANTES_CIERRE = 90    # ultimos 90 min antes del cierre: no comprar (salvo promediar a la baja)
MINUTOS_VENTA_FORZADA_ANTES_CIERRE = 15  # ultimos 15 min: vender lo que tenga entre +0.5% y +2% de beneficio
BENEFICIO_MAX_VENTA_FORZADA_PCT = 2.0
UMBRAL_BENEFICIO_PCT = 0.5
MARGEN_ORDEN_LIMITADA_VENTA_PCT = 0.15  # bajado de 0.2 (oct. 2026, peticion del usuario: limite
# mas pegado al precio de decision -caso real CVX, beneficio casi nulo por tardar en rellenarse-,
# a cambio de algo mas de riesgo de que la orden no se ejecute si el precio cae rapido ese ciclo)

# Criterio de venta: trailing stop + refuerzo de 2 velas + salida parcial
# (peticion del usuario, sept. 2026). Al principio solo se aplico a
# ACCIONES; luego se extendio a CRYPTO tambien (mismo mecanismo, cada
# mercado usa su propio umbral de entrada: UMBRAL_BENEFICIO_PCT para
# acciones, UMBRAL_BENEFICIO_CRYPTO_PCT para cripto). UMBRAL_BENEFICIO_PCT
# ya esta en NETO (sin comision, Alpaca no cobra en acciones), asi que el
# trailing stop arma sobre beneficio neto de verdad.
TRAILING_STOP_VENTA_PCT = 0.3  # puntos de retroceso desde el maximo neto alcanzado (por debajo
                                 # del primer escalon de ESCALONES_TRAILING_STOP, ver abajo)

# Escalones de trailing stop segun el maximo neto alcanzado (peticion del
# usuario, sept. 2026): cuanto mas alto el pico de beneficio, mas margen de
# retroceso se permite antes de vender -para no vender demasiado pronto en
# una subida fuerte solo por una correccion normal del precio-. Por debajo
# del primer escalon se sigue usando el margen base, TRAILING_STOP_VENTA_PCT.
# Lista ordenada de mayor a menor: el primer escalon cuyo maximo se alcanza
# o supera es el que se aplica.
ESCALONES_TRAILING_STOP = [
    (5.0, 1.5),   # maximo >= 5%   -> se permite retroceder hasta 1.5 pts
    (4.0, 1.0),   # maximo >= 4%   -> se permite retroceder hasta 1.0 pts
    (3.0, 0.7),   # maximo >= 3%   -> se permite retroceder hasta 0.7 pts
    (2.0, 0.5),   # maximo >= 2%   -> se permite retroceder hasta 0.5 pts
]


def _margen_trailing_stop(maximo_neto):
    for umbral_maximo, margen in ESCALONES_TRAILING_STOP:
        if maximo_neto >= umbral_maximo:
            return margen
    return TRAILING_STOP_VENTA_PCT

# Bug real de produccion (sept. 2026): el maximo trackeado vivia SOLO en
# memoria (un dict normal). Cada reinicio del proceso (un despliegue, una
# caida, systemctl restart) lo borraba por completo, asi que el bot
# "olvidaba" que una posicion habia llegado a +7% y trackeaba desde el
# valor que tuviera justo al arrancar -un retroceso real desde un maximo
# anterior al reinicio nunca disparaba el trailing stop, porque el bot
# nunca "vio" ese maximo-. Ahora se persiste en disco
# (ARCHIVO_ESTADO_VENTA) y se recarga al arrancar, para sobrevivir a
# reinicios igual que el historial de operaciones.
ARCHIVO_ESTADO_VENTA = "estado_venta_alpaca.json"
_maximo_beneficio_neto_por_posicion = {}  # ticker -> % neto maximo visto en la posicion actual

# Salida parcial (peticion del usuario, sept. 2026): en cuanto una posicion
# alcanza por primera vez su umbral minimo, se vende PORCENTAJE_SCALE_OUT de
# la posicion para asegurar beneficio ya, dejando el resto corriendo con el
# trailing stop -mejora el beneficio medio por operacion sin cambiar el
# perfil de riesgo, en vez del viejo "todo o nada"-. Solo se hace UNA vez
# por posicion (_scale_out_realizado), no en cada ciclo tras la primera vez.
PORCENTAJE_SCALE_OUT = 0.5
_scale_out_realizado = set()  # tickers ya con su venta parcial hecha


def marcar_scale_out_realizado(clave):
    """Marca el scale-out como hecho DE VERDAD (llamar solo tras confirmar
    que la venta parcial se ejecuto realmente, nunca al decidirla).

    BUG REAL DE PRODUCCION (oct. 2026): antes, decidir_accion_venta()
    marcaba _scale_out_realizado en el momento de DECIDIR la venta parcial,
    antes incluso de colocar la orden -si esa orden IOC/DAY no llegaba a
    ejecutarse ese ciclo (el propio codigo documenta que pasa, ver
    revisar_ventas()), la marca se quedaba puesta igualmente y
    decidir_accion_venta() nunca volvia a proponer VENTA_PARCIAL para esa
    posicion -el "asegurar el 50% de la ganancia" quedaba desactivado en
    silencio para siempre, dejando todo el beneficio a merced del trailing
    stop normal-. Ahora decidir_accion_venta() NO toca el estado; es el
    llamador (revisar_ventas()/revisar_ventas_cripto()) quien llama a esto
    SOLO tras confirmar una ejecucion real (filled o confirmada a
    posteriori), asi que una orden que no se ejecuta deja la posicion
    disponible para reintentar el scale-out en el siguiente ciclo."""
    _scale_out_realizado.add(clave)
    _guardar_estado_venta()

# Cooldown de recompra tras una venta TOTAL (peticion del usuario, sept.
# 2026, caso real: META y TSLA se recompraban justo tras venderse, casi al
# mismo precio, y despues bajaban -ver COOLDOWN_RECOMPRA_MINUTOS mas abajo
# para el detalle completo del bug que esto corrige). ticker -> {"fecha_hora":
# iso, "precio": float con el precio REAL de la venta}.
_ultima_venta_total = {}

# Avisos de caida por umbral (peticion del usuario, sept. 2026: "que me
# avise cuando una posicion haya bajado mas de un 3.5%, un 5%, un 6.5% y un
# 8%"). ticker -> lista de umbrales de UMBRALES_AVISO_CAIDA_PCT ya avisados
# mientras la posicion sigue abierta -ver verificar_umbral_caida()-.
_umbrales_caida_avisados = {}


def cargar_estado_venta():
    """Recupera _maximo_beneficio_neto_por_posicion/_scale_out_realizado/
    _ultima_venta_total/_umbrales_caida_avisados guardados en disco (ver
    ARCHIVO_ESTADO_VENTA) - se llama una vez al arrancar el bot, para no
    perder el trailing stop ni el cooldown de recompra ni los avisos de
    caida ya emitidos en cada reinicio."""
    global _maximo_beneficio_neto_por_posicion, _scale_out_realizado, _ultima_venta_total, _umbrales_caida_avisados
    try:
        with open(ARCHIVO_ESTADO_VENTA, "r", encoding="utf-8") as f:
            datos = json.load(f)
        _maximo_beneficio_neto_por_posicion = dict(datos.get("maximo_beneficio_neto_por_posicion", {}))
        _scale_out_realizado = set(datos.get("scale_out_realizado", []))
        _ultima_venta_total = dict(datos.get("ultima_venta_total", {}))
        _umbrales_caida_avisados = dict(datos.get("umbrales_caida_avisados", {}))
        if _maximo_beneficio_neto_por_posicion or _scale_out_realizado:
            log(f"Estado de venta (trailing stop) recuperado de {ARCHIVO_ESTADO_VENTA}: "
                f"{len(_maximo_beneficio_neto_por_posicion)} posicion(es) trackeada(s).")
    except (FileNotFoundError, json.JSONDecodeError):
        pass


def _guardar_estado_venta():
    try:
        with open(ARCHIVO_ESTADO_VENTA, "w", encoding="utf-8") as f:
            json.dump({
                "maximo_beneficio_neto_por_posicion": _maximo_beneficio_neto_por_posicion,
                "scale_out_realizado": sorted(_scale_out_realizado),
                "ultima_venta_total": _ultima_venta_total,
                "umbrales_caida_avisados": _umbrales_caida_avisados,
            }, f, indent=2, sort_keys=True)
    except OSError as e:
        log(f"No se pudo guardar el estado de venta ({ARCHIVO_ESTADO_VENTA}): {type(e).__name__}: {e}")


MARGEN_MINIMO_VENTA_PCT = 0.5  # peticion del usuario, sept. 2026: nunca vender (ni parcial ni
                                 # total, ni por trailing stop ni por refuerzo) con un beneficio
                                 # neto por debajo de este suelo, sea cual sea el umbral de
                                 # armado propio del mercado (0.5% en acciones -coincide con
                                 # UMBRAL_BENEFICIO_PCT, sin cambio de comportamiento-, 0.3% en
                                 # cripto -que SI sube su suelo efectivo de venta a 0.5%-). Antes
                                 # el suelo era simplemente "no vender en negativo" (>=0%); esto
                                 # lo sube a un margen de seguridad real frente al slippage entre
                                 # la decision y la ejecucion de la orden (caso real: una venta
                                 # de META parecia con beneficio positivo justo antes de la orden,
                                 # pero se ejecuto con perdidas reales por la caida rapida del
                                 # precio en esos segundos).


def decidir_accion_venta(clave, beneficio_pct, umbral, macd_alcista_fn=None):
    """Logica compartida de venta (trailing stop + salida parcial),
    identica a la de bot_completo.py -ver ahi la explicacion completa-.
    Devuelve (accion, motivo), accion en
    {"MANTENER","VENTA_PARCIAL","VENTA_TOTAL"}. NO decide por si sola el
    refuerzo de 2 velas -eso lo comprueba el llamador solo si beneficio_pct
    ya supera el umbral, para no gastar una peticion de datos de mas-.

    macd_alcista_fn (opcional): callable SIN argumentos que devuelve si el
    MACD corto sigue claramente alcista para este valor -se llama de forma
    perezosa, solo justo antes de decidir un scale-out, para no gastar una
    peticion de datos si no hace falta-. Si devuelve True, se APLAZA el
    scale-out (VENTA_PARCIAL) a este ciclo -ver macd_5min_alcista()
    para el porque-. El trailing stop TOTAL (disparo_trailing) NUNCA se veta
    con esto, solo el scale-out."""
    maximo_anterior = _maximo_beneficio_neto_por_posicion.get(clave, beneficio_pct)
    maximo_neto = max(maximo_anterior, beneficio_pct)
    _maximo_beneficio_neto_por_posicion[clave] = maximo_neto

    # Stop-loss de alto riesgo (nov. 2026, peticion del usuario -ver
    # ACTIVOS_ALTO_RIESGO/STOP_LOSS_ALTO_RIESGO_PCT-): a diferencia del
    # resto de la cartera (que nunca vende en negativo, ver puede_vender
    # mas abajo), los productos apalancados/muy volatiles SI tienen un
    # suelo de perdida maxima. Se comprueba ANTES que el trailing stop
    # normal y lo ignora por completo (no hace falta que el trailing este
    # armado, ni respeta MARGEN_MINIMO_VENTA_PCT): si la perdida ya supera
    # el limite, se vende, punto.
    if clave in ACTIVOS_ALTO_RIESGO and beneficio_pct <= -STOP_LOSS_ALTO_RIESGO_PCT:
        _guardar_estado_venta()
        return "VENTA_TOTAL", (f"stop-loss de alto riesgo: perdida de {beneficio_pct:.2f}% "
                                f"(limite -{STOP_LOSS_ALTO_RIESGO_PCT}%)")

    trailing_armado = maximo_neto >= umbral
    retroceso_pct = maximo_neto - beneficio_pct
    margen_trailing = _margen_trailing_stop(maximo_neto)
    # Suelo explicito: nunca vender (ni parcial ni total) por debajo de
    # MARGEN_MINIMO_VENTA_PCT (peticion del usuario, sept. 2026 -ver
    # comentario junto a la constante-). Antes, una vez armado el trailing,
    # se vendia el 100% de lo que quedara aunque el retroceso ya hubiera
    # llevado el beneficio a negativo -"proteger lo ganado sin limite
    # inferior"-; despues se ajusto a "nunca vender en negativo" (>=0%); esto
    # lo sube a un margen de seguridad real (0.5%) frente al slippage entre
    # la decision y la ejecucion. Si el beneficio actual no llega a ese
    # suelo, NO se vende (se sigue manteniendo, esperando a que se recupere
    # o a que el refuerzo de 2 velas bajistas decida vender mas arriba).
    puede_vender = beneficio_pct >= MARGEN_MINIMO_VENTA_PCT
    disparo_trailing = trailing_armado and retroceso_pct >= margen_trailing and puede_vender
    info = f"(maximo alcanzado {maximo_neto:.2f}%, retroceso {retroceso_pct:.2f} pts, margen permitido {margen_trailing:.2f} pts)"

    if disparo_trailing:
        _guardar_estado_venta()
        return "VENTA_TOTAL", (f"trailing stop: retrocedio {retroceso_pct:.2f} pts desde el maximo de "
                                f"{maximo_neto:.2f}% (margen permitido a ese maximo: {margen_trailing:.2f} pts)")
    if trailing_armado and puede_vender and clave not in _scale_out_realizado:
        if macd_alcista_fn is not None and macd_alcista_fn():
            _guardar_estado_venta()
            return "MANTENER", info + " (scale-out aplazado: MACD 5min sigue claramente alcista)"
        # NO se marca _scale_out_realizado aqui -solo se decide, todavia no
        # se sabe si la orden se va a ejecutar de verdad-. Lo marca el
        # llamador via marcar_scale_out_realizado() tras confirmar la
        # ejecucion real (ver su docstring, bug real oct. 2026).
        _guardar_estado_venta()
        return "VENTA_PARCIAL", f"objetivo alcanzado ({beneficio_pct:.2f}% >= {umbral}%): asegurando el {PORCENTAJE_SCALE_OUT*100:.0f}%"
    _guardar_estado_venta()
    return "MANTENER", info


def cerrar_seguimiento_venta(clave):
    """Olvida el maximo trackeado, la marca de salida parcial y los avisos
    de caida ya emitidos de una posicion (llamar tras confirmar una venta
    TOTAL) -si se vuelve a comprar el mismo valor mas adelante, todo
    empieza de cero, incluidos los avisos de caida."""
    _maximo_beneficio_neto_por_posicion.pop(clave, None)
    _scale_out_realizado.discard(clave)
    _umbrales_caida_avisados.pop(clave, None)
    _guardar_estado_venta()


# BUG REAL DE PRODUCCION (sept. 2026, casos reales: META y TSLA se
# recompraban justo despues de venderse -en el mismo ciclo o el siguiente-,
# casi al mismo precio, y despues bajaban). Causa: la venta (trailing stop o
# MACD 5min bajista) y la compra (alineacion de 7 temporalidades, que tolera
# que SOLO la de 5 minutos este en contra) son sistemas independientes que
# pueden coincidir en el mismo ciclo sin ser realmente contradictorios entre
# si, pero el resultado practico era comprar de vuelta al mismo precio que
# se acababa de vender, sin ninguna mejora. Peticion del usuario: bloquear
# la recompra un tiempo tras vender, PERO sin perderse una subida real si el
# precio sigue subiendo de verdad.
COOLDOWN_RECOMPRA_MINUTOS = 15
UMBRAL_RECOMPRA_TRAS_VENTA_ACCIONES_PCT = 0.5
UMBRAL_RECOMPRA_TRAS_VENTA_CRIPTO_PCT = 1.0


def registrar_venta_total(ticker, precio):
    """Igual que cerrar_seguimiento_venta(), pero ademas anota el precio y
    la hora de la venta para el cooldown de recompra (ver
    puede_comprar_tras_venta()). Llamar SOLO justo tras confirmar una
    VENTA_TOTAL ejecutada por el propio bot con un precio real conocido -NO
    en la poda generica de tickers que ya no estan en cartera (ahi no se
    sabe ni cuando ni a que precio se vendio, podria ser una venta manual
    fuera del bot; sigue usando cerrar_seguimiento_venta() directamente)."""
    cerrar_seguimiento_venta(ticker)
    _ultima_venta_total[ticker] = {"fecha_hora": datetime.now().isoformat(timespec="seconds"), "precio": precio}
    _guardar_estado_venta()


def puede_comprar_tras_venta(ticker, precio_actual):
    """Devuelve (True, None, False) si no hay ningun cooldown activo para
    este ticker, o (False, motivo, False) si hay que bloquear la compra. El
    cooldown dura COOLDOWN_RECOMPRA_MINUTOS desde la ultima venta TOTAL,
    pero se salta si el precio actual ya esta claramente por encima (>= el
    umbral de la clase de activo) del precio al que se vendio -para no
    perderse una subida real, solo bloquear la recompra "boba" al mismo
    precio o peor-; en ese caso devuelve (True, None, True), con el tercer
    valor (bypass_cooldown) distinguiendo este caso de "nunca hubo cooldown"
    para que el llamador pueda proteger la compra (ver uso en
    revisar_compras()/revisar_compras_cripto()).

    BUG REAL DE PRODUCCION (oct. 2026): el bypass se decidia con
    precio_actual (una foto de precio ya desactualizada al llegar aqui),
    pero la compra posterior en sesion regular era una orden A MERCADO sin
    ningun limite de precio -a diferencia de las ventas, que ya se habian
    cambiado a ordenes limitadas por este mismo motivo de slippage (ver
    comentario en revisar_ventas())-. Si el precio bajaba entre la decision
    y la ejecucion, la compra podia acabar ejecutandose POR DEBAJO del
    precio de venta original: exactamente la "recompra boba" que el
    cooldown existe para evitar, sin que nada lo detectara ni lo
    impidiera. bypass_cooldown=True hace que el llamador use una orden
    LIMITADA al precio de la decision en vez de a mercado, acotando el
    peor caso al precio que justifico el bypass (no es una garantia
    matematica de "nunca por debajo del precio de venta", pero reduce
    mucho el margen de slippage frente a una orden a mercado sin limite)."""
    info = _ultima_venta_total.get(ticker)
    if info is None:
        return True, None, False
    fecha_venta = datetime.fromisoformat(info["fecha_hora"])
    minutos_transcurridos = (datetime.now() - fecha_venta).total_seconds() / 60
    if minutos_transcurridos >= COOLDOWN_RECOMPRA_MINUTOS:
        return True, None, False
    precio_venta = info["precio"]
    umbral_pct = UMBRAL_RECOMPRA_TRAS_VENTA_CRIPTO_PCT if es_cripto(ticker) else UMBRAL_RECOMPRA_TRAS_VENTA_ACCIONES_PCT
    subida_pct = (precio_actual - precio_venta) / precio_venta * 100 if precio_venta else 0.0
    if subida_pct >= umbral_pct:
        return True, None, True
    minutos_restantes = COOLDOWN_RECOMPRA_MINUTOS - minutos_transcurridos
    motivo = (f"cooldown de recompra activo (vendido hace {minutos_transcurridos:.1f}min a {precio_venta:g}, "
              f"ahora {precio_actual:g} = {subida_pct:+.2f}%, hace falta +{umbral_pct}% o esperar "
              f"{minutos_restantes:.1f}min mas)")
    return False, motivo, False


# Avisos de caida por umbral (peticion del usuario, sept. 2026: "que me
# avise cuando una posicion haya bajado mas de un 3.5%, un 5%, un 6.5% y un
# 8%"). Puramente informativo -no afecta a ninguna decision de compra/venta-,
# pensados como una señal de alarma adicional a lo que ya hace el trailing
# stop. Ordenados de menor a mayor caida para que el aviso mas severo
# alcanzado en un mismo ciclo tambien dispare los mas suaves que aun no se
# hubieran avisado.
UMBRALES_AVISO_CAIDA_PCT = [-3.5, -5.0, -6.5, -8.0]


def verificar_umbral_caida(ticker, beneficio_pct):
    """Avisa por Telegram la PRIMERA vez que una posicion cruza cada umbral
    de UMBRALES_AVISO_CAIDA_PCT. No repite el mismo umbral mientras la
    posicion siga abierta (se olvida al cerrar_seguimiento_venta(), igual
    que el trailing stop) - si el precio recupera y vuelve a caer por
    debajo del mismo umbral, NO se vuelve a avisar hasta que la posicion se
    cierre y se compre de nuevo desde cero."""
    avisados = set(_umbrales_caida_avisados.get(ticker, []))
    cambio = False
    for umbral in UMBRALES_AVISO_CAIDA_PCT:
        if beneficio_pct <= umbral and umbral not in avisados:
            avisados.add(umbral)
            cambio = True
            log(f"AVISO: {ticker} ha caido mas de un {abs(umbral):.1f}% (ahora {beneficio_pct:+.2f}%).")
            notificar_telegram(f"⚠️ <b>{ticker}</b> ha caído más de un {formato_es(abs(umbral), 1)}% "
                                f"(ahora {formato_es(beneficio_pct, signo=True)}%).")
    if cambio:
        _umbrales_caida_avisados[ticker] = sorted(avisados)
        _guardar_estado_venta()


INTERVALO_SEGUNDOS = 130  # 2 min 10 s (ajustado tras pruebas en paper, ago 2026) - solo acciones
CRYPTO_INTERVALO_SEGUNDOS = 60  # cripto revisa cada 1 minuto, en su propia cadencia (peticion
                                 # del usuario, sept. 2026): mismo valor que en bot_completo.py/IBKR
INTERVALO_REVISION_HISTORIAL_SEGUNDOS = 1800  # 30 min: comprobacion periodica de que el
                                 # historial local explica todas las acciones que Alpaca dice
                                 # tener (ver verificar_historial_completo(), bug real T sept. 2026)
LIMITE_EXPOSICION_PCT = 5   # % maximo del total de cartera por valor -bajado de 15 (nov. 2026,
                             # peticion del usuario)
IMPORTE_EUROS = 45           # presupuesto maximo por operacion (convertido a USD) - ajustado
                              # para capital real de ~300 EUR (antes 1000, pensado para el
                              # saldo simulado de $100.000 de la cuenta paper)
TIPO_CAMBIO_EUR_USD = 1.14   # valor por defecto -se sobreescribe mas abajo con el ultimo guardado
                              # en ARCHIVO_TIPO_CAMBIO_EUR_USD, si existe (ver /eurodolar en
                              # telegram_bot.py, dic. 2026, peticion del usuario: antes esto solo
                              # se podia actualizar a mano editando el codigo)

ARCHIVO_TIPO_CAMBIO_EUR_USD = "tipo_cambio_eur_usd.json"


def _cargar_tipo_cambio_eur_usd_guardado():
    try:
        with open(ARCHIVO_TIPO_CAMBIO_EUR_USD, "r", encoding="utf-8") as f:
            return float(json.load(f)["valor"])
    except (FileNotFoundError, json.JSONDecodeError, KeyError, ValueError, TypeError):
        return None


_valor_tipo_cambio_guardado = _cargar_tipo_cambio_eur_usd_guardado()
if _valor_tipo_cambio_guardado is not None:
    TIPO_CAMBIO_EUR_USD = _valor_tipo_cambio_guardado


def actualizar_tipo_cambio_eur_usd(nuevo_valor):
    """Actualiza TIPO_CAMBIO_EUR_USD en memoria (de ESTE proceso) y lo
    persiste a disco, para que el proximo proceso que arranque (p.ej.
    bot_alpaca.py tras un /actualizar, o telegram_bot.py tras reiniciarse)
    tambien recoja el ultimo valor guardado en vez del por defecto de
    arriba. Usado por /eurodolar en telegram_bot.py -ese comando corre en
    el proceso de telegram_bot.py, que es quien actualiza su propia copia
    de TIPO_CAMBIO_EUR_USD al momento; el proceso de trading (bot_alpaca.py)
    solo lee constantes una vez al arrancar, asi que recoge el cambio en
    el siguiente reinicio, igual que cualquier otro ajuste de este tipo
    hecho esta sesion."""
    global TIPO_CAMBIO_EUR_USD
    TIPO_CAMBIO_EUR_USD = nuevo_valor
    with open(ARCHIVO_TIPO_CAMBIO_EUR_USD, "w", encoding="utf-8") as f:
        json.dump({"valor": nuevo_valor, "fecha": datetime.now().isoformat(timespec="seconds")}, f, indent=2)

# Peticion explicita del usuario (sept. 2026): si el importe estandar
# (IMPORTE_EUROS) no cabe en el efectivo disponible, en vez de omitir la
# compra entera se reduce al maximo que quepa, dejando siempre este margen
# de seguridad en la cuenta (nunca se deja la cuenta a 0 exacto).
MARGEN_EFECTIVO_MINIMO_USD = 5.0

DECIMALES_FRACCION = 4
VALOR_MINIMO_OPERACION_FRACCIONARIA_USD = 1.0

# Tope de posiciones abiertas SIMULTANEAS (acciones) y comprobacion de caja
# disponible antes de comprar (peticion del usuario, sept. 2026): sin esto,
# un dia de tendencia fuerte con muchas señales a la vez podria intentar
# abrir muchas posiciones nuevas sin comprobar si hay efectivo de verdad, o
# sin ningun limite al numero de valores distintos en cartera a la vez. No
# sustituye a LIMITE_EXPOSICION_PCT (por VALOR de cada posicion): es un
# limite independiente, sobre el NUMERO de posiciones y la CAJA real.
MAX_POSICIONES_ABIERTAS = 12

# --- Lista de valores: misma seleccion de 30 tickers que en bot_completo.py,
# MAS los ETFs de mas abajo (peticion del usuario, sept. 2026: explorar si
# vale la pena aplicar la misma estrategia a otro producto de Alpaca -
# solo en Alpaca por ahora, bot_completo.py/IBKR no los tiene todavia). Los
# ETFs usan exactamente el mismo motor de señales/compra/venta que las
# acciones (Alpaca los opera igual, sin ningun caso especial en el codigo) ---
ACTIVOS = ["AAPL", "MSFT", "NVDA", "AMZN", "GOOGL", "META", "TSLA", "AVGO", "AMD", "NFLX",
           "INTC", "QCOM", "CSCO", "SMCI", "MU",
           "JPM", "BAC", "WFC", "C", "V", "MA", "COIN",
           "XOM", "CVX",
           "WMT", "DIS", "LLY", "ORCL", "CRM", "UBER",
           # Lista revisada (nov. 2026, peticion del usuario): se quitaron
           # KO/JNJ/PFE/F/T/GE -valores de bajo beta, tipo "dividendo", que
           # rara vez se mueven lo suficiente intradia como para llegar al
           # umbral de beneficio que activa el trailing stop, asi que
           # tendian a quedarse semanas estancados en rojo sin que el bot
           # (que no tiene stop-loss) pudiera hacer nada- a cambio de
           # LLY/ORCL/CRM/MU/UBER/COIN, grandes y muy liquidas pero con mas
           # recorrido intradia real, acorde a la estrategia de trailing
           # stop rapido de este bot.
           # ETFs (sept. 2026): indices amplios (los 3 mas liquidos del
           # mercado), sectoriales (complementan la exposicion ya existente
           # en JPM/BAC/WFC/C -financiero-, XOM/CVX -energia- y las
           # tecnologicas -tecnologia-), apalancados 3x (mucha mas
           # volatilidad intradia, pero tambien mas riesgo real y
           # decaimiento si una posicion queda abierta dias en lateral) y
           # oro/bonos (baja correlacion con acciones/cripto, amortiguan
           # una caida generalizada del mercado).
           "SPY", "QQQ", "IWM",
           "XLF", "XLE", "XLK",
           "TQQQ", "SOXL",
           "GLD", "TLT"]

# --- Cripto en Alpaca (añadido sept. 2026, petición del usuario) ---
# A diferencia de IBKR, Alpaca opera cripto con las MISMAS claves API que
# acciones (sin exchange que descubrir, sin tif especial que adivinar: los
# símbolos llevan "/" -p.ej. "BTC/USD"- y eso basta para distinguirlos de
# un ticker de accion, ver es_cripto()). Mismas 6 monedas que en
# bot_completo.py (IBKR); LINK y BCH confirmados en la lista de pares
# soportados por Alpaca, SOL NO aparecía en esa lista en el momento de
# escribir esto -si el bot la ve rechazada sistemáticamente, quitarla de
# aquí-.
#
# LINK/USD quitada (nov. 2026, peticion del usuario): de las 6 monedas era
# la que mas tiempo llevaba en tendencia bajista sostenida, sin sustituta
# directa -no se añade otra moneda en su lugar sin confirmar antes que
# Alpaca la soporta para trading de verdad-.
ACTIVOS_CRYPTO = ["BTC/USD", "ETH/USD", "LTC/USD", "BCH/USD", "SOL/USD"]

# Comision REAL de Alpaca para cripto (a diferencia de acciones, que Alpaca
# no cobra comision propia): tarifa "taker" del primer tramo de volumen
# (0-100.000 USD en 30 dias, el unico realista para este capital), la que
# aplica una orden a mercado/IOC como las que usa este bot. NO es 0% como
# las acciones -ver ALPACA_NOTES.md para la tabla completa de tramos-.
COMISION_CRIPTO_ALPACA_PCT = 0.25 / 100

# Peticion del usuario (sept. 2026): limite propio de este bot al CONJUNTO
# de toda la cripto (no solo por moneda individual, que sigue usando el
# mismo LIMITE_EXPOSICION_PCT del 15% que las acciones), sobre el valor
# TOTAL de la cuenta (acciones + cash + cripto -portfolio_value de Alpaca
# ya las suma todas-).
LIMITE_EXPOSICION_CRYPTO_TOTAL_PCT = 15  # bajado de 20 (nov. 2026, peticion del usuario)

UMBRAL_BENEFICIO_CRYPTO_PCT = 0.3  # cripto: umbral mas bajo que acciones (igual que en
                                    # bot_completo.py/IBKR) - 24/7 y mas rapida
VALOR_MINIMO_OPERACION_CRIPTO_USD = 5.0
DECIMALES_FRACCION_CRIPTO = 6  # mas precision que acciones: BTC/ETH suelen necesitarla

# --- "Alto riesgo" (apalancados/muy volatiles): limites mas estrictos que
# el resto de la cartera (nov. 2026, peticion del usuario, caso real: SOXL
# comprado dos veces seguidas justo antes de un giro brusco del sector de
# semiconductores, sin ningun stop-loss que lo frenara -ver NOTES.md-).
# Incluye los ETFs apalancados 3x (TQQQ, SOXL), SMCI (comportamiento
# historicamente mas erratico/volatil que el resto de ACTIVOS) y TODA la
# cripto (ya es mas volatil por naturaleza que la mayoria de acciones).
ACTIVOS_ALTO_RIESGO = {"TQQQ", "SOXL", "SMCI"} | set(ACTIVOS_CRYPTO)

LIMITE_EXPOSICION_ALTO_RIESGO_PCT = 2        # % max del valor total de la cartera POR POSICION
                                              # individual de alto riesgo (mas estricto que el
                                              # LIMITE_EXPOSICION_PCT general del 15%)
LIMITE_EXPOSICION_ALTO_RIESGO_TOTAL_PCT = 6  # % max del valor total de la cartera para el
                                              # CONJUNTO de todo alto riesgo junto (TQQQ+SOXL+SMCI+
                                              # cripto); mas estricto que el 15% que tenia cripto
                                              # en solitario -ese limite de cripto sigue existiendo,
                                              # pero este nuevo limite conjunto es mas bajo y es el
                                              # que manda en la practica-.
STOP_LOSS_ALTO_RIESGO_PCT = 3  # perdida maxima antes de forzar una VENTA_TOTAL, a diferencia del
                                # resto de la cartera (que nunca vende en negativo, ver
                                # MARGEN_MINIMO_VENTA_PCT) -el apalancamiento/volatilidad
                                # amplifica mucho una caida que en otro valor seria manejable-.


def es_cripto(ticker):
    """Los simbolos de cripto en Alpaca llevan barra ('BTC/USD'); los de
    acciones nunca la llevan -no hace falta nada mas para distinguirlos."""
    return "/" in ticker

# --- Temporalidades para el analisis MACD (identico a bot_completo.py,
# salvo "1 minuto"/"4 horas" -ver mas abajo-, solo en bot_alpaca.py) ---
# duration_dias: cuantos dias hacia atras pedir para tener suficientes velas
# (el analisis exige al menos 35 velas por temporalidad).
#
# "1 minuto" SACADA de esta lista (dic. 2026, peticion del usuario): ya no
# participa en absoluto en la decision de compra (ni en el atajo, ni en el
# recuento de "cuantas temporalidades en contra", ni en ninguna excepcion) -
# es pura señal de corto plazo demasiado ruidosa para exigirla. Las velas de
# 1 minuto se SIGUEN pidiendo (ver TIMEFRAME_PRECIO_ACTUAL mas abajo), pero
# solo para saber el precio actual, no para decidir si comprar.
#
# "4 horas" AÑADIDA (dic. 2026, peticion del usuario: "si la vela de 5min,
# 15min, 30min, 1h y 4h son alcistas, se tiene que comprar"): puente entre 1
# hora y el dia/semana que antes no existia.
TEMPORALIDADES = [
    {"nombre": "5 minutos",  "timeframe": TimeFrame(5, TimeFrameUnit.Minute), "duration_dias": 5,    "tipo": "corta"},
    {"nombre": "15 minutos", "timeframe": TimeFrame(15, TimeFrameUnit.Minute), "duration_dias": 10,  "tipo": "corta"},
    {"nombre": "30 minutos", "timeframe": TimeFrame(30, TimeFrameUnit.Minute), "duration_dias": 20,  "tipo": "corta"},
    {"nombre": "1 hora",     "timeframe": TimeFrame(1, TimeFrameUnit.Hour),   "duration_dias": 60,   "tipo": "corta"},
    {"nombre": "4 horas",    "timeframe": TimeFrame(4, TimeFrameUnit.Hour),   "duration_dias": 90,   "tipo": "corta"},
    {"nombre": "1 dia",      "timeframe": TimeFrame(1, TimeFrameUnit.Day),    "duration_dias": 400,  "tipo": "larga"},
    {"nombre": "1 semana",   "timeframe": TimeFrame(1, TimeFrameUnit.Week),   "duration_dias": 5 * 365, "tipo": "larga"},
]

# Precio actual (para decidir cantidad/importe de una orden, no para la
# decision de compra): sigue viniendo de la vela de 1 minuto mas reciente,
# igual que siempre, aunque esa temporalidad ya no este en TEMPORALIDADES.
TIMEFRAME_PRECIO_ACTUAL = TimeFrame(1, TimeFrameUnit.Minute)
DURATION_DIAS_PRECIO_ACTUAL = 3

# Peticion del usuario (oct. 2026): el atajo rapido de decidir_senal() ahora
# incluye TAMBIEN 1 hora -antes se quedaba en 30 minutos, dejando la unica
# temporalidad "puente" entre el ruido de minutos y la tendencia del dia/
# semana completamente fuera del atajo mas usado. En una semana con
# tendencia bajista de fondo, 1min-30min cruzan a alcista constantemente por
# simples rebotes de ruido aunque la tendencia de 1h siga bajista, y el
# atajo compraba igualmente con solo que dia/semana no estuvieran en contra
# -caso real detectado por el usuario, oct. 2026: entradas en F, T, PFE,
# LINK justo al empezar una caida generalizada de mercado-. "1 minuto"
# quitada / "4 horas" añadida (dic. 2026, ver comentario de TEMPORALIDADES).
NOMBRES_CORTAS_ATAJO = ["5 minutos", "15 minutos", "30 minutos", "1 hora", "4 horas"]


# --- Vigilante de congelacion del proceso (identico a bot_completo.py) ---
# Archivos con nombre DISTINTO al bot de IBKR, para poder correr los dos a
# la vez en la misma carpeta sin que se pisen el latido/PID entre ellos.
_ultimo_latido = time.monotonic()
_ultimo_latido_archivo = 0.0
UMBRAL_CONGELACION_SEGUNDOS = 20 * 60
ARCHIVO_LATIDO = "latido_bot_alpaca.txt"
ARCHIVO_PID = "bot_alpaca.pid"
INTERVALO_MIN_ESCRITURA_LATIDO_SEGUNDOS = 10

# BUG REAL DE PRODUCCION (oct. 2026): a diferencia de bot_completo.py (IBKR,
# que SI tiene este mecanismo desde que se migro a la nube), este bot nunca
# gestionaba SIGTERM -asi que un 'systemctl restart bot-alpaca' (exactamente
# lo que hace /actualizar) lo terminaba de golpe con la accion por defecto
# de Python ante SIGTERM, SIN ningun try/finally ni limpieza, en cualquier
# punto en el que estuviera el hilo principal -incluido justo entre
# submit_order() (la orden YA esta en el broker) y registrar_operacion_
# historial() (el historial local TODAVIA no se ha actualizado)-. Esto
# coincide exactamente con el patron de los huecos reales de historial ya
# vistos (T 15 sept, MA 14 oct): una compra que SI se ejecuto en Alpaca
# pero nunca quedo registrada porque el proceso murio a medias. NOTES.md
# daba por hecho que "systemctl restart para y arranca en el mismo
# comando, practicamente sin ventana de riesgo" -ese supuesto era
# incorrecto: la ventana de riesgo es real cada vez que /actualizar
# reinicia el bot mientras una orden esta en vuelo, no solo ante una
# congelacion real. Mismo mecanismo que bot_completo.py: al recibir
# SIGTERM, se deja un archivo de señal en vez de dejar que Python termine
# de golpe; el bucle principal lo ve en su siguiente vuelta (como mucho al
# terminar el ciclo de compras/ventas en curso, nunca a mitad de una orden)
# y sale limpio por su cuenta.
ARCHIVO_DETENER = "detener_bot_alpaca.flag"


def peticion_de_parada_pendiente():
    return os.path.exists(ARCHIVO_DETENER)


def _manejar_sigterm(signum, frame):
    log("Señal SIGTERM recibida: pidiendo parada limpia (espera a que termine el ciclo en curso).")
    try:
        with open(ARCHIVO_DETENER, "w", encoding="utf-8") as f:
            f.write(str(time.time()))
    except OSError as e:
        log(f"No se pudo crear el archivo de parada al recibir SIGTERM: {type(e).__name__}: {e}")


def actualizar_latido():
    global _ultimo_latido, _ultimo_latido_archivo
    ahora = time.monotonic()
    _ultimo_latido = ahora
    if ahora - _ultimo_latido_archivo >= INTERVALO_MIN_ESCRITURA_LATIDO_SEGUNDOS:
        _ultimo_latido_archivo = ahora
        try:
            with open(ARCHIVO_LATIDO, "w", encoding="utf-8") as f:
                f.write(str(time.time()))
        except OSError:
            pass


def escribir_pid():
    try:
        with open(ARCHIVO_PID, "w", encoding="utf-8") as f:
            f.write(str(os.getpid()))
    except OSError as e:
        log(f"No se pudo escribir el archivo de PID ({ARCHIVO_PID}): {type(e).__name__}: {e}")


def vigilante_congelacion():
    """Primera linea de defensa (hilo interno); para una proteccion real
    hace falta un vigilante EXTERNO -mismo mecanismo que vigilante_externo.ps1
    del bot de IBKR, apuntando a ARCHIVO_LATIDO/ARCHIVO_PID de este bot-."""
    while True:
        time.sleep(60)
        inactividad = time.monotonic() - _ultimo_latido
        if inactividad > UMBRAL_CONGELACION_SEGUNDOS:
            print(f"\n[VIGILANTE] El programa lleva {inactividad / 60:.0f} minutos sin dar "
                  f"ninguna señal de vida. Forzando el cierre del proceso. Si no tienes un "
                  f"supervisor externo que lo reinicie automaticamente, el bot se quedara "
                  f"parado hasta que lo reinicies tu a mano.", flush=True)
            notificar_telegram(f"🛑 El bot de Alpaca lleva {inactividad / 60:.0f} min sin dar señal de vida "
                               f"(congelado) y se ha forzado su cierre. Comprueba que el servicio "
                               f"bot-alpaca se reinicie solo (systemd Restart=always) o reinicialo a mano.")
            os._exit(1)


def log(mensaje):
    actualizar_latido()
    ahora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{ahora}] {mensaje}")


# --- Horarios ---
def es_horario_operativo():
    """True si el mercado US esta en horario extendido (4:00-20:00 ET), de
    lunes a viernes y sin ser festivo de NYSE/Nasdaq (ver
    festivos_nyse()/es_festivo_us() mas arriba, peticion del usuario sept.
    2026)."""
    ahora = datetime.now(ZONA_NY)
    if ahora.weekday() >= 5 or es_festivo_us(ahora.date()):
        return False
    return HORA_INICIO_US <= ahora.time() < HORA_CIERRE_EXTENDIDO_US


def en_postmercado_us():
    ahora = datetime.now(ZONA_NY)
    if ahora.weekday() >= 5 or es_festivo_us(ahora.date()):
        return False
    return HORA_CIERRE_US <= ahora.time() < HORA_CIERRE_EXTENDIDO_US


def fuera_de_sesion_regular_us():
    ahora = datetime.now(ZONA_NY)
    if ahora.weekday() >= 5 or es_festivo_us(ahora.date()):
        return False
    hora = ahora.time()
    en_premercado = HORA_INICIO_US <= hora < HORA_APERTURA_REGULAR_US
    en_postmercado = HORA_CIERRE_US <= hora < HORA_CIERRE_EXTENDIDO_US
    return en_premercado or en_postmercado


def minutos_hasta_cierre():
    if not es_horario_operativo():
        return None
    ahora = datetime.now(ZONA_NY)
    cierre_hoy = ahora.replace(hour=HORA_CIERRE_US.hour, minute=HORA_CIERRE_US.minute,
                                second=0, microsecond=0)
    return (cierre_hoy - ahora).total_seconds() / 60


def en_ventana_sin_compra():
    minutos = minutos_hasta_cierre()
    if minutos is None:
        return False
    return 0 <= minutos <= MINUTOS_SIN_COMPRAR_ANTES_CIERRE


def en_ventana_venta_forzada():
    minutos = minutos_hasta_cierre()
    if minutos is None:
        return False
    return 0 <= minutos <= MINUTOS_VENTA_FORZADA_ANTES_CIERRE


# --- MACD (identico a bot_completo.py) ---
def calcular_macd(cierres, rapida=12, lenta=26, senal=9):
    ema_rapida = cierres.ewm(span=rapida, adjust=False).mean()
    ema_lenta = cierres.ewm(span=lenta, adjust=False).mean()
    macd = ema_rapida - ema_lenta
    linea_senal = macd.ewm(span=senal, adjust=False).mean()
    histograma = macd - linea_senal
    return macd, linea_senal, histograma


def decidir_senal(detalle):
    """Misma logica de decision que analizar_activo() en bot_completo.py,
    a partir de un dict {nombre_temporalidad: True/False/None}."""
    # Peticion del usuario (sept. 2026): el atajo de "cortas alcistas"
    # tambien respeta que ninguna larga (dia/semana) este en contra -antes
    # las ignoraba por completo, así que bastaba con las cortas alcistas
    # para comprar aunque la tendencia diaria o semanal fuera claramente
    # bajista (la peor categoria de entrada). Bug real corregido: la regla
    # de "1 de 7 en contra" de mas abajo nunca llegaba a aplicarse en este
    # caso, porque el atajo la adelantaba siempre que las cortas estuvieran
    # alcistas (lo mas habitual).
    #
    # Peticion del usuario (oct. 2026): NOMBRES_CORTAS_ATAJO ahora incluye 1
    # hora (antes se quedaba en 30 minutos). Con solo 1min-30min, el atajo
    # compraba sin mirar la unica temporalidad "puente" entre el ruido de
    # minutos y la tendencia del dia/semana -en una semana con tendencia
    # bajista de fondo, 1min-30min cruzan a alcista constantemente por
    # simples rebotes de ruido, y el atajo entraba igualmente aunque la
    # hora siguiera claramente bajista (caso real: F, T, PFE, LINK
    # compradas justo al empezar una caida generalizada de mercado).
    largas_en_contra = any(detalle[tf["nombre"]] is False for tf in TEMPORALIDADES if tf["tipo"] == "larga")
    cortas_atajo_alcistas = (
        all(detalle[n] is not None for n in NOMBRES_CORTAS_ATAJO)
        and all(detalle[n] for n in NOMBRES_CORTAS_ATAJO)
        and not largas_en_contra
    )
    faltan_datos = any(detalle[tf["nombre"]] is None for tf in TEMPORALIDADES)
    total_false = sum(1 for tf in TEMPORALIDADES if detalle[tf["nombre"]] is False)
    cortas_ok = all(detalle[tf["nombre"]] for tf in TEMPORALIDADES
                     if tf["tipo"] == "corta" and detalle[tf["nombre"]] is not None)
    largas_ok = all(detalle[tf["nombre"]] for tf in TEMPORALIDADES
                     if tf["tipo"] == "larga" and detalle[tf["nombre"]] is not None)
    # La UNICA temporalidad en contra (si hay exactamente 1) - usado para
    # distinguir si es una corta (retroceso normal, sigue siendo buena
    # entrada) o una larga (contra la tendencia dominante, mala entrada).
    tf_en_contra = next((tf for tf in TEMPORALIDADES if detalle[tf["nombre"]] is False), None)

    if cortas_atajo_alcistas:
        return "COMPRA"
    if faltan_datos:
        return "SIN_DATOS"
    if total_false == 0:
        return "COMPRA"
    if total_false == 1:
        # Peticion del usuario (sept. 2026): la excepcion de "1 de 7(ahora
        # 6) en contra" solo vale si la discrepancia es en una temporalidad
        # CORTA (5min-30min) -un retroceso normal, a menudo mejor precio de
        # entrada-. Si la unica en contra es la diaria o semanal, NO se
        # compra: seria entrar contra la tendencia dominante, la peor
        # categoria de entrada (antes esto se trataba igual que un "1
        # minuto en contra", bug real corregido aqui).
        #
        # Peticion del usuario (nov. 2026): "1 hora" se saca de esta
        # excepcion -se trataba exactamente igual que "1 minuto", como un
        # simple retroceso de ruido, cuando en realidad el usuario exige 1h
        # alineada SIN excepcion (criterio real: 5min/15min/30min/1h todas
        # alcistas -> entrada clara; si ademas 1 dia o 1 semana lo estan,
        # mejor todavia). Si la UNICA temporalidad en contra es la hora,
        # ahora se bloquea igual que si fuera diaria o semanal -ya no es
        # "ruido de 1 minuto", es la tendencia de medio plazo girando-.
        #
        # Peticion del usuario (dic. 2026): "4 horas" (temporalidad nueva,
        # ver TEMPORALIDADES) se trata igual que "1 hora" aqui -tambien
        # fuera de esta excepcion- por el mismo motivo: el criterio del
        # usuario ahora es "5min/15min/30min/1h/4h todas alcistas -> compra
        # sin excepcion", asi que ninguna de esas 5 puede ser "la unica en
        # contra que aun asi se perdona".
        if (tf_en_contra is not None and tf_en_contra["tipo"] == "corta"
                and tf_en_contra["nombre"] not in ("1 hora", "4 horas")):
            return "COMPRA"
        return "BLOQUEADO_TF_LARGA"
    if cortas_ok and not largas_ok:
        return "BLOQUEADO"
    return "SIN_SENAL"


def macd_alcista_o_bajista(velas, tipo, modo="cerrada"):
    """Devuelve True/False/None (None si faltan datos) para UNA temporalidad,
    a partir de la lista de barras de Alpaca ya ordenada cronologicamente.
    Para temporalidades 'larga', `modo` decide si se usa la vela EN CURSO
    (dia/semana todavia sin cerrar) o solo barras ya cerradas -ver
    _resultados_largas_cacheados()-."""
    if len(velas) < 35:
        return None
    cierres = pd.Series([float(v.close) for v in velas])
    macd, linea_senal, histograma = calcular_macd(cierres)
    if tipo == "corta":
        return bool(macd.iloc[-1] > linea_senal.iloc[-1])
    if modo == "en_curso":
        # Ya ha pasado suficiente del periodo (ver UMBRAL_FRACCION_VELA_EN_CURSO)
        # como para que la vela en formacion aporte señal real -se incluye.
        return bool(histograma.iloc[-1] > histograma.iloc[-3])
    # modo "cerrada" (por defecto): solo barras YA CERRADAS. La ULTIMA vela
    # de la serie (el dia/semana en curso) sigue formandose en tiempo real
    # -un lunes por la mañana esa barra puede tener minutos de datos- y
    # mezclarla con barras cerradas es ruido, ademas de impedir cachear el
    # resultado con seguridad (cambiaria en cada ciclo). Se compara la
    # penultima vela cerrada contra la de 2 barras atras (iloc[-2] vs
    # iloc[-4]), nunca la ultima (iloc[-1], en formacion).
    return bool(histograma.iloc[-2] > histograma.iloc[-4])


# --- Datos de mercado: UNA peticion por temporalidad para TODOS los
# tickers a la vez (en vez de una por ticker x temporalidad como en IBKR).
# Alpaca permite pedir varios simbolos en la misma llamada, y el limite de
# la API de datos es de 200 peticiones/minuto -con 30 tickers x 7
# temporalidades por separado (210 peticiones) nos arriesgariamos a superarlo
# cada ciclo; agrupando por temporalidad son solo 7 peticiones por ciclo-.
INTENTOS_MAXIMOS_DATOS = 3
ESPERA_ENTRE_INTENTOS_DATOS_SEGUNDOS = 15

_data_client = StockHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY)
_forzar_timeout_por_defecto(_data_client)


def pedir_velas_lote(tickers, timeframe, duration_dias):
    """Pide barras historicas de una temporalidad para VARIOS tickers a la
    vez, con reintentos igual que pedir_velas() en bot_completo.py. Devuelve
    un dict {ticker: [velas]} (lista vacia si ese ticker no tuvo datos)."""
    inicio = datetime.now(ZONA_NY) - timedelta(days=duration_dias)
    peticion = StockBarsRequest(symbol_or_symbols=tickers, timeframe=timeframe, start=inicio)

    for intento in range(1, INTENTOS_MAXIMOS_DATOS + 1):
        try:
            barset = _data_client.get_stock_bars(peticion)
            resultado = {t: list(barset.data.get(t, [])) for t in tickers}
            if any(resultado.values()):
                return resultado
        except Exception as e:
            log(f"ERROR al pedir velas en lote (intento {intento}/{INTENTOS_MAXIMOS_DATOS}): "
                f"{type(e).__name__}: {e}")
        if intento < INTENTOS_MAXIMOS_DATOS:
            log(f"Sin datos en el intento {intento}/{INTENTOS_MAXIMOS_DATOS}, "
                f"reintentando en {ESPERA_ENTRE_INTENTOS_DATOS_SEGUNDOS}s...")
            time.sleep(ESPERA_ENTRE_INTENTOS_DATOS_SEGUNDOS)
        else:
            log(f"Sin datos tras el ultimo intento ({intento}/{INTENTOS_MAXIMOS_DATOS}), "
                f"se sigue con lo que haya (posiblemente vacio para algunos tickers).")

    return {t: [] for t in tickers}


# Cache de las temporalidades LARGAS (dia/semana): peticion del usuario,
# sept. 2026. Con un horizonte de trading de HORAS, dia/semana se usan como
# filtro de fondo (evitar comprar contra la tendencia dominante), no como
# señal de entrada -para eso ya estan las cortas (1min-1h), que se piden en
# cada ciclo sin cache-. Como esas velas solo cambian de verdad una vez al
# dia/una vez a la semana (cuando CIERRA la barra), pedirlas de nuevo cada
# pocos minutos no aporta nada.
#
# Matiz (peticion del usuario): la vela de HOY/ESTA SEMANA (en formacion) SI
# se tiene en cuenta una vez que lleva al menos UMBRAL_FRACCION_VELA_EN_CURSO
# de su periodo transcurrido -antes de eso, es ruido puro-. Por debajo del
# umbral se cachea una unica vez al dia (modo "cerrada", no puede cambiar).
# Por encima, se incluye la vela en curso (modo "en_curso"), refrescando
# cada INTERVALO_REFRESCO_VELA_EN_CURSO_SEGUNDOS en vez de en cada ciclo -
# sigue ahorrando peticiones sin quedarse con un dato obsoleto-. Acciones y
# cripto COMPARTEN este cache sin colision de claves entre tf (los simbolos
# de cripto llevan "/" y los de acciones no, pero aqui se cachea por tf, no
# por ticker suelto, asi que ni hace falta esa distincion).
UMBRAL_FRACCION_VELA_EN_CURSO = 0.4
INTERVALO_REFRESCO_VELA_EN_CURSO_SEGUNDOS = 60 * 60  # 1 hora

VENTANA_DIA_POR_MERCADO = {
    "US": (ZONA_NY, HORA_INICIO_US, HORA_CIERRE_EXTENDIDO_US),
}


def _fraccion_transcurrida_del_dia(mercado):
    """Fraccion (0.0-1.0) de la sesion de HOY ya transcurrida. CRYPTO no
    tiene sesion (opera 24/7): se usa el dia de calendario UTC completo."""
    if mercado == "CRYPTO":
        ahora_utc = datetime.now(timezone.utc)
        return (ahora_utc.hour * 3600 + ahora_utc.minute * 60 + ahora_utc.second) / 86400

    zona, inicio, cierre = VENTANA_DIA_POR_MERCADO.get(mercado, (ZONA_NY, HORA_INICIO_US, HORA_CIERRE_EXTENDIDO_US))
    ahora = datetime.now(zona)
    duracion_seg = (datetime.combine(ahora.date(), cierre) - datetime.combine(ahora.date(), inicio)).total_seconds()
    if duracion_seg <= 0:
        return 1.0
    transcurrido_seg = (datetime.combine(ahora.date(), ahora.time()) - datetime.combine(ahora.date(), inicio)).total_seconds()
    return max(0.0, min(1.0, transcurrido_seg / duracion_seg))


def _fraccion_transcurrida_de_la_semana(mercado):
    """Igual que _fraccion_transcurrida_del_dia pero para la semana
    (lunes-viernes en acciones, semana de calendario completa en cripto)."""
    if mercado == "CRYPTO":
        ahora = datetime.now(timezone.utc)
        dias_transcurridos = ahora.weekday() + (ahora.hour * 3600 + ahora.minute * 60 + ahora.second) / 86400
        return dias_transcurridos / 7

    if datetime.now(ZONA_NY).weekday() > 4:  # sabado/domingo: semana ya cerrada a estos efectos
        return 1.0
    dias_completos = datetime.now(ZONA_NY).weekday()  # 0 lunes, ..., 4 viernes
    return (dias_completos + _fraccion_transcurrida_del_dia(mercado)) / 5


_cache_largas_por_dia = {}  # {"<tf nombre>": {"fecha", "modo", "ultima_actualizacion", "valores": {ticker: bool|None}}}


def _resultados_largas_cacheados(tickers, tf, pedir_fn, mercado):
    hoy = datetime.now(ZONA_NY).date()
    fraccion = (_fraccion_transcurrida_del_dia(mercado) if tf["nombre"] == "1 dia"
                else _fraccion_transcurrida_de_la_semana(mercado))
    modo = "en_curso" if fraccion >= UMBRAL_FRACCION_VELA_EN_CURSO else "cerrada"

    cache_tf = _cache_largas_por_dia.get(tf["nombre"])
    valido = (
        cache_tf is not None and cache_tf["fecha"] == hoy and cache_tf["modo"] == modo
        and all(t in cache_tf["valores"] for t in tickers)
        and (modo == "cerrada"
             or time.monotonic() - cache_tf["ultima_actualizacion"] < INTERVALO_REFRESCO_VELA_EN_CURSO_SEGUNDOS)
    )
    if valido:
        return {t: cache_tf["valores"][t] for t in tickers}

    velas_por_ticker = pedir_fn(tickers, tf["timeframe"], tf["duration_dias"])
    valores = {t: macd_alcista_o_bajista(velas_por_ticker.get(t, []), tf["tipo"], modo) for t in tickers}
    _cache_largas_por_dia[tf["nombre"]] = {
        "fecha": hoy, "modo": modo, "ultima_actualizacion": time.monotonic(), "valores": valores,
    }
    return valores


def analizar_todos_los_activos(tickers):
    """Pide las temporalidades CORTAS para TODOS los tickers en lote (una
    peticion por temporalidad); las LARGAS (dia/semana) se sirven del cache
    diario en vez de pedirse en cada ciclo (ver _resultados_largas_cacheados).
    Devuelve {ticker: decision} + {ticker: precio_actual (ultimo cierre de
    1 minuto)}."""
    velas_por_temporalidad = {}
    resultados_largas = {}
    for tf in TEMPORALIDADES:
        if tf["tipo"] == "larga":
            resultados_largas[tf["nombre"]] = _resultados_largas_cacheados(tickers, tf, pedir_velas_lote, "US")
            continue
        velas_por_temporalidad[tf["nombre"]] = pedir_velas_lote(tickers, tf["timeframe"], tf["duration_dias"])

    # Precio actual: sigue viniendo de 1 minuto (ver TIMEFRAME_PRECIO_ACTUAL),
    # pedido aparte porque esa temporalidad ya no esta en TEMPORALIDADES
    # (dic. 2026, peticion del usuario: 1 minuto deja de afectar a la
    # decision de compra, pero el precio actual sigue necesitando el dato
    # mas reciente posible).
    velas_precio_actual = pedir_velas_lote(tickers, TIMEFRAME_PRECIO_ACTUAL, DURATION_DIAS_PRECIO_ACTUAL)

    decisiones = {}
    precios = {}
    for ticker in tickers:
        detalle = {}
        for tf in TEMPORALIDADES:
            if tf["tipo"] == "larga":
                detalle[tf["nombre"]] = resultados_largas[tf["nombre"]].get(ticker)
                continue
            velas = velas_por_temporalidad[tf["nombre"]].get(ticker, [])
            detalle[tf["nombre"]] = macd_alcista_o_bajista(velas, tf["tipo"])
        decisiones[ticker] = decidir_senal(detalle)

        velas_1min = velas_precio_actual.get(ticker, [])
        precios[ticker] = float(velas_1min[-1].close) if velas_1min else None

    return decisiones, precios


def precio_actual_ticker(ticker):
    """Precio actual de UN solo ticker (usado para decisiones de venta,
    fuera del analisis en lote de compras)."""
    resultado = pedir_velas_lote([ticker], TIMEFRAME_PRECIO_ACTUAL, DURATION_DIAS_PRECIO_ACTUAL)
    velas = resultado.get(ticker, [])
    return float(velas[-1].close) if velas else None


# --- Cripto: mismas funciones de arriba, pero con CryptoHistoricalDataClient/
# CryptoBarsRequest en vez de StockHistoricalDataClient/StockBarsRequest (los
# simbolos de cripto no se pueden pedir con el cliente de acciones). El resto
# de la logica de analisis (MACD, decidir_senal) es la misma, se reutiliza
# tal cual -no hace falta duplicarla, solo la parte de "de donde vienen las
# velas"-.
_crypto_data_client = CryptoHistoricalDataClient(ALPACA_API_KEY, ALPACA_SECRET_KEY)
_forzar_timeout_por_defecto(_crypto_data_client)


def pedir_velas_lote_cripto(tickers, timeframe, duration_dias):
    """Version de pedir_velas_lote() para cripto."""
    inicio = datetime.now(ZONA_NY) - timedelta(days=duration_dias)
    peticion = CryptoBarsRequest(symbol_or_symbols=tickers, timeframe=timeframe, start=inicio)

    for intento in range(1, INTENTOS_MAXIMOS_DATOS + 1):
        try:
            barset = _crypto_data_client.get_crypto_bars(peticion)
            resultado = {t: list(barset.data.get(t, [])) for t in tickers}
            if any(resultado.values()):
                return resultado
        except Exception as e:
            log(f"ERROR al pedir velas de cripto en lote (intento {intento}/{INTENTOS_MAXIMOS_DATOS}): "
                f"{type(e).__name__}: {e}")
        if intento < INTENTOS_MAXIMOS_DATOS:
            log(f"CRIPTO: sin datos en el intento {intento}/{INTENTOS_MAXIMOS_DATOS}, "
                f"reintentando en {ESPERA_ENTRE_INTENTOS_DATOS_SEGUNDOS}s...")
            time.sleep(ESPERA_ENTRE_INTENTOS_DATOS_SEGUNDOS)
        else:
            log(f"CRIPTO: sin datos tras el ultimo intento ({intento}/{INTENTOS_MAXIMOS_DATOS}), "
                f"se sigue con lo que haya (posiblemente vacio para algunas monedas).")

    return {t: [] for t in tickers}


def analizar_todos_los_activos_cripto(tickers):
    """Version de analizar_todos_los_activos() para cripto: las LARGAS
    (dia/semana) tambien usan el cache diario compartido (ver
    _resultados_largas_cacheados) - cripto no tiene "cierre" de mercado,
    pero tampoco tiene sentido recalcular la tendencia semanal en cada
    ciclo de 1 minuto."""
    velas_por_temporalidad = {}
    resultados_largas = {}
    for tf in TEMPORALIDADES:
        if tf["tipo"] == "larga":
            resultados_largas[tf["nombre"]] = _resultados_largas_cacheados(tickers, tf, pedir_velas_lote_cripto, "CRYPTO")
            continue
        velas_por_temporalidad[tf["nombre"]] = pedir_velas_lote_cripto(tickers, tf["timeframe"], tf["duration_dias"])

    # Precio actual: ver comentario equivalente en analizar_todos_los_activos().
    velas_precio_actual = pedir_velas_lote_cripto(tickers, TIMEFRAME_PRECIO_ACTUAL, DURATION_DIAS_PRECIO_ACTUAL)

    decisiones = {}
    precios = {}
    for ticker in tickers:
        detalle = {}
        for tf in TEMPORALIDADES:
            if tf["tipo"] == "larga":
                detalle[tf["nombre"]] = resultados_largas[tf["nombre"]].get(ticker)
                continue
            velas = velas_por_temporalidad[tf["nombre"]].get(ticker, [])
            detalle[tf["nombre"]] = macd_alcista_o_bajista(velas, tf["tipo"])
        decisiones[ticker] = decidir_senal(detalle)

        velas_1min = velas_precio_actual.get(ticker, [])
        precios[ticker] = float(velas_1min[-1].close) if velas_1min else None

    return decisiones, precios


def precio_actual_ticker_cripto(ticker):
    """Version de precio_actual_ticker() para cripto."""
    resultado = pedir_velas_lote_cripto([ticker], TIMEFRAME_PRECIO_ACTUAL, DURATION_DIAS_PRECIO_ACTUAL)
    velas = resultado.get(ticker, [])
    return float(velas[-1].close) if velas else None


def macd_5min_bajista_cripto(ticker):
    resultado = pedir_velas_lote_cripto([ticker], TimeFrame(5, TimeFrameUnit.Minute), 5)
    velas = resultado.get(ticker, [])
    if len(velas) < 35:
        return None
    cierres = pd.Series([float(v.close) for v in velas])
    macd, linea_senal, _ = calcular_macd(cierres)
    return bool(macd.iloc[-1] < linea_senal.iloc[-1])


def macd_5min_bajista_cripto_2_velas(ticker):
    """Version 'reforzada' de macd_5min_bajista_cripto(): exige que las DOS
    ultimas velas de 5 min (no solo la ultima) tengan MACD por debajo de su
    linea de señal - ver macd_5min_bajista_2_velas() (acciones) y
    TRAILING_STOP_VENTA_PCT/UMBRAL_BENEFICIO_CRYPTO_PCT mas abajo (peticion
    del usuario, sept. 2026: extender el trailing stop + refuerzo a cripto)."""
    resultado = pedir_velas_lote_cripto([ticker], TimeFrame(5, TimeFrameUnit.Minute), 5)
    velas = resultado.get(ticker, [])
    if len(velas) < 36:
        return None
    cierres = pd.Series([float(v.close) for v in velas])
    macd, linea_senal, _ = calcular_macd(cierres)
    return bool(macd.iloc[-1] < linea_senal.iloc[-1] and macd.iloc[-2] < linea_senal.iloc[-2])


def macd_5min_alcista_cripto(ticker):
    """Version 'alcista' de macd_5min_bajista_cripto(): la ultima vela de 5
    min tiene el MACD por ENCIMA de su linea de señal. Se usa como veto del
    scale-out (venta parcial) del trailing stop, no del trailing total -ver
    el comentario junto a MARGEN_MINIMO_VENTA_PCT y el uso en
    decidir_accion_venta()-. Una sola vela (no las 2 de la version anterior,
    macd_5min_alcista_cripto_2_velas()) - ver macd_5min_alcista() (acciones)
    para el caso real (WMT) que motivo relajar esta condicion."""
    resultado = pedir_velas_lote_cripto([ticker], TimeFrame(5, TimeFrameUnit.Minute), 5)
    velas = resultado.get(ticker, [])
    if len(velas) < 35:
        return None
    cierres = pd.Series([float(v.close) for v in velas])
    macd, linea_senal, _ = calcular_macd(cierres)
    return bool(macd.iloc[-1] > linea_senal.iloc[-1])


def estimar_comision_cripto_alpaca(valor_operacion):
    """Comision REAL de Alpaca para cripto (a diferencia de acciones, sin
    comision). Ver COMISION_CRIPTO_ALPACA_PCT."""
    if valor_operacion <= 0:
        return 0.0
    return valor_operacion * COMISION_CRIPTO_ALPACA_PCT


def calcular_exposicion_total_cripto_usd(posiciones):
    """Suma el valor de mercado (market_value) de TODAS las posiciones de
    cripto abiertas -para el limite propio LIMITE_EXPOSICION_CRYPTO_TOTAL_PCT,
    ver revisar_compras_cripto()."""
    return sum(float(p.market_value) for p in posiciones if es_cripto(p.symbol))


def calcular_exposicion_alto_riesgo_usd(posiciones):
    """Suma el valor de mercado de TODAS las posiciones -acciones Y cripto
    juntas- que esten en ACTIVOS_ALTO_RIESGO (TQQQ/SOXL/SMCI/toda la
    cripto). Para el limite conjunto LIMITE_EXPOSICION_ALTO_RIESGO_TOTAL_PCT
    (nov. 2026, peticion del usuario), compartido entre revisar_compras() y
    revisar_compras_cripto() -cada una lo calcula de nuevo al principio de
    su propio ciclo, en vivo contra el broker, igual que ya hace
    calcular_exposicion_total_cripto_usd()."""
    return sum(float(p.market_value) for p in posiciones if p.symbol in ACTIVOS_ALTO_RIESGO)


# --- Comisiones: se asume 0 EUR en compras Y en ventas (a peticion expresa
# del usuario). NOTA: en la realidad Alpaca sigue repercutiendo tasas
# regulatorias minimas de SEC/FINRA en ventas (unos pocos centimos por cada
# operacion, del orden de 0.0023% + 0.000119 USD/accion) que no son
# comision de Alpaca sino de la SEC/FINRA -pero son tan pequeñas para el
# tamaño de esta cartera que se ignoran a proposito para simplificar el
# calculo de beneficio neto-.


# --- Cliente de trading ---
_trading_client = TradingClient(ALPACA_API_KEY, ALPACA_SECRET_KEY, paper=ALPACA_PAPER)
_forzar_timeout_por_defecto(_trading_client)

ESPERA_MAXIMA_ESTADO_ORDEN_SEGUNDOS = 10
INTERVALO_CHEQUEO_ESTADO_ORDEN_SEGUNDOS = 0.5
ESTADOS_FINALES_ORDEN = {"filled", "canceled", "rejected", "expired", "done_for_day"}


def esperar_estado_final_orden(order_id, espera_maxima=ESPERA_MAXIMA_ESTADO_ORDEN_SEGUNDOS):
    """Espera a que la orden llegue a un estado final, igual que
    esperar_estado_final_orden() en bot_completo.py (evita fiarse de un
    estado transitorio leido demasiado pronto)."""
    transcurrido = 0.0
    estado = "unknown"
    while transcurrido < espera_maxima:
        try:
            orden = _trading_client.get_order_by_id(order_id)
            estado = str(orden.status.value if hasattr(orden.status, "value") else orden.status).lower()
        except Exception as e:
            log(f"ERROR al consultar el estado de la orden {order_id}: {type(e).__name__}: {e}")
            return "unknown"
        if estado in ESTADOS_FINALES_ORDEN:
            return estado
        time.sleep(INTERVALO_CHEQUEO_ESTADO_ORDEN_SEGUNDOS)
        transcurrido += INTERVALO_CHEQUEO_ESTADO_ORDEN_SEGUNDOS
    return estado


def obtener_cantidad_posicion_real(ticker):
    """Cantidad real de una posicion consultando directamente la cuenta (0.0
    si no hay). Version de bot_completo.py/IBKR para Alpaca."""
    for p in obtener_posiciones():
        if p.symbol == ticker:
            return float(p.qty)
    return 0.0


ESPERA_MAXIMA_CONFIRMACION_TARDIA_SEGUNDOS = 60
INTERVALO_CHEQUEO_CONFIRMACION_TARDIA_SEGUNDOS = 5


def verificar_orden_no_confirmada(ticker, cantidad_antes, prefijo_log, orden_id=None):
    """BUG REAL DE PRODUCCION (sept. 2026, caso real: una compra de WMT y,
    despues, una venta de AAPL fuera de sesion regular, se ejecutaron de
    verdad pero no quedaron registradas en el historial ni avisadas por
    Telegram): esperar_estado_final_orden() solo espera
    ESPERA_MAXIMA_ESTADO_ORDEN_SEGUNDOS (10s) antes de rendirse. Una orden
    LIMITADA fuera de sesion regular (poca liquidez en pre/postmercado)
    puede tardar mas que eso en rellenarse, y aun asi acabar ejecutandose
    poco despues.

    Caso AAPL real (15/16 sept. 2026): la orden se coloco a las 01:56:27 y
    la posicion no habia cambiado todavia a los 2s (01:56:29) -la unica
    comprobacion que se hacia entonces-, pero el correo de confirmacion de
    Alpaca confirma que se ejecuto de verdad sobre los 30-40s despues. Un
    solo chequeo a los 2s es demasiado poco para una orden fuera de sesion:
    ahora se reintenta cada INTERVALO_CHEQUEO_CONFIRMACION_TARDIA_SEGUNDOS
    (5s) hasta ESPERA_MAXIMA_CONFIRMACION_TARDIA_SEGUNDOS (60s) en total,
    parando en cuanto se detecta el cambio.

    BUG REAL DE PRODUCCION (oct. 2026, caso real: venta de DIS el 22 oct.
    -0,1742 acciones- que NUNCA aparecio en el historial ni en Telegram,
    solo se descubrio por el ajuste automatico de verificar_historial_
    completo() minutos despues, con el correo de Alpaca confirmando la
    ejecucion real): si al cabo de los 60s de arriba la posicion TODAVIA no
    ha cambiado, antes se daba la orden por "no ejecutada" y se abandonaba
    SIN CANCELARLA -seguia viva en el libro de Alpaca, fuera ya de
    cualquier seguimiento del bot-. Si esa orden acababa rellenandose mas
    tarde por su cuenta (nada raro en una LIMITADA DAY que se queda
    abierta), la ejecucion real quedaba completamente huerfana: ni
    registrada ni avisada, solo visible horas despues via la reconciliacion
    de verificar_historial_completo(). Ahora, si se pasa `orden_id`, se
    cancela explicitamente la orden al rendirse -igual que ya hace
    cancelar_ordenes_abiertas() antes de la SIGUIENTE orden del mismo
    ticker, pero sin esperar a que haya una señal nueva para ese ticker-."""
    transcurrido = 0.0
    cantidad_ahora = cantidad_antes
    while transcurrido < ESPERA_MAXIMA_CONFIRMACION_TARDIA_SEGUNDOS:
        time.sleep(INTERVALO_CHEQUEO_CONFIRMACION_TARDIA_SEGUNDOS)
        transcurrido += INTERVALO_CHEQUEO_CONFIRMACION_TARDIA_SEGUNDOS
        cantidad_ahora = obtener_cantidad_posicion_real(ticker)
        if abs(cantidad_ahora - cantidad_antes) > 1e-6:
            log(f"{prefijo_log} - la posicion SI cambio de verdad ({cantidad_antes:g} -> {cantidad_ahora:g}) "
                f"pese al estado no confirmado como 'filled' (ejecucion tardia de una orden limitada, "
                f"detectada tras {transcurrido:.0f}s).")
            return cantidad_ahora
    log(f"{prefijo_log} - la posicion NO ha cambiado ({cantidad_ahora:g}) tras "
        f"{ESPERA_MAXIMA_CONFIRMACION_TARDIA_SEGUNDOS}s: confirmado que la orden no se ejecuto.")
    if orden_id is not None:
        try:
            _trading_client.cancel_order_by_id(orden_id)
            log(f"{prefijo_log} - orden {orden_id} cancelada tras no confirmarse, para que no pueda "
                f"rellenarse mas tarde sin que el bot se entere.")
        except Exception as e:
            log(f"{prefijo_log} - no se pudo cancelar la orden {orden_id} tras no confirmarse: "
                f"{type(e).__name__}: {e}")
    return cantidad_ahora


def _registrar_venta_a_posteriori(ticker, cantidad_antes, cantidad_ahora, precio_actual, coste_medio,
                                   etiqueta_accion, calcular_comision=None):
    """Mismo tratamiento que _registrar_venta_a_posteriori() en
    bot_completo.py: cuando una orden de VENTA no confirma 'filled' pero
    verificar_orden_no_confirmada() detecta que la posicion SI bajo de
    verdad, registra la venta a posteriori en vez de dejarla fuera del
    historial/Telegram solo porque el estado de la orden no fue fiable.
    cantidad_ejecutada se deduce de la diferencia de posicion real (no hay
    un precio de ejecucion fiable por esta via, asi que precio_actual es la
    mejor aproximacion disponible). Si calcular_comision se pasa (cripto,
    que SI cobra comision), se resta del beneficio bruto; si no (acciones,
    sin comision), el beneficio es directamente el bruto. Si la posicion
    quedo en ~0, se trata como venta TOTAL (se olvida el seguimiento del
    trailing stop). Devuelve True si de verdad se registro una venta (el
    llamador lo usa para saber si debe marcar_scale_out_realizado()),
    False si no hubo ninguna ejecucion real que registrar."""
    cantidad_ejecutada = cantidad_antes - cantidad_ahora
    if cantidad_ejecutada <= 1e-6:
        return False
    beneficio_pct_bruto = (precio_actual - coste_medio) / coste_medio * 100
    beneficio_usd_bruto = cantidad_ejecutada * (precio_actual - coste_medio)
    if calcular_comision:
        comision_total = calcular_comision(cantidad_ejecutada, precio_actual)
        valor_compra = cantidad_ejecutada * coste_medio
        comision_pct = (comision_total / valor_compra * 100) if valor_compra else 0.0
        beneficio_pct_real = beneficio_pct_bruto - comision_pct
        beneficio_usd_real = beneficio_usd_bruto - comision_total
    else:
        beneficio_pct_real = beneficio_pct_bruto
        beneficio_usd_real = beneficio_usd_bruto
    registrar_operacion_historial(ticker, "VENTA", cantidad_ejecutada, precio_actual,
                                   coste_medio=coste_medio, beneficio_pct=beneficio_pct_real)
    notificar_telegram(formatear_notificacion_venta(
        etiqueta_accion, ticker, cantidad_ejecutada, precio_actual, beneficio_pct_real, beneficio_usd_real,
        decimales_cantidad=6, sufijo="[confirmado a posteriori: el estado de la orden no fue fiable]"))
    if cantidad_ahora <= 1e-6:
        registrar_venta_total(ticker, precio_actual)
    return True


def cancelar_ordenes_abiertas(ticker):
    """Cancela cualquier orden todavia ABIERTA (no rellenada) de un ticker,
    antes de mandar una orden nueva. Bug real visto en produccion (agosto
    2026, META en premercado): una orden limitada anterior que se quedo sin
    rellenar (el precio se alejo del limite) se queda "viva" en Alpaca
    reteniendo TODA la cantidad de la posicion (held_for_orders); el
    siguiente intento de venta, aunque la posicion siga apareciendo con
    cantidad > 0, es rechazado por la API con "insufficient qty available
    for order (... available: 0)". Cancelando cualquier orden abierta antes
    de operar, la cantidad vuelve a estar disponible para la orden nueva.

    BUG REAL DE PRODUCCION (oct. 2026, misma familia que el de DIS -ver
    verificar_orden_no_confirmada()-): entre consultar las ordenes abiertas
    y que la cancelacion surta efecto hay una ventana de tiempo en la que
    Alpaca puede rellenar la orden de todas formas (total o PARCIALMENTE)
    -gana la carrera a la cancelacion-. Antes esto se registraba igual como
    "cancelada", sin comprobar el relleno: esa ejecucion real quedaba
    completamente invisible hasta que verificar_historial_completo() la
    detectara (debounced, hasta 30-60 min despues). No se auto-registra
    aqui (esta funcion no sabe si la señal que viene despues es compra o
    venta, ni el coste medio para calcular beneficio, y el llamador en
    revisar_ventas() captura `cantidad` ANTES de esta llamada -auto-
    registrar aqui descuadraria esa cuenta-), pero al menos queda como un
    AVISO inmediato en el log en vez de desaparecer sin rastro."""
    try:
        ordenes_abiertas = _trading_client.get_orders(
            filter=GetOrdersRequest(status=QueryOrderStatus.OPEN, symbols=[ticker]))
    except Exception as e:
        log(f"{ticker} - no se pudieron consultar ordenes abiertas antes de operar: {type(e).__name__}: {e}")
        return
    for orden in ordenes_abiertas:
        try:
            _trading_client.cancel_order_by_id(orden.id)
            # Alpaca procesa la cancelacion de forma ASINCRONA (la orden pasa
            # primero por "pending_cancel"): si se manda la orden nueva justo
            # despues sin esperar, la cantidad puede seguir figurando como
            # retenida (held_for_orders) por la orden vieja todavia no
            # liberada del todo, y se repite el mismo error "insufficient
            # qty available" aunque el codigo SI intente cancelarla primero
            # (bug real visto en produccion: recurrio varios dias despues de
            # añadir la cancelacion, por esta condicion de carrera). Se
            # espera aqui a que la cancelacion llegue a un estado final
            # antes de continuar.
            estado_cancelacion = esperar_estado_final_orden(orden.id)
            if estado_cancelacion == "filled":
                log(f"{ticker} - AVISO: la orden abierta anterior ({orden.id}) se RELLENO DEL TODO "
                    f"-gano la carrera a la cancelacion- en vez de cancelarse. Esa ejecucion real NO "
                    f"se registra aqui (ver comentario de la funcion); verificar_historial_completo() "
                    f"la detectara y corregira en los proximos ciclos.")
                continue
            filled_qty = 0.0
            try:
                filled_qty = float(getattr(_trading_client.get_order_by_id(orden.id), "filled_qty", 0) or 0)
            except Exception:
                pass
            if filled_qty > 1e-6:
                log(f"{ticker} - AVISO: la orden abierta anterior ({orden.id}) se cancelo con un RELLENO "
                    f"PARCIAL de {filled_qty:g} antes de que la cancelacion surtiera efecto del todo. Esa "
                    f"parte ejecutada NO se registra aqui (ver comentario de la funcion); "
                    f"verificar_historial_completo() la detectara y corregira en los proximos ciclos.")
            else:
                log(f"{ticker} - orden abierta anterior ({orden.id}) cancelada antes de mandar una nueva "
                    f"(estado final: {estado_cancelacion}).")
        except Exception as e:
            log(f"{ticker} - no se pudo cancelar la orden abierta {orden.id}: {type(e).__name__}: {e}")


# --- Historial persistente de operaciones ejecutadas (compras y ventas) ---
# La API de Alpaca no da directamente el beneficio realizado de cada venta
# (get_orders() devuelve la orden, pero no el coste medio de compra en el
# momento de vender), asi que se registra aqui mismo, justo cuando ya se
# conoce ese dato, para poder consultar despues el estado de cartera y las
# operaciones cerradas de cualquier rango de fechas con cartera_alpaca.py.
# Solo registro, no participa en ninguna decision de trading.
ARCHIVO_HISTORIAL_OPERACIONES = "historial_operaciones_alpaca.json"


def cargar_historial_operaciones():
    try:
        with open(ARCHIVO_HISTORIAL_OPERACIONES, "r", encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def registrar_operacion_historial(ticker, lado, cantidad, precio, coste_medio=None, beneficio_pct=None,
                                   nota=None):
    registro = {
        "fecha_hora": datetime.now().isoformat(timespec="seconds"),
        "ticker": ticker,
        "lado": lado,  # "COMPRA" o "VENTA"
        "cantidad": cantidad,
        "precio": precio,
        # Modo de la cuenta en el momento de la operacion (peticion del
        # usuario, sept. 2026: poder distinguir desde Telegram que
        # operaciones fueron con dinero real y cuales de cuando el bot
        # corria en paper -el historial se acumula entre cambios de modo,
        # sin este campo no habria forma de saberlo a posteriori-).
        "modo": "PAPER" if ALPACA_PAPER else "REAL",
    }
    if coste_medio is not None:
        registro["coste_medio"] = coste_medio
    if beneficio_pct is not None:
        registro["beneficio_pct"] = beneficio_pct
    # Nota opcional (sept. 2026): usada por verificar_historial_completo()
    # para marcar los ajustes automaticos que ella misma inserta -no son
    # operaciones reales ejecutadas por el bot, sino una correccion de
    # cantidad para que el historial vuelva a explicar lo que Alpaca dice
    # tener de verdad-. No afecta a ningun calculo, solo queda como rastro.
    if nota is not None:
        registro["nota"] = nota
    try:
        operaciones = cargar_historial_operaciones()
        operaciones.append(registro)
        with open(ARCHIVO_HISTORIAL_OPERACIONES, "w", encoding="utf-8") as f:
            json.dump(operaciones, f, indent=2, sort_keys=True)
    except OSError as e:
        log(f"No se pudo guardar el historial de operaciones ({ARCHIVO_HISTORIAL_OPERACIONES}): {type(e).__name__}: {e}")


_MESES_ES = ["ENE", "FEB", "MAR", "ABR", "MAY", "JUN", "JUL", "AGO", "SEP", "OCT", "NOV", "DIC"]


def formatear_fecha_corta(fecha_hora_iso):
    """'2026-09-03T15:09:12' -> '03 SEP'. Igual que _formatear_fecha_corta()
    de cartera_alpaca.py (mismo formato de fecha en toda la app)."""
    fecha = datetime.fromisoformat(fecha_hora_iso)
    return f"{fecha.day:02d} {_MESES_ES[fecha.month - 1]}"


def formatear_duracion(delta):
    """Igual que _formatear_duracion() de cartera_alpaca.py."""
    segundos = int(delta.total_seconds())
    if segundos < 60:
        return f"{segundos}s"
    minutos = segundos // 60
    if minutos < 60:
        return f"{minutos}min"
    horas, minutos_resto = divmod(minutos, 60)
    if horas < 24:
        return f"{horas}h {minutos_resto:02d}min" if minutos_resto else f"{horas}h"
    dias, horas_resto = divmod(horas, 24)
    return f"{dias}d {horas_resto}h" if horas_resto else f"{dias}d"


# BUG REAL DE PRODUCCION (sept. 2026, caso real: BTC/USD mostraba "abierta
# desde 14 SEP" en ventas de posiciones que en realidad se habian cerrado y
# reabierto varias veces esa misma semana): el umbral para considerar una
# posicion "cerrada del todo" estaba en 1e-9, pero una venta de cripto rara
# vez deja el saldo EXACTAMENTE a 0 -Alpaca ejecuta un poquito menos de lo
# vendido (p.ej. comprar 0.000481, vender 0.000480 deja un resto de
# 0.000001, mil veces mayor que el umbral de entonces)-, asi que ese resto
# de redondeo nunca se consideraba "cerrado" y la fecha de apertura original
# se seguia arrastrando indefinidamente en vez de resetearse con cada
# recompra. Subido a un valor que absorbe ese resto de redondeo sin
# confundirlo con una posicion pequeña pero real.
UMBRAL_POSICION_CERRADA_DUST = 1e-5


def _texto_apertura_desde(ticker, hasta_fecha_hora):
    """Busca en el historial (mismo ticker, mismo modo REAL/PAPER que
    ahora mismo) la COMPRA que abrio la racha actual -recorriendo
    cronologicamente, acumulando con cada COMPRA y descontando con cada
    VENTA, olvidando la apertura cada vez que la cantidad cae a ~0
    (UMBRAL_POSICION_CERRADA_DUST)- y devuelve un fragmento " (abierta
    desde DD MES, Xh Ymin)" para las notificaciones de venta (peticion del
    usuario, sept. 2026: saber cuanto ha durado una posicion sin tener que
    consultarlo aparte). Cadena vacia si no hay ninguna compra previa
    registrada (dato incompleto).

    BUG REAL DE PRODUCCION (oct. 2026, casos reales: T/WMT/XOM mostraban
    "abierta desde" la fecha de una correccion automatica de
    verificar_historial_completo(), no la fecha real de la primera compra -
    para T, hasta 9 dias de diferencia, porque la compra real que abrio la
    posicion (15 sept) nunca se registro -el bug original de "compra de T
    no registrada"-, y se descubrio y corrigio el 24 sept con una COMPRA
    sintetica a precio de mercado DE ESE DIA, no el precio/fecha real de
    la compra-): una COMPRA sintetica (marcada con "nota") NO representa el
    momento real en que se abrio la posicion, solo reconcilia una cantidad
    que ya estaba en Alpaca de antes por un hueco de registro previo. Si
    fuera la que "abre" la racha (cantidad_actual en ~0 justo antes), NO se
    usa su fecha como apertura -se deja fecha_apertura en None (desconocida)
    en vez de anclarla a una fecha equivocada-; su cantidad SI se sigue
    sumando con normalidad, solo cambia si cuenta como apertura fiable."""
    modo_actual = "PAPER" if ALPACA_PAPER else "REAL"
    cantidad_actual = 0.0
    fecha_apertura = None
    for o in cargar_historial_operaciones():
        if o["ticker"] != ticker or o.get("modo", "PAPER") != modo_actual:
            continue
        if o["fecha_hora"] > hasta_fecha_hora:
            continue
        if o["lado"] == "COMPRA":
            if cantidad_actual <= UMBRAL_POSICION_CERRADA_DUST:
                fecha_apertura = o["fecha_hora"] if o.get("nota") is None else None
            cantidad_actual += o["cantidad"]
        else:
            cantidad_actual = max(0.0, cantidad_actual - o["cantidad"])
    if fecha_apertura is None:
        return ""
    duracion = formatear_duracion(datetime.fromisoformat(hasta_fecha_hora) - datetime.fromisoformat(fecha_apertura))
    return f" (abierta desde {formatear_fecha_corta(fecha_apertura)}, {duracion})"


def formatear_notificacion_compra(ticker, cantidad, precio, decimales_cantidad=4, unidad="acciones", sufijo=""):
    """Mensaje de Telegram para una compra ejecutada, en varias lineas en
    vez de un solo parrafo denso -peticion del usuario, sept. 2026, para
    que sea mas facil de leer de un vistazo en el movil-."""
    total = cantidad * precio
    lineas = [f"🟢 COMPRA <b>{ticker}</b>",
              f"Cantidad: {formato_es(cantidad, decimales_cantidad)} {unidad}",
              f"Precio: {formato_es(precio)} USD",
              f"Total: {formato_es(total)} USD"]
    if sufijo:
        lineas.append(sufijo)
    return "\n".join(lineas)


def formatear_notificacion_venta(etiqueta_accion, ticker, cantidad, precio, beneficio_pct, beneficio_usd,
                                  decimales_cantidad=4, unidad="acciones", sufijo=""):
    """Mensaje de Telegram para una venta ejecutada, en varias lineas
    (peticion del usuario, sept. 2026) e incluyendo desde cuando estaba
    abierta la posicion (misma peticion: "cuando pongas el mensaje de que
    se ha vendido, dime desde cuando lleva la posicion abierta") y cuanto
    dinero se ha ganado/perdido en USD, no solo el % (peticion del usuario,
    sept. 2026: "los mensajes de venta tienen que incluir cuanto dinero se
    gana en dolares"). Llamar DESPUES de registrar_operacion_historial() de
    esta misma venta -no afecta al calculo, la apertura que se busca es
    siempre una COMPRA anterior-."""
    total = cantidad * precio
    apertura = _texto_apertura_desde(ticker, datetime.now().isoformat(timespec="seconds"))
    lineas = [f"🔴 {etiqueta_accion} <b>{ticker}</b>",
              f"Cantidad: {formato_es(cantidad, decimales_cantidad)} {unidad}",
              f"Precio: {formato_es(precio)} USD",
              f"Total: {formato_es(total)} USD",
              f"Beneficio: {formato_es(beneficio_pct, signo=True)}% "
              f"({formato_es(beneficio_usd, signo=True)} USD)"]
    # Peticion del usuario (sept. 2026): "abierta desde" en su propia linea,
    # no pegado al final de la linea de Beneficio -apertura ya viene con un
    # espacio inicial " (abierta desde ...)" (formato compartido con
    # cartera_alpaca.py), asi que aqui solo se quita ese espacio sobrante.
    if apertura:
        lineas.append(apertura.strip())
    if sufijo:
        lineas.append(sufijo)
    return "\n".join(lineas)


# {ticker: diferencia detectada en la comprobacion anterior} - ver bug real
# WMT (oct. 2026) en el docstring de verificar_historial_completo().
_huecos_pendientes_confirmacion = {}


def verificar_historial_completo():
    """BUG REAL DE PRODUCCION (sept. 2026): una compra de T se ejecuto de
    verdad en Alpaca -confirmado en el extracto de "Activity" de la propia
    Alpaca- pero nunca quedo registrada en ARCHIVO_HISTORIAL_OPERACIONES
    (faltaba una COMPRA), y despues, con AAPL, dos VENTAS fuera de sesion
    regular tampoco quedaron registradas (verificar_orden_no_confirmada()
    solo esperaba 2s tras la orden, y la ejecucion tardia llego despues) -
    esta vez el historial se quedo pensando que la posicion seguia abierta
    cuando Alpaca ya la habia vendido del todo (falta una VENTA). En ambos
    casos el hueco solo se descubrio dias despues mirando el historial a
    mano, o gracias a los correos de confirmacion de Alpaca. Al activar
    esta comprobacion se descubrio que el hueco afectaba a MUCHOS mas
    tickers de los que se pensaba (peticion del usuario: "que el bot coja
    los datos de Alpaca" en vez de solo avisar).

    En vez de perseguir cada condicion de carrera por separado, esta
    comprobacion compara periodicamente, para cada ticker con posicion
    REAL/PAPER en Alpaca O CON OPERACIONES EN EL HISTORIAL, la cantidad que
    dice Alpaca contra la cantidad neta (compras menos ventas) que se
    deduce del historial local. Si no coinciden, en vez de solo avisar,
    AUTOCORRIGE el historial insertando una operacion sintetica (marcada
    con `nota`, no es una operacion real ejecutada por el bot) que cierra
    la diferencia -Alpaca con MAS de lo que el historial explica se
    corrige con una COMPRA sintetica, con MENOS con una VENTA sintetica-,
    usando el precio actual de la posicion si esta abierta (Position.
    current_price) o, si ya no hay posicion, el ultimo precio conocido de
    ese ticker en el propio historial (mejor aproximacion disponible, no
    hay forma de saber el precio real de una operacion que nunca se
    registro). Avisa por Telegram de la correccion aplicada. Al corregir
    la cantidad en el momento, el hueco no vuelve a aparecer en el
    siguiente ciclo -no hace falta ninguna deduplicacion de avisos-.

    BUG REAL DE PRODUCCION (oct. 2026, caso real: WMT recibio una COMPRA
    sintetica el 24 sept sin que hubiera NINGUN hueco real -el extracto de
    Activity de Alpaca de esas fechas no muestra ninguna operacion de WMT-,
    y luego "abierta desde" se anclo a esa fecha equivocada, 9 dias antes
    de lo real): esta funcion corregia a la primera, fiandose de una UNICA
    lectura de obtener_posiciones() -si esa lectura puntual es transitoriamente
    inconsistente (p.ej. una sincronizacion a medias en el lado de Alpaca),
    el hueco detectado es falso pero se corrige igual, de forma permanente.
    Ahora se exige que el MISMO hueco (mismo ticker, diferencia de cantidad
    practicamente igual, tolerancia _TOLERANCIA_HUECO_PERSISTENTE) se vea en
    DOS comprobaciones SEGUIDAS (~INTERVALO_REVISION_HISTORIAL_SEGUNDOS
    aparte) antes de corregir -la primera vez solo se anota como pendiente,
    sin tocar el historial ni avisar por Telegram. Un hueco real (como el
    de T, con una compra que de verdad falto por registrar) sigue
    corrigiendose, solo que con un ciclo de retraso; uno transitorio
    desaparece solo en la siguiente comprobacion (cantidad_real volvera a
    cuadrar) y nunca llega a corregirse."""
    modo_actual = "PAPER" if ALPACA_PAPER else "REAL"
    cantidades_historial = {}
    ultimo_precio_historial = {}
    for o in cargar_historial_operaciones():
        if o.get("modo", "PAPER") != modo_actual:
            continue
        cantidades_historial[o["ticker"]] = cantidades_historial.get(o["ticker"], 0.0) + (
            o["cantidad"] if o["lado"] == "COMPRA" else -o["cantidad"]
        )
        ultimo_precio_historial[o["ticker"]] = o["precio"]
    posiciones_reales = {p.symbol: p for p in obtener_posiciones()}
    cantidades_reales = {ticker: float(p.qty) for ticker, p in posiciones_reales.items()}
    tickers_a_revisar = set(cantidades_historial) | set(cantidades_reales)
    for ticker in tickers_a_revisar:
        cantidad_real = cantidades_reales.get(ticker, 0.0)
        cantidad_historial = cantidades_historial.get(ticker, 0.0)
        diferencia = cantidad_real - cantidad_historial
        if abs(diferencia) <= 1e-6:
            _huecos_pendientes_confirmacion.pop(ticker, None)
            continue
        diferencia_anterior = _huecos_pendientes_confirmacion.get(ticker)
        if diferencia_anterior is None or abs(diferencia - diferencia_anterior) > 1e-6:
            _huecos_pendientes_confirmacion[ticker] = diferencia
            log(f"AVISO: {ticker} tiene un POSIBLE hueco de historial (Alpaca {cantidad_real:g}, "
                f"historial {cantidad_historial:g}, {modo_actual}); se espera a que se confirme en "
                f"la siguiente comprobacion (~{INTERVALO_REVISION_HISTORIAL_SEGUNDOS // 60} min) "
                f"antes de corregirlo automaticamente.")
            continue
        del _huecos_pendientes_confirmacion[ticker]
        lado_ajuste = "COMPRA" if diferencia > 0 else "VENTA"
        cantidad_ajuste = abs(diferencia)
        pos = posiciones_reales.get(ticker)
        precio_ajuste = float(pos.current_price) if pos is not None and pos.current_price else \
            ultimo_precio_historial.get(ticker)
        if precio_ajuste is None:
            log(f"AVISO: {ticker} tiene un hueco de historial (Alpaca {cantidad_real:g}, historial "
                f"{cantidad_historial:g}, {modo_actual}) pero no hay ningun precio disponible para "
                f"corregirlo automaticamente, se omite este ciclo.")
            continue
        registrar_operacion_historial(ticker, lado_ajuste, cantidad_ajuste, precio_ajuste,
                                       nota="ajuste automatico: verificar_historial_completo")
        log(f"AJUSTE AUTOMATICO: {ticker} - Alpaca tiene {cantidad_real:g} pero el historial solo "
            f"explicaba {cantidad_historial:g} ({modo_actual}); se registra una {lado_ajuste} de "
            f"{cantidad_ajuste:g} a {precio_ajuste:g} para igualarlos.")
        notificar_telegram(
            f"🔧 <b>Historial corregido automáticamente: {ticker}</b>\n"
            f"Alpaca tiene {formato_es(cantidad_real, 4)} pero el historial local explicaba "
            f"{formato_es(cantidad_historial, 4)} ({modo_actual}).\n"
            f"Se ha añadido una {lado_ajuste} de {formato_es(cantidad_ajuste, 4)} a "
            f"{formato_es(precio_ajuste)} USD para igualar el historial con los datos reales de Alpaca."
        )


def obtener_ejecucion_real(order_id, cantidad_prevista, precio_previsto):
    """Tras confirmar que una orden ha quedado 'filled', intenta leer la
    cantidad y precio REALES de ejecucion (filled_qty/filled_avg_price). Si
    no estan disponibles por cualquier motivo, cae en los valores previstos
    -son solo para el registro historico, no afectan a ninguna decision-."""
    try:
        orden = _trading_client.get_order_by_id(order_id)
        cantidad_real = float(orden.filled_qty) if orden.filled_qty else cantidad_prevista
        precio_real = float(orden.filled_avg_price) if orden.filled_avg_price else precio_previsto
        return cantidad_real, precio_real
    except Exception:
        return cantidad_prevista, precio_previsto


def es_cantidad_fraccionaria(cantidad):
    return abs(cantidad - round(cantidad)) > 1e-6


def calcular_precio_limite_venta(precio_actual):
    return round(precio_actual * (1 - MARGEN_ORDEN_LIMITADA_VENTA_PCT / 100), 2)


def _normalizar_simbolo_cripto(symbol):
    """BUG REAL DE PRODUCCION (sept. 2026): Alpaca devuelve el simbolo de
    las posiciones de cripto ya abiertas SIN la barra (p.ej. 'LINKUSD'),
    mientras que TODO el resto del codigo usa el formato CON barra
    ('LINK/USD', igual que en ACTIVOS_CRYPTO, las ordenes de compra y las
    peticiones de datos). Como es_cripto() decide por la presencia de "/",
    estas posiciones se colaban como si fueran ACCIONES: revisar_ventas()
    las procesaba con el cliente de datos de ACCIONES (que nunca encuentra
    un ticker como 'LINKUSD' -> "no se pudo obtener precio actual, se
    omite." en bucle infinito) y revisar_ventas_cripto() no llegaba a
    verlas nunca (su filtro exige la barra). Resultado: el trailing stop de
    cripto no se aplicaba NUNCA a una posicion ya abierta, por grande que
    fuera el retroceso. Se reconstruye la barra comparando contra
    ACTIVOS_CRYPTO (que siempre la lleva) antes de que el simbolo llegue a
    ningun otro sitio del codigo."""
    if "/" in symbol:
        return symbol
    for cripto in ACTIVOS_CRYPTO:
        if cripto.replace("/", "") == symbol:
            return cripto
    return symbol


def obtener_posiciones(client=None):
    """Devuelve la lista de posiciones abiertas (solo largas: este bot
    nunca abre cortos). Acepta un `client` distinto del que usa el bot para
    operar (por defecto `_trading_client`, la cuenta REAL/PAPER activa) -
    usado por /carterapaper de telegram_bot.py para consultar la cuenta
    PAPER incluso cuando el bot esta operando en REAL (peticion del
    usuario, sept. 2026)."""
    cliente = client or _trading_client
    try:
        posiciones = [p for p in cliente.get_all_positions() if float(p.qty) > 0]
        for p in posiciones:
            p.symbol = _normalizar_simbolo_cripto(p.symbol)
        return posiciones
    except Exception as e:
        log(f"ERROR al obtener las posiciones abiertas: {type(e).__name__}: {e}")
        return []


def obtener_valor_total_cartera_usd():
    try:
        cuenta = _trading_client.get_account()
        return float(cuenta.portfolio_value)
    except Exception as e:
        log(f"ERROR al obtener el valor total de la cartera: {type(e).__name__}: {e}")
        return None


def obtener_efectivo_disponible_usd(client=None):
    """Devuelve el efectivo REALMENTE disponible para nuevas compras (no el
    valor total de la cartera), en USD. Se usa para no intentar comprar mas
    de lo que la cuenta puede permitirse de verdad, ademas de los limites
    por % ya existentes (peticion del usuario, sept. 2026). Acepta un
    `client` distinto del que usa el bot para operar -mismo patron que
    obtener_posiciones()-, usado por cartera_alpaca.py para mostrarlo en
    /cartera y en el resumen diario (peticion del usuario, sept. 2026:
    "quiero que el bot me avise tambien del cash que hay disponible para
    invertir")."""
    cliente = client or _trading_client
    try:
        cuenta = cliente.get_account()
        return float(cuenta.cash)
    except Exception as e:
        log(f"ERROR al obtener el efectivo disponible: {type(e).__name__}: {e}")
        return None


def obtener_valor_posicion_actual_usd(posiciones, ticker):
    for p in posiciones:
        if p.symbol == ticker and float(p.qty) > 0:
            return float(p.market_value)
    return 0.0


# --- Ventas ---
def revisar_ventas():
    # Las posiciones de cripto las gestiona revisar_ventas_cripto() aparte
    # (24/7, sin el chequeo de es_horario_operativo() de mas abajo, que es
    # especifico del mercado de acciones de US).
    posiciones = [p for p in obtener_posiciones() if not es_cripto(p.symbol)]
    if not posiciones:
        log("VENTAS: no hay posiciones de acciones abiertas.")
        return

    if not es_horario_operativo():
        log("VENTAS: fuera de horario operativo (4:00-20:00 ET), no se intenta vender nada este ciclo.")
        return

    # Poda del maximo de beneficio neto y de la marca de salida parcial
    # trackeados por posicion (ver TRAILING_STOP_VENTA_PCT/PORCENTAJE_SCALE_OUT
    # mas arriba): si un ticker de ACCION ya no esta entre las posiciones
    # abiertas (se vendio del todo), se olvida -si se vuelve a comprar mas
    # adelante, el trailing empieza de cero-. Los tickers de CRIPTO (con
    # "/") se ignoran aqui aposta -su propia poda vive en
    # revisar_ventas_cripto()-, ya que ambas funciones comparten el mismo
    # dict/set y esta corre en un ciclo distinto (130s vs 60s de cripto).
    tickers_vivos = {p.symbol for p in posiciones}
    for ticker_viejo in list(_maximo_beneficio_neto_por_posicion.keys()):
        if not es_cripto(ticker_viejo) and ticker_viejo not in tickers_vivos:
            cerrar_seguimiento_venta(ticker_viejo)

    log(f"\n########## VENTAS ##########")
    for pos in sorted(posiciones, key=lambda p: p.symbol):
        ticker = pos.symbol
        try:
            cantidad = float(pos.qty)
            coste_medio = float(pos.avg_entry_price)
            if cantidad <= 0 or coste_medio <= 0:
                continue

            precio_actual = precio_actual_ticker(ticker)
            if precio_actual is None:
                log(f"VENTAS: {ticker} - no se pudo obtener precio actual, se omite.")
                continue

            # Sin comision (ni de Alpaca ni de terceros, a peticion del usuario).
            beneficio_pct = (precio_actual - coste_medio) / coste_medio * 100
            verificar_umbral_caida(ticker, beneficio_pct)

            info_posicion = f"{cantidad:g} acciones, precio medio {coste_medio:.4f} USD"

            fuera_sesion = fuera_de_sesion_regular_us()

            if en_ventana_venta_forzada() and UMBRAL_BENEFICIO_PCT <= beneficio_pct <= BENEFICIO_MAX_VENTA_FORZADA_PCT:
                log(f"VENTAS: {ticker} - {info_posicion} - beneficio {beneficio_pct:.2f}%, "
                    f"dentro de los ultimos {MINUTOS_VENTA_FORZADA_ANTES_CIERRE} min antes del "
                    f"cierre -> VENTA FORZADA (orden a mercado).")
                # A mercado, no limitada (peticion del usuario, sept. 2026):
                # el objetivo de la venta forzada es GARANTIZAR la salida
                # antes del cierre, y una orden limitada corria el riesgo de
                # no ejecutarse a tiempo si el precio se alejaba del limite.
                cancelar_ordenes_abiertas(ticker)
                orden = MarketOrderRequest(symbol=ticker, qty=cantidad, side=OrderSide.SELL,
                                            time_in_force=TimeInForce.DAY)
                trade = _trading_client.submit_order(order_data=orden)
                estado = esperar_estado_final_orden(trade.id)
                log(f"VENTAS: {ticker} - orden a mercado, estado: {estado}")
                if estado == "filled":
                    cantidad_real, precio_real = obtener_ejecucion_real(trade.id, cantidad, precio_actual)
                    # Beneficio RECALCULADO con el precio REAL de ejecucion, no
                    # con precio_actual (el precio de referencia usado para
                    # DECIDIR vender, que puede quedar desfasado del precio real
                    # de una orden a mercado si hay slippage entre la decision y
                    # la ejecucion -bug real de produccion, sept. 2026: una
                    # venta de META parecia con beneficio positivo en Telegram
                    # pero en realidad se vendio mas barato de lo comprado-.
                    beneficio_pct_real = (precio_real - coste_medio) / coste_medio * 100
                    beneficio_usd_real = cantidad_real * (precio_real - coste_medio)
                    registrar_operacion_historial(ticker, "VENTA", cantidad_real, precio_real,
                                                   coste_medio=coste_medio, beneficio_pct=beneficio_pct_real)
                    notificar_telegram(formatear_notificacion_venta(
                        "VENTA FORZADA", ticker, cantidad_real, precio_real, beneficio_pct_real, beneficio_usd_real))
                    registrar_venta_total(ticker, precio_real)
                else:
                    cantidad_ahora = verificar_orden_no_confirmada(ticker, cantidad, f"VENTAS: {ticker}", trade.id)
                    _registrar_venta_a_posteriori(ticker, cantidad, cantidad_ahora, precio_actual,
                                                   coste_medio, "VENTA FORZADA")
                continue

            # Criterio de venta: trailing stop (principal) + 2 velas de 5min
            # bajistas seguidas (refuerzo) + salida parcial al alcanzar el
            # objetivo (peticion del usuario, sept. 2026) -ver
            # decidir_accion_venta()/PORCENTAJE_SCALE_OUT mas arriba-.
            accion, motivo = decidir_accion_venta(ticker, beneficio_pct, UMBRAL_BENEFICIO_PCT,
                                                   macd_alcista_fn=lambda: macd_5min_alcista(ticker))

            # El refuerzo tampoco puede vender por debajo del suelo de
            # seguridad (MARGEN_MINIMO_VENTA_PCT, 0.5% - coincide con
            # UMBRAL_BENEFICIO_PCT en acciones, asi que no cambia nada aqui,
            # pero queda explicito por si algun dia difieren).
            if accion == "MANTENER" and beneficio_pct >= MARGEN_MINIMO_VENTA_PCT:
                if macd_5min_bajista_2_velas(ticker):
                    accion, motivo = "VENTA_TOTAL", "2 velas de 5min bajistas seguidas"

            if accion == "MANTENER":
                log(f"VENTAS: {ticker} - {info_posicion} - beneficio {beneficio_pct:.2f}% {motivo} -> se mantiene.")
                continue

            cantidad_a_vender = cantidad
            if accion == "VENTA_PARCIAL":
                parcial = round(cantidad * PORCENTAJE_SCALE_OUT, DECIMALES_FRACCION)
                if parcial <= 0 or parcial >= cantidad:
                    accion, cantidad_a_vender = "VENTA_TOTAL", cantidad
                else:
                    cantidad_a_vender = parcial

            etiqueta_accion = "VENTA PARCIAL" if accion == "VENTA_PARCIAL" else "VENTA"

            if fuera_sesion:
                precio_limite = precio_actual
                log(f"VENTAS: {ticker} - {info_posicion} - beneficio {beneficio_pct:.2f}%, "
                    f"{motivo} -> {etiqueta_accion} de {cantidad_a_vender:g} (orden limitada al precio exacto, "
                    f"fuera de sesion regular).")
                orden = LimitOrderRequest(symbol=ticker, qty=cantidad_a_vender, limit_price=precio_limite,
                                           side=OrderSide.SELL, time_in_force=TimeInForce.DAY,
                                           extended_hours=True)
            else:
                # LIMITADA (no a mercado) con un margen acotado bajo el
                # precio de referencia (MARGEN_ORDEN_LIMITADA_VENTA_PCT,
                # 0.2%), IOC -mismo mecanismo que ya usaba cripto-. Bug
                # real de produccion (sept. 2026, casos reales: META y
                # despues SMCI vendidas con perdidas): una orden A MERCADO
                # no tiene ningun limite de precio, asi que el slippage
                # entre la decision (con beneficio_pct >= el suelo de
                # MARGEN_MINIMO_VENTA_PCT) y la ejecucion real podia acabar
                # vendiendo por debajo del suelo, incluso en perdidas. Con
                # esta orden limitada, el precio de ejecucion real nunca
                # puede ser peor que precio_limite; si el precio se mueve
                # mas rapido que eso, la orden IOC simplemente no se
                # ejecuta este ciclo (se sigue manteniendo la posicion) en
                # vez de venderse mas barato de lo aceptable.
                #
                # BUG REAL DE PRODUCCION (sept. 2026, el mismo dia que se
                # despliega este cambio): Alpaca RECHAZA toda orden con
                # cantidad fraccionaria y TimeInForce.IOC ("fractional
                # orders must be DAY orders", codigo 42210000) - y casi
                # todas las posiciones de este bot son fraccionarias (el
                # tamaño tipico por operacion es de $5-30). El resultado
                # real: NINGUNA venta principal de acciones llegaba a
                # ejecutarse, la orden fallaba y la posicion se quedaba sin
                # vender indefinidamente. Para cantidades fraccionarias se
                # usa DAY en su lugar -sigue dando la MISMA proteccion de
                # precio (nunca se ejecuta peor que precio_limite), solo
                # que si no se rellena al instante la orden queda abierta
                # en el libro en vez de cancelarse sola; cancelar_ordenes_
                # abiertas() ya cancela cualquier orden abierta de ese
                # ticker al principio del SIGUIENTE ciclo, asi que el
                # efecto practico es el mismo (se reintenta o se abandona)
                # solo que con la granularidad de un ciclo en vez de
                # instantanea. Las cantidades ENTERAS (sin fraccion) si
                # pueden seguir usando IOC, que Alpaca si admite para ellas.
                tif_venta = TimeInForce.DAY if es_cantidad_fraccionaria(cantidad_a_vender) else TimeInForce.IOC
                precio_limite = calcular_precio_limite_venta(precio_actual)
                log(f"VENTAS: {ticker} - {info_posicion} - beneficio {beneficio_pct:.2f}%, {motivo} -> "
                    f"{etiqueta_accion} de {cantidad_a_vender:g} (orden limitada a {precio_limite} USD, {tif_venta.value.upper()}).")
                orden = LimitOrderRequest(symbol=ticker, qty=cantidad_a_vender, limit_price=precio_limite,
                                           side=OrderSide.SELL, time_in_force=tif_venta)

            cancelar_ordenes_abiertas(ticker)
            trade = _trading_client.submit_order(order_data=orden)
            estado = esperar_estado_final_orden(trade.id)
            log(f"VENTAS: {ticker} - orden colocada, estado: {estado}")
            if estado == "filled":
                cantidad_real, precio_real = obtener_ejecucion_real(trade.id, cantidad_a_vender, precio_actual)
                # Beneficio RECALCULADO con el precio REAL de ejecucion (ver
                # comentario equivalente en la venta forzada, mas arriba).
                beneficio_pct_real = (precio_real - coste_medio) / coste_medio * 100
                beneficio_usd_real = cantidad_real * (precio_real - coste_medio)
                registrar_operacion_historial(ticker, "VENTA", cantidad_real, precio_real,
                                               coste_medio=coste_medio, beneficio_pct=beneficio_pct_real)
                notificar_telegram(formatear_notificacion_venta(
                    etiqueta_accion, ticker, cantidad_real, precio_real, beneficio_pct_real, beneficio_usd_real))
                if accion == "VENTA_TOTAL":
                    registrar_venta_total(ticker, precio_real)
                elif accion == "VENTA_PARCIAL":
                    marcar_scale_out_realizado(ticker)
            else:
                cantidad_ahora = verificar_orden_no_confirmada(ticker, cantidad, f"VENTAS: {ticker}", trade.id)
                se_vendio = _registrar_venta_a_posteriori(ticker, cantidad, cantidad_ahora, precio_actual,
                                                           coste_medio, etiqueta_accion)
                if se_vendio and accion == "VENTA_PARCIAL":
                    marcar_scale_out_realizado(ticker)
        except Exception as e:
            log(f"VENTAS: {ticker} - ERROR inesperado al procesar la posicion: {type(e).__name__}: {e}. Se omite.")


def macd_5min_bajista(ticker):
    resultado = pedir_velas_lote([ticker], TimeFrame(5, TimeFrameUnit.Minute), 5)
    velas = resultado.get(ticker, [])
    if len(velas) < 35:
        return None
    cierres = pd.Series([float(v.close) for v in velas])
    macd, linea_senal, _ = calcular_macd(cierres)
    return bool(macd.iloc[-1] < linea_senal.iloc[-1])


def macd_5min_bajista_2_velas(ticker):
    """Version 'reforzada' de macd_5min_bajista(): exige que las DOS
    ultimas velas de 5 min (no solo la ultima) tengan MACD por debajo de su
    linea de señal, para filtrar el ruido de una vela bajista suelta que
    resulta ser solo una pausa dentro de una subida mas larga. Solo se usa
    en el criterio de venta de ACCIONES (ver TRAILING_STOP_VENTA_PCT); no
    aplica a cripto, que sigue con macd_5min_bajista_cripto (una sola vela)."""
    resultado = pedir_velas_lote([ticker], TimeFrame(5, TimeFrameUnit.Minute), 5)
    velas = resultado.get(ticker, [])
    if len(velas) < 36:
        return None
    cierres = pd.Series([float(v.close) for v in velas])
    macd, linea_senal, _ = calcular_macd(cierres)
    return bool(macd.iloc[-1] < linea_senal.iloc[-1] and macd.iloc[-2] < linea_senal.iloc[-2])


def macd_5min_alcista(ticker):
    """Version 'alcista' de macd_5min_bajista(): la ultima vela de 5 min
    tiene el MACD por ENCIMA de su linea de señal.

    Peticion del usuario, sept. 2026 (a raiz de revisar el historial real de
    operaciones: SMCI y despues WMT vendieron media posicion por scale-out y
    recompraron casi al instante, porque el trailing stop no sabe nada del
    MACD que seguia diciendo "alcista" -las dos señales son independientes,
    ver decidir_accion_venta()-). Se usa como VETO del scale-out (venta
    parcial): si el MACD corto sigue alcista, se aplaza la venta parcial en
    vez de asegurar beneficio y recomprar segundos despues. El trailing stop
    TOTAL (la red de seguridad final) NO usa este veto -sigue siendo puro
    precio, sin esperar confirmacion de un indicador lento-.

    Se usa la version de UNA sola vela (no las 2 consecutivas de
    macd_5min_alcista_2_velas(), la version original de este veto) porque el
    caso real de WMT mostro que exigir 2 velas dejaba pasar ventas que se
    recompraban casi al instante -bastaba con que la vela justo anterior a
    la de la venta ya no fuera alcista para que el veto no se activara, pese
    a que la señal de compra (que mira otro combinado de temporalidades)
    volviera a activarse enseguida-. Peticion explicita del usuario: prioriza
    NO vender por encima de mantener el veto estricto, aunque eso signifique
    aplazar mas scale-outs de los estrictamente necesarios."""
    resultado = pedir_velas_lote([ticker], TimeFrame(5, TimeFrameUnit.Minute), 5)
    velas = resultado.get(ticker, [])
    if len(velas) < 35:
        return None
    cierres = pd.Series([float(v.close) for v in velas])
    macd, linea_senal, _ = calcular_macd(cierres)
    return bool(macd.iloc[-1] > linea_senal.iloc[-1])


def revisar_ventas_cripto():
    """Version de revisar_ventas() para cripto: SIN el chequeo de
    es_horario_operativo() (cripto es 24/7) y SIN "venta forzada antes del
    cierre" (no tiene un unico cierre diario del que calcular minutos-hasta-
    cierre, igual que en bot_completo.py/IBKR). Usa el umbral mas bajo
    UMBRAL_BENEFICIO_CRYPTO_PCT y la comision REAL de Alpaca para cripto
    (estimar_comision_cripto_alpaca), a diferencia de las acciones (sin
    comision, ver mas arriba)."""
    posiciones = [p for p in obtener_posiciones() if es_cripto(p.symbol)]

    # Poda del maximo/salida-parcial trackeados, solo para tickers de CRIPTO
    # (ver el comentario equivalente en revisar_ventas() - acciones-; ambas
    # funciones comparten el mismo dict/set pero podan cada una su propio
    # subconjunto, en su propio ciclo).
    tickers_cripto_vivos = {p.symbol for p in posiciones}
    for ticker_viejo in list(_maximo_beneficio_neto_por_posicion.keys()):
        if es_cripto(ticker_viejo) and ticker_viejo not in tickers_cripto_vivos:
            cerrar_seguimiento_venta(ticker_viejo)

    if not posiciones:
        return  # silencioso: se llama cada ciclo, no tiene sentido repetir "no hay posiciones"

    log(f"\n########## VENTAS - CRIPTO ##########")
    for pos in sorted(posiciones, key=lambda p: p.symbol):
        ticker = pos.symbol
        try:
            cantidad = float(pos.qty)
            coste_medio = float(pos.avg_entry_price)
            if cantidad <= 0 or coste_medio <= 0:
                continue

            precio_actual = precio_actual_ticker_cripto(ticker)
            if precio_actual is None:
                log(f"VENTAS: {ticker} - no se pudo obtener precio actual, se omite.")
                continue

            valor_compra = cantidad * coste_medio
            valor_venta = cantidad * precio_actual
            comision_total = estimar_comision_cripto_alpaca(valor_compra) + estimar_comision_cripto_alpaca(valor_venta)
            beneficio_pct_bruto = (precio_actual - coste_medio) / coste_medio * 100
            comision_total_pct = (comision_total / valor_compra * 100) if valor_compra else 0.0
            beneficio_pct = beneficio_pct_bruto - comision_total_pct
            verificar_umbral_caida(ticker, beneficio_pct)

            info_posicion = (f"{cantidad:g} unidades, precio medio {coste_medio:.4f} USD, "
                              f"comision estimada {comision_total:.2f} USD")

            # Mismo criterio que acciones (trailing stop + refuerzo de 2
            # velas + salida parcial, peticion del usuario, sept. 2026), con
            # el umbral y la comision propios de cripto.
            accion, motivo = decidir_accion_venta(ticker, beneficio_pct, UMBRAL_BENEFICIO_CRYPTO_PCT,
                                                   macd_alcista_fn=lambda: macd_5min_alcista_cripto(ticker))

            # El refuerzo tampoco puede vender por debajo del suelo de
            # seguridad (MARGEN_MINIMO_VENTA_PCT, 0.5%) aunque el umbral de
            # armado de cripto sea mas bajo (UMBRAL_BENEFICIO_CRYPTO_PCT, 0.3%).
            if accion == "MANTENER" and beneficio_pct >= MARGEN_MINIMO_VENTA_PCT:
                if macd_5min_bajista_cripto_2_velas(ticker):
                    accion, motivo = "VENTA_TOTAL", "2 velas de 5min bajistas seguidas"

            if accion == "MANTENER":
                log(f"VENTAS: {ticker} - {info_posicion} - beneficio neto {beneficio_pct:.2f}% "
                    f"(bruto {beneficio_pct_bruto:.2f}%) {motivo} -> se mantiene.")
                continue

            cantidad_a_vender = cantidad
            if accion == "VENTA_PARCIAL":
                parcial = round(cantidad * PORCENTAJE_SCALE_OUT, DECIMALES_FRACCION_CRIPTO)
                valor_parcial = parcial * precio_actual
                if parcial <= 0 or parcial >= cantidad or valor_parcial < VALOR_MINIMO_OPERACION_CRIPTO_USD:
                    # Cantidad/importe demasiado pequeños para dividir con
                    # sentido: se vende todo de una vez en su lugar.
                    accion, cantidad_a_vender = "VENTA_TOTAL", cantidad
                else:
                    cantidad_a_vender = parcial

            etiqueta_accion = "VENTA PARCIAL" if accion == "VENTA_PARCIAL" else "VENTA"
            precio_limite = calcular_precio_limite_venta(precio_actual)
            log(f"VENTAS: {ticker} - {info_posicion} - beneficio neto {beneficio_pct:.2f}% "
                f"(bruto {beneficio_pct_bruto:.2f}%), {motivo} -> {etiqueta_accion} de {cantidad_a_vender:g} "
                f"(orden limitada IOC).")
            cancelar_ordenes_abiertas(ticker)
            orden = LimitOrderRequest(symbol=ticker, qty=cantidad_a_vender, limit_price=precio_limite,
                                       side=OrderSide.SELL, time_in_force=TimeInForce.IOC)
            trade = _trading_client.submit_order(order_data=orden)
            estado = esperar_estado_final_orden(trade.id)
            log(f"VENTAS: {ticker} - orden limitada IOC a {precio_limite} USD, estado: {estado}")
            if estado == "filled":
                cantidad_real, precio_real = obtener_ejecucion_real(trade.id, cantidad_a_vender, precio_limite)
                # Beneficio NETO recalculado con el precio REAL de ejecucion,
                # no con precio_actual (el precio de referencia usado para
                # DECIDIR vender, que puede quedar desfasado -bug real de
                # produccion, sept. 2026: ver comentario equivalente en
                # revisar_ventas(), la version para acciones-).
                valor_venta_real = cantidad_real * precio_real
                comision_venta_real = estimar_comision_cripto_alpaca(valor_venta_real)
                comision_total_real = estimar_comision_cripto_alpaca(cantidad_real * coste_medio) + comision_venta_real
                beneficio_pct_bruto_real = (precio_real - coste_medio) / coste_medio * 100
                comision_total_pct_real = (comision_total_real / (cantidad_real * coste_medio) * 100
                                            ) if cantidad_real * coste_medio else 0.0
                beneficio_pct_real = beneficio_pct_bruto_real - comision_total_pct_real
                beneficio_usd_real = cantidad_real * (precio_real - coste_medio) - comision_total_real
                registrar_operacion_historial(ticker, "VENTA", cantidad_real, precio_real,
                                               coste_medio=coste_medio, beneficio_pct=beneficio_pct_real)
                notificar_telegram(formatear_notificacion_venta(
                    etiqueta_accion, ticker, cantidad_real, precio_real, beneficio_pct_real, beneficio_usd_real,
                    decimales_cantidad=6, unidad="unidades"))
                if accion == "VENTA_TOTAL":
                    registrar_venta_total(ticker, precio_real)
                elif accion == "VENTA_PARCIAL":
                    marcar_scale_out_realizado(ticker)
            else:
                cantidad_ahora = verificar_orden_no_confirmada(ticker, cantidad, f"VENTAS: {ticker}", trade.id)
                se_vendio = _registrar_venta_a_posteriori(
                    ticker, cantidad, cantidad_ahora, precio_actual, coste_medio, etiqueta_accion,
                    calcular_comision=lambda qty, precio: (estimar_comision_cripto_alpaca(qty * coste_medio)
                                                            + estimar_comision_cripto_alpaca(qty * precio)))
                if se_vendio and accion == "VENTA_PARCIAL":
                    marcar_scale_out_realizado(ticker)
        except Exception as e:
            log(f"VENTAS: {ticker} - ERROR inesperado al procesar la posicion cripto: {type(e).__name__}: {e}. Se omite.")


# --- Compras ---
def revisar_compras():
    if not es_horario_operativo():
        log("COMPRAS: fuera de horario operativo (4:00-20:00 ET), no se analiza nada este ciclo.")
        return

    if en_postmercado_us():
        log("COMPRAS: en postmercado (16:00-20:00 ET), no se analiza ningun valor en busca de "
            "señales de compra en este ciclo (solo se vende en este tramo).")
        return

    valor_total_cartera_usd = obtener_valor_total_cartera_usd()
    if valor_total_cartera_usd is None:
        log("COMPRAS: no se pudo obtener el valor total de la cartera, se omite este ciclo.")
        return
    limite_por_valor_usd = valor_total_cartera_usd * (LIMITE_EXPOSICION_PCT / 100)
    limite_alto_riesgo_usd = valor_total_cartera_usd * (LIMITE_EXPOSICION_ALTO_RIESGO_PCT / 100)
    limite_alto_riesgo_total_usd = valor_total_cartera_usd * (LIMITE_EXPOSICION_ALTO_RIESGO_TOTAL_PCT / 100)

    posiciones = obtener_posiciones()
    fuera_sesion = fuera_de_sesion_regular_us()
    # Exposicion conjunta de alto riesgo (TQQQ/SOXL/SMCI/toda la cripto,
    # ver ACTIVOS_ALTO_RIESGO): se calcula UNA vez al principio del ciclo,
    # igual que exposicion_cripto_actual_usd en revisar_compras_cripto(), y
    # se va incrementando segun se confirma cada compra de este grupo -
    # compartida con el ciclo de cripto, que hace lo mismo en el suyo-.
    exposicion_alto_riesgo_actual_usd = calcular_exposicion_alto_riesgo_usd(posiciones)

    # Tope de posiciones simultaneas y caja disponible (ver
    # MAX_POSICIONES_ABIERTAS): se calculan UNA vez al principio del ciclo y
    # se van reservando de forma optimista segun se decide cada compra, para
    # que varias señales dentro del MISMO ciclo no se salten el limite
    # entre ellas.
    posiciones_abiertas_tickers = {p.symbol for p in posiciones}
    efectivo_disponible_usd = obtener_efectivo_disponible_usd()
    if efectivo_disponible_usd is None:
        log("COMPRAS: no se pudo obtener el efectivo disponible; no se aplicara el limite de caja "
            "disponible este ciclo (el resto de limites de exposicion siguen activos).")

    log(f"\n########## COMPRAS ##########")
    log(f"COMPRAS: analizando {len(ACTIVOS)} valores en lote...")
    decisiones, precios = analizar_todos_los_activos(ACTIVOS)

    analizados = sum(1 for d in decisiones.values() if d != "SIN_DATOS")
    senales = 0
    errores = 0

    for ticker in ACTIVOS:
        decision = decisiones.get(ticker)
        if decision != "COMPRA":
            continue
        senales += 1

        try:
            precio_actual = precios.get(ticker)
            if precio_actual is None:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero no se pudo obtener precio, se omite.")
                continue

            puede_comprar, motivo_cooldown, bypass_cooldown = puede_comprar_tras_venta(ticker, precio_actual)
            if not puede_comprar:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero {motivo_cooldown}, se omite.")
                continue

            if en_ventana_sin_compra():
                pos_existente = next((p for p in posiciones if p.symbol == ticker), None)
                if pos_existente is None or precio_actual >= float(pos_existente.avg_entry_price):
                    log(f"COMPRAS: {ticker} - dentro de la ventana de no-compra (ultimos "
                        f"{MINUTOS_SIN_COMPRAR_ANTES_CIERRE} min antes del cierre) y no promedia "
                        f"a la baja, se omite.")
                    continue

            # Alto riesgo (nov. 2026, peticion del usuario -ver
            # ACTIVOS_ALTO_RIESGO-): limite POR POSICION mas estricto
            # (2% en vez del 15% general).
            es_alto_riesgo = ticker in ACTIVOS_ALTO_RIESGO
            limite_posicion_usd = limite_alto_riesgo_usd if es_alto_riesgo else limite_por_valor_usd
            valor_posicion_actual = obtener_valor_posicion_actual_usd(posiciones, ticker)
            margen_disponible = limite_posicion_usd - valor_posicion_actual
            if margen_disponible <= 0:
                etiqueta_limite = f"{LIMITE_EXPOSICION_ALTO_RIESGO_PCT}% de alto riesgo" if es_alto_riesgo \
                    else f"{LIMITE_EXPOSICION_PCT}%"
                log(f"COMPRAS: {ticker} - senal de COMPRA pero ya tiene {valor_posicion_actual:.2f} USD "
                    f"({etiqueta_limite} del limite = {limite_posicion_usd:.2f} USD alcanzado) -> se omite.")
                continue

            importe_a_usar = min(IMPORTE_EUROS * TIPO_CAMBIO_EUR_USD, margen_disponible)

            if importe_a_usar < VALOR_MINIMO_OPERACION_FRACCIONARIA_USD:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero el margen disponible "
                    f"({importe_a_usar:.2f} USD) no llega al minimo de "
                    f"{VALOR_MINIMO_OPERACION_FRACCIONARIA_USD:.2f} USD por operacion, se omite.")
                continue

            if es_alto_riesgo and exposicion_alto_riesgo_actual_usd + importe_a_usar > limite_alto_riesgo_total_usd:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero comprar {importe_a_usar:.2f} USD mas "
                    f"superaria el limite conjunto de alto riesgo ({LIMITE_EXPOSICION_ALTO_RIESGO_TOTAL_PCT}% "
                    f"de la cartera = {limite_alto_riesgo_total_usd:.2f} USD; ya invertido en alto riesgo: "
                    f"{exposicion_alto_riesgo_actual_usd:.2f} USD), se omite.")
                continue

            # Tope de posiciones simultaneas: solo se aplica a valores NUEVOS
            # (si ya se tiene el ticker, esto es promediar/añadir, no abrir
            # una posicion mas) - ver MAX_POSICIONES_ABIERTAS.
            if valor_posicion_actual <= 0 and ticker not in posiciones_abiertas_tickers \
                    and len(posiciones_abiertas_tickers) >= MAX_POSICIONES_ABIERTAS:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero ya hay {len(posiciones_abiertas_tickers)} "
                    f"posiciones abiertas (limite MAX_POSICIONES_ABIERTAS={MAX_POSICIONES_ABIERTAS}) y "
                    f"este seria un valor nuevo, se omite.")
                continue

            if efectivo_disponible_usd is not None and importe_a_usar > efectivo_disponible_usd:
                margen_minimo_usd = MARGEN_EFECTIVO_MINIMO_USD
                importe_ajustado = efectivo_disponible_usd - margen_minimo_usd
                if importe_ajustado < VALOR_MINIMO_OPERACION_FRACCIONARIA_USD:
                    log(f"COMPRAS: {ticker} - senal de COMPRA pero el efectivo disponible "
                        f"({efectivo_disponible_usd:.2f} USD) menos el margen de seguridad "
                        f"({margen_minimo_usd:.2f} USD) no llega al minimo de "
                        f"{VALOR_MINIMO_OPERACION_FRACCIONARIA_USD:.2f} USD por operacion, se omite.")
                    continue
                log(f"COMPRAS: {ticker} - importe estandar ({importe_a_usar:.2f} USD) reducido a "
                    f"{importe_ajustado:.2f} USD para no dejar la cuenta por debajo de "
                    f"{margen_minimo_usd:.2f} USD (efectivo disponible: {efectivo_disponible_usd:.2f} USD).")
                importe_a_usar = importe_ajustado

            # Reserva optimista: se descuenta/anota AQUI, no tras confirmar la
            # orden, para que la SIGUIENTE señal de este mismo ciclo ya vea
            # el hueco/caja reducidos.
            posiciones_abiertas_tickers.add(ticker)
            if efectivo_disponible_usd is not None:
                efectivo_disponible_usd -= importe_a_usar
            if es_alto_riesgo:
                exposicion_alto_riesgo_actual_usd += importe_a_usar

            cantidad_estimada = round(importe_a_usar / precio_actual, DECIMALES_FRACCION)

            if fuera_sesion:
                # Fuera de sesion regular Alpaca exige orden LIMITADA (no
                # admite ordenes a mercado), pero desde marzo 2024 SI admite
                # `qty` fraccionario en ordenes limitadas con
                # extended_hours=True, igual que en sesion regular.
                log(f"COMPRAS: {ticker} - senal de COMPRA, comprando ~{cantidad_estimada:g} acciones "
                    f"(importe {importe_a_usar:.2f} USD) a ~{precio_actual} USD (posicion actual: "
                    f"{valor_posicion_actual:.2f} USD, limite: {limite_por_valor_usd:.2f} USD). "
                    f"[pre/postmercado: orden limitada al precio exacto]")
                orden = LimitOrderRequest(symbol=ticker, qty=cantidad_estimada, limit_price=precio_actual,
                                           side=OrderSide.BUY, time_in_force=TimeInForce.DAY,
                                           extended_hours=True)
            elif bypass_cooldown:
                # BUG REAL DE PRODUCCION (oct. 2026): esta compra solo se
                # autoriza porque el precio ya supera el umbral de
                # recompra tras una venta reciente (ver puede_comprar_
                # tras_venta()) - una orden A MERCADO sin limite podia
                # acabar ejecutandose por debajo del precio de venta
                # original pese a esa comprobacion, por slippage entre la
                # decision y la ejecucion. Se usa LIMITADA al precio de la
                # decision, igual que fuera de sesion, para acotar el
                # peor caso.
                log(f"COMPRAS: {ticker} - senal de COMPRA, comprando ~{cantidad_estimada:g} acciones "
                    f"(importe {importe_a_usar:.2f} USD) a ~{precio_actual} USD (posicion actual: "
                    f"{valor_posicion_actual:.2f} USD, limite: {limite_por_valor_usd:.2f} USD). "
                    f"[recompra tras cooldown: orden limitada al precio de la decision]")
                orden = LimitOrderRequest(symbol=ticker, qty=cantidad_estimada, limit_price=precio_actual,
                                           side=OrderSide.BUY, time_in_force=TimeInForce.DAY)
            else:
                log(f"COMPRAS: {ticker} - senal de COMPRA, comprando ~{cantidad_estimada:g} acciones "
                    f"(importe {importe_a_usar:.2f} USD) a ~{precio_actual} USD (posicion actual: "
                    f"{valor_posicion_actual:.2f} USD, limite: {limite_por_valor_usd:.2f} USD).")
                orden = MarketOrderRequest(symbol=ticker, notional=round(importe_a_usar, 2),
                                            side=OrderSide.BUY, time_in_force=TimeInForce.DAY)

            cancelar_ordenes_abiertas(ticker)
            cantidad_antes_compra = next((float(p.qty) for p in posiciones if p.symbol == ticker), 0.0)
            trade = _trading_client.submit_order(order_data=orden)
            estado = esperar_estado_final_orden(trade.id)
            log(f"COMPRAS: {ticker} - estado de la orden: {estado}")
            if estado == "filled":
                cantidad_real, precio_real = obtener_ejecucion_real(trade.id, cantidad_estimada, precio_actual)
                registrar_operacion_historial(ticker, "COMPRA", cantidad_real, precio_real)
                notificar_telegram(formatear_notificacion_compra(ticker, cantidad_real, precio_real))
            else:
                # BUG REAL DE PRODUCCION (oct. 2026, caso real: NVDA): si el
                # estado de la orden no confirma 'filled' pero la posicion SI
                # aumento de verdad, antes se llamaba a obtener_ejecucion_real()
                # con trade.id - el MISMO id cuyo estado ya sabemos que no es
                # fiable aqui, asi que su lookup (filled_qty/filled_avg_price)
                # caia en el mismo problema y devolvia cantidad_estimada en vez
                # de lo realmente comprado. Resultado real: se registro una
                # COMPRA de 0,1628 acciones mientras Alpaca habia comprado
                # 0,3851 de verdad, un hueco de 0,2223 que solo se descubrio
                # (y corrigio con un precio aproximado, el de mercado en ese
                # momento) horas despues via verificar_historial_completo().
                # Igual que en _registrar_venta_a_posteriori(), la cantidad
                # fiable aqui es la DIFERENCIA REAL de posicion, no el id de
                # una orden cuyo propio estado ya hemos descartado.
                cantidad_tras_compra = verificar_orden_no_confirmada(ticker, cantidad_antes_compra, f"COMPRAS: {ticker}", trade.id)
                cantidad_real = cantidad_tras_compra - cantidad_antes_compra
                if cantidad_real > 1e-6:
                    registrar_operacion_historial(ticker, "COMPRA", cantidad_real, precio_actual)
                    notificar_telegram(formatear_notificacion_compra(
                        ticker, cantidad_real, precio_actual,
                        sufijo="[confirmado a posteriori: el estado de la orden no fue fiable]"))
        except Exception as e:
            log(f"COMPRAS: {ticker} - ERROR inesperado al procesar la señal de compra: {type(e).__name__}: {e}. Se omite.")
            errores += 1

    log(f"COMPRAS: {analizados} analizados, {senales} señales de compra, {errores} errores.")


def revisar_compras_cripto():
    """Version de revisar_compras() para cripto: SIN el chequeo de
    es_horario_operativo() (24/7), SIN distincion pre/postmercado, y con un
    limite ADICIONAL propio -LIMITE_EXPOSICION_CRYPTO_TOTAL_PCT- sobre el
    CONJUNTO de toda la cripto (no solo por moneda individual, que sigue
    usando el mismo LIMITE_EXPOSICION_PCT que las acciones), peticion
    explicita del usuario (sept. 2026)."""
    valor_total_cartera_usd = obtener_valor_total_cartera_usd()
    if valor_total_cartera_usd is None:
        log("COMPRAS: no se pudo obtener el valor total de la cartera, se omite este ciclo de cripto.")
        return

    limite_por_valor_usd = valor_total_cartera_usd * (LIMITE_EXPOSICION_PCT / 100)
    limite_cripto_total_usd = valor_total_cartera_usd * (LIMITE_EXPOSICION_CRYPTO_TOTAL_PCT / 100)
    # Toda la cripto esta en ACTIVOS_ALTO_RIESGO (nov. 2026, peticion del
    # usuario -ver la constante-), asi que aqui se aplica SIEMPRE el limite
    # POR POSICION mas estricto (2% en vez del 15% general) y el limite
    # CONJUNTO de alto riesgo (6%, compartido con TQQQ/SOXL/SMCI del ciclo
    # de acciones) -mas estricto que el 15% exclusivo de cripto de arriba,
    # que sigue existiendo pero en la practica el de alto riesgo manda
    # primero-.
    limite_alto_riesgo_usd = valor_total_cartera_usd * (LIMITE_EXPOSICION_ALTO_RIESGO_PCT / 100)
    limite_alto_riesgo_total_usd = valor_total_cartera_usd * (LIMITE_EXPOSICION_ALTO_RIESGO_TOTAL_PCT / 100)

    posiciones = obtener_posiciones()
    exposicion_cripto_actual_usd = calcular_exposicion_total_cripto_usd(posiciones)
    exposicion_alto_riesgo_actual_usd = calcular_exposicion_alto_riesgo_usd(posiciones)

    # Caja disponible (ver MAX_POSICIONES_ABIERTAS/obtener_efectivo_disponible_usd
    # en revisar_compras()): no hace falta un tope de NUMERO de posiciones
    # aparte para cripto (el universo son solo 6 monedas como mucho, y el
    # limite de exposicion TOTAL de arriba ya acota el riesgo agregado), pero
    # SI se comprueba que haya efectivo real antes de comprar.
    efectivo_disponible_usd = obtener_efectivo_disponible_usd()
    if efectivo_disponible_usd is None:
        log("COMPRAS: no se pudo obtener el efectivo disponible; no se aplicara el limite de caja "
            "disponible este ciclo de cripto (el resto de limites de exposicion siguen activos).")

    log(f"\n########## COMPRAS - CRIPTO ##########")
    log(f"COMPRAS: analizando {len(ACTIVOS_CRYPTO)} criptomonedas en lote...")
    decisiones, precios = analizar_todos_los_activos_cripto(ACTIVOS_CRYPTO)

    analizados = sum(1 for d in decisiones.values() if d != "SIN_DATOS")
    senales = 0
    errores = 0

    for ticker in ACTIVOS_CRYPTO:
        decision = decisiones.get(ticker)
        if decision != "COMPRA":
            continue
        senales += 1

        try:
            precio_actual = precios.get(ticker)
            if precio_actual is None:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero no se pudo obtener precio, se omite.")
                continue

            puede_comprar, motivo_cooldown, bypass_cooldown = puede_comprar_tras_venta(ticker, precio_actual)
            if not puede_comprar:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero {motivo_cooldown}, se omite.")
                continue

            valor_posicion_actual = obtener_valor_posicion_actual_usd(posiciones, ticker)
            margen_disponible = limite_alto_riesgo_usd - valor_posicion_actual
            if margen_disponible <= 0:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero ya tiene {valor_posicion_actual:.2f} USD "
                    f"({LIMITE_EXPOSICION_ALTO_RIESGO_PCT}% de alto riesgo del limite = "
                    f"{limite_alto_riesgo_usd:.2f} USD alcanzado) -> se omite.")
                continue

            importe_a_usar = min(IMPORTE_EUROS * TIPO_CAMBIO_EUR_USD, margen_disponible)

            if exposicion_cripto_actual_usd + importe_a_usar > limite_cripto_total_usd:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero comprar {importe_a_usar:.2f} USD mas "
                    f"superaria el limite de exposicion TOTAL en cripto ({LIMITE_EXPOSICION_CRYPTO_TOTAL_PCT}% "
                    f"de la cartera = {limite_cripto_total_usd:.2f} USD; ya invertido en cripto: "
                    f"{exposicion_cripto_actual_usd:.2f} USD), se omite.")
                continue

            if exposicion_alto_riesgo_actual_usd + importe_a_usar > limite_alto_riesgo_total_usd:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero comprar {importe_a_usar:.2f} USD mas "
                    f"superaria el limite conjunto de alto riesgo ({LIMITE_EXPOSICION_ALTO_RIESGO_TOTAL_PCT}% "
                    f"de la cartera = {limite_alto_riesgo_total_usd:.2f} USD; ya invertido en alto riesgo: "
                    f"{exposicion_alto_riesgo_actual_usd:.2f} USD), se omite.")
                continue

            if importe_a_usar < VALOR_MINIMO_OPERACION_CRIPTO_USD:
                log(f"COMPRAS: {ticker} - senal de COMPRA pero el margen disponible "
                    f"({importe_a_usar:.2f} USD) no llega al minimo de "
                    f"{VALOR_MINIMO_OPERACION_CRIPTO_USD:.2f} USD por operacion, se omite.")
                continue

            if efectivo_disponible_usd is not None and importe_a_usar > efectivo_disponible_usd:
                margen_minimo_usd = MARGEN_EFECTIVO_MINIMO_USD
                importe_ajustado = efectivo_disponible_usd - margen_minimo_usd
                if importe_ajustado < VALOR_MINIMO_OPERACION_CRIPTO_USD:
                    log(f"COMPRAS: {ticker} - senal de COMPRA pero el efectivo disponible "
                        f"({efectivo_disponible_usd:.2f} USD) menos el margen de seguridad "
                        f"({margen_minimo_usd:.2f} USD) no llega al minimo de "
                        f"{VALOR_MINIMO_OPERACION_CRIPTO_USD:.2f} USD por operacion, se omite.")
                    continue
                log(f"COMPRAS: {ticker} - importe estandar ({importe_a_usar:.2f} USD) reducido a "
                    f"{importe_ajustado:.2f} USD para no dejar la cuenta por debajo de "
                    f"{margen_minimo_usd:.2f} USD (efectivo disponible: {efectivo_disponible_usd:.2f} USD).")
                importe_a_usar = importe_ajustado
            if efectivo_disponible_usd is not None:
                efectivo_disponible_usd -= importe_a_usar

            cantidad_estimada = round(importe_a_usar / precio_actual, DECIMALES_FRACCION_CRIPTO)

            if bypass_cooldown:
                # Mismo fix que en revisar_compras() (acciones, bug real
                # oct. 2026): esta compra solo se autoriza por el bypass
                # del cooldown de recompra, asi que se acota a una orden
                # LIMITADA al precio de la decision en vez de a mercado.
                log(f"COMPRAS: {ticker} (cripto) - senal de COMPRA, comprando ~{cantidad_estimada:g} unidades "
                    f"(importe {importe_a_usar:.2f} USD) a ~{precio_actual} USD (posicion actual: "
                    f"{valor_posicion_actual:.2f} USD, limite: {limite_por_valor_usd:.2f} USD). "
                    f"[recompra tras cooldown: orden limitada al precio de la decision]")
                orden = LimitOrderRequest(symbol=ticker, qty=cantidad_estimada, limit_price=precio_actual,
                                           side=OrderSide.BUY, time_in_force=TimeInForce.IOC)
            else:
                log(f"COMPRAS: {ticker} (cripto) - senal de COMPRA, comprando ~{cantidad_estimada:g} unidades "
                    f"(importe {importe_a_usar:.2f} USD) a ~{precio_actual} USD (posicion actual: "
                    f"{valor_posicion_actual:.2f} USD, limite: {limite_por_valor_usd:.2f} USD).")
                orden = MarketOrderRequest(symbol=ticker, notional=round(importe_a_usar, 2),
                                            side=OrderSide.BUY, time_in_force=TimeInForce.IOC)

            cancelar_ordenes_abiertas(ticker)
            cantidad_antes_compra_cripto = next((float(p.qty) for p in posiciones if p.symbol == ticker), 0.0)
            trade = _trading_client.submit_order(order_data=orden)
            estado = esperar_estado_final_orden(trade.id)
            log(f"COMPRAS: {ticker} - estado de la orden: {estado}")
            # BUG REAL DE PRODUCCION (oct. 2026): el incremento de
            # exposicion_cripto_actual_usd (para que la SIGUIENTE cripto de
            # este mismo ciclo vea el limite total ya actualizado, y asi 2+
            # señales del mismo ciclo no se salten el limite entre ellas)
            # solo pasaba en la rama "orden no confirmada" de aqui abajo, y
            # encima fuera del "if cantidad_real > 1e-9" -asi que NUNCA se
            # actualizaba tras una compra normal (estado == "filled", el
            # caso habitual), y SI se actualizaba aunque la orden no
            # comprara nada de verdad. Ahora se actualiza con la cantidad
            # REALMENTE comprada, en las dos ramas, solo si de verdad hubo
            # compra.
            if estado == "filled":
                cantidad_real, precio_real = obtener_ejecucion_real(trade.id, cantidad_estimada, precio_actual)
                registrar_operacion_historial(ticker, "COMPRA", cantidad_real, precio_real)
                notificar_telegram(formatear_notificacion_compra(ticker, cantidad_real, precio_real,
                                                                   decimales_cantidad=6, unidad="unidades"))
                exposicion_cripto_actual_usd += cantidad_real * precio_real
                exposicion_alto_riesgo_actual_usd += cantidad_real * precio_real
            else:
                # Mismo fallo que en la compra de acciones (ver comentario
                # equivalente mas arriba, caso real NVDA, oct. 2026): la
                # cantidad fiable es la diferencia REAL de posicion, no
                # obtener_ejecucion_real(trade.id, ...) con un id cuyo estado
                # ya sabemos que no es fiable aqui.
                cantidad_tras_compra = verificar_orden_no_confirmada(ticker, cantidad_antes_compra_cripto,
                                                                      f"COMPRAS: {ticker}", trade.id)
                cantidad_real = cantidad_tras_compra - cantidad_antes_compra_cripto
                if cantidad_real > 1e-9:
                    registrar_operacion_historial(ticker, "COMPRA", cantidad_real, precio_actual)
                    notificar_telegram(formatear_notificacion_compra(
                        ticker, cantidad_real, precio_actual, decimales_cantidad=6, unidad="unidades",
                        sufijo="[confirmado a posteriori: el estado de la orden no fue fiable]"))
                    exposicion_cripto_actual_usd += cantidad_real * precio_actual
                    exposicion_alto_riesgo_actual_usd += cantidad_real * precio_actual
        except Exception as e:
            log(f"COMPRAS: {ticker} - ERROR inesperado al procesar la señal de compra cripto: {type(e).__name__}: {e}. Se omite.")
            errores += 1

    log(f"COMPRAS CRIPTO: {analizados} analizados, {senales} señales de compra, {errores} errores.")


def _emoji_pl(valor):
    return "🟢" if valor >= 0 else "🔴"


def generar_resumen():
    """Resumen de cierre: posiciones abiertas (P/L no realizado) + operaciones
    cerradas HOY (P/L realizado, leido del historial persistente -ver
    registrar_operacion_historial()-). Se registra en el log en texto plano
    y, si esta configurado, tambien se manda como mensaje de Telegram en
    formato tabla (ver notificar_telegram() / ALPACA_NOTES.md)."""
    posiciones = obtener_posiciones()
    lineas_log = ["📊 RESUMEN DE CIERRE (Alpaca)", "", "Posiciones abiertas:"]
    filas_abiertas = []

    if not posiciones:
        lineas_log.append("(ninguna)")
    else:
        total_valor = 0.0
        total_pl = 0.0
        for p in sorted(posiciones, key=lambda p: p.symbol):
            valor = float(p.market_value)
            pl = float(p.unrealized_pl)
            pl_pct = float(p.unrealized_plpc) * 100
            total_valor += valor
            total_pl += pl
            filas_abiertas.append((p.symbol, float(p.qty), valor, pl, pl_pct))
            lineas_log.append(f"{p.symbol}: {float(p.qty):g} acciones, valor {valor:.2f} USD, "
                              f"P/L {pl:+.2f} USD ({pl_pct:+.2f}%)")
        lineas_log.append(f"TOTAL invertido: {total_valor:.2f} USD, P/L no realizado {total_pl:+.2f} USD")

    hoy = datetime.now().date()
    ventas_hoy = [o for o in cargar_historial_operaciones()
                  if o.get("lado") == "VENTA" and datetime.fromisoformat(o["fecha_hora"]).date() == hoy]
    lineas_log.append("")
    lineas_log.append("Operaciones cerradas hoy:")
    filas_cerradas = []
    ganancia_total = 0.0
    if not ventas_hoy:
        lineas_log.append("(ninguna)")
    else:
        for o in sorted(ventas_hoy, key=lambda o: o["fecha_hora"]):
            coste_medio = o.get("coste_medio")
            ganancia = (o["precio"] - coste_medio) * o["cantidad"] if coste_medio is not None else None
            if ganancia is not None:
                ganancia_total += ganancia
            beneficio_pct = o.get("beneficio_pct")
            filas_cerradas.append((o["ticker"], o["cantidad"], o["precio"], ganancia, beneficio_pct))
            lineas_log.append(f"{o['ticker']}: {o['cantidad']:g} acciones a {o['precio']:.2f} USD"
                              + (f", ganancia {ganancia:+.2f} USD" if ganancia is not None else "")
                              + (f" ({beneficio_pct:+.2f}%)" if beneficio_pct is not None else ""))
        lineas_log.append(f"TOTAL ganancia/perdida realizada hoy: {ganancia_total:+.2f} USD")

    log("\n" + "=" * 60 + "\n" + "\n".join(lineas_log) + "\n" + "=" * 60)

    # Version HTML compacta (tabla monoespaciada) para Telegram.
    bloques_html = ["📊 <b>RESUMEN DE CIERRE</b>", "", "<b>Posiciones abiertas:</b>"]
    if not filas_abiertas:
        bloques_html.append("(ninguna)")
    else:
        tabla = [f"  {'Ticker':<7}{'P/L %':>10}{'P/L USD':>12}"]
        for symbol, cantidad, valor, pl, pl_pct in filas_abiertas:
            tabla.append(f"{_emoji_pl(pl)} {symbol:<6}{formato_es(pl_pct, signo=True):>9}%{formato_es(pl, signo=True):>12}")
        bloques_html.append("<pre>" + "\n".join(tabla) + "</pre>")
    bloques_html.append("<b>Operaciones cerradas hoy:</b>")
    if not filas_cerradas:
        bloques_html.append("(ninguna)")
    else:
        tabla = [f"  {'Ticker':<7}{'Cant.':>8}{'Gan. USD':>12}"]
        for ticker, cantidad, precio, ganancia, beneficio_pct in filas_cerradas:
            emoji = _emoji_pl(ganancia) if ganancia is not None else "⚪"
            ganancia_str = f"{formato_es(ganancia, signo=True):>12}" if ganancia is not None else f"{'N/D':>12}"
            tabla.append(f"{emoji} {ticker:<6}{formato_es(cantidad, 2):>8}{ganancia_str}")
        bloques_html.append("<pre>" + "\n".join(tabla) + "</pre>")
        bloques_html.append(f"<b>TOTAL</b> ganancia/perdida realizada hoy: {formato_es(ganancia_total, signo=True)} USD")

    # Efectivo disponible para nuevas compras (peticion del usuario, sept.
    # 2026: "quiero que el bot me avise tambien del cash que hay disponible
    # para invertir").
    efectivo_disponible = obtener_efectivo_disponible_usd()
    if efectivo_disponible is not None:
        bloques_html.append(f"Efectivo disponible: {formato_es(efectivo_disponible)} USD")

    notificar_telegram("\n".join(bloques_html))




def evitar_suspension_windows():
    """Evita que Windows suspenda/hiberne el SISTEMA mientras el bot esta
    activo. NO fuerza la pantalla a quedarse encendida (sin
    ES_DISPLAY_REQUIRED, peticion del usuario sept. 2026: el bot no debe
    apagar la pantalla, esa decision es solo de la configuracion de
    energia de Windows -en la practica no aplica en el servidor AWS/Linux
    donde corre el bot ahora, pero se mantiene igual que bot_completo.py
    por si se ejecuta en Windows-)."""
    try:
        import ctypes
        ES_CONTINUOUS = 0x80000000
        ES_SYSTEM_REQUIRED = 0x00000001
        ES_AWAYMODE_REQUIRED = 0x00000040
        ctypes.windll.kernel32.SetThreadExecutionState(
            ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_AWAYMODE_REQUIRED
        )
        log("Suspension/hibernacion automatica de Windows desactivada mientras el bot este en "
            "marcha (la pantalla sigue su configuracion normal de energia, sin forzarla).")
    except Exception:
        pass  # no es Windows, o no se pudo aplicar; no es critico (p.ej. en un servidor Linux)


def main():
    evitar_suspension_windows()
    signal.signal(signal.SIGTERM, _manejar_sigterm)
    escribir_pid()
    actualizar_latido()
    cargar_estado_venta()
    threading.Thread(target=vigilante_congelacion, daemon=True).start()

    # Si queda un archivo de parada de una sesion anterior, se ignora al
    # arrancar: un arranque nuevo nunca debe autopararse de inmediato (mismo
    # mecanismo que bot_completo.py).
    if peticion_de_parada_pendiente():
        log(f"Aviso: existia una peticion de parada pendiente ({ARCHIVO_DETENER}) de una sesion "
            f"anterior, se ignora al arrancar de nuevo.")
        try:
            os.remove(ARCHIVO_DETENER)
        except OSError:
            pass

    modo_texto = "PAPER (simulado)" if ALPACA_PAPER else "REAL - DINERO REAL"
    log("#" * 60)
    log(f"BOT ALPACA - MODO DE CUENTA: {modo_texto}")
    if not ALPACA_PAPER:
        log("ATENCION: esta es una cuenta REAL. Las ordenes de este bot son DINERO REAL, no una simulacion.")
    log("#" * 60)

    resumenes_enviados_hoy = set()
    proxima_revision_cripto = 0.0
    proxima_revision_acciones = 0.0
    proxima_revision_historial = 0.0

    while True:
        try:
            if peticion_de_parada_pendiente():
                log(f"Parada solicitada (archivo {ARCHIVO_DETENER} detectado): cerrando limpiamente "
                    f"(nunca a mitad de una orden, solo entre ciclos).")
                try:
                    os.remove(ARCHIVO_DETENER)
                except OSError:
                    pass
                break

            # Cripto opera 24/7 (añadido sept. 2026): a diferencia de antes,
            # cuando el mercado de US estaba cerrado el bot dormia horas de
            # un tiron (segundos_hasta_apertura()). Ahora ya no tiene
            # sentido dormir asi -siempre hay algo que revisar en cripto-,
            # asi que el bucle nunca duerme del todo.
            #
            # Cripto (CRYPTO_INTERVALO_SEGUNDOS = 1 min) y acciones
            # (INTERVALO_SEGUNDOS = 2 min 10s) corren en su propia cadencia,
            # cada una independiente de la otra (peticion del usuario, sept.
            # 2026: cripto cada minuto), igual que en bot_completo.py/IBKR.
            # revisar_ventas()/revisar_compras() (acciones) se siguen auto-
            # limitando con su propio chequeo de es_horario_operativo().
            hoy = datetime.now(ZONA_NY).date()
            ahora_ny = datetime.now(ZONA_NY).time()
            if es_horario_operativo() and ahora_ny >= HORA_CIERRE_EXTENDIDO_US and hoy not in resumenes_enviados_hoy:
                try:
                    generar_resumen()
                except Exception as e:
                    log(f"RESUMEN: error al generar el resumen: {type(e).__name__}: {e}")
                resumenes_enviados_hoy.add(hoy)

            ahora_mono = time.monotonic()

            if ahora_mono >= proxima_revision_cripto:
                inicio_cripto = time.monotonic()
                log("=" * 60)
                log("Iniciando nuevo ciclo de revision CRIPTO.")
                try:
                    revisar_ventas_cripto()
                except Exception as e:
                    log(f"ERROR inesperado en revisar_ventas_cripto: {type(e).__name__}: {e}")
                try:
                    revisar_compras_cripto()
                except Exception as e:
                    log(f"ERROR inesperado en revisar_compras_cripto: {type(e).__name__}: {e}")
                duracion_cripto = time.monotonic() - inicio_cripto
                if duracion_cripto > CRYPTO_INTERVALO_SEGUNDOS:
                    log(f"AVISO: el ciclo CRIPTO ha tardado {duracion_cripto:.0f}s, mas que su "
                        f"intervalo configurado ({CRYPTO_INTERVALO_SEGUNDOS}s).")
                proxima_revision_cripto = inicio_cripto + CRYPTO_INTERVALO_SEGUNDOS
                actualizar_latido()

            if ahora_mono >= proxima_revision_acciones:
                inicio_acciones = time.monotonic()
                log("=" * 60)
                log("Iniciando nuevo ciclo de revision ACCIONES.")
                try:
                    revisar_ventas()
                except Exception as e:
                    log(f"ERROR inesperado en revisar_ventas: {type(e).__name__}: {e}")
                try:
                    revisar_compras()
                except Exception as e:
                    log(f"ERROR inesperado en revisar_compras: {type(e).__name__}: {e}")
                duracion_acciones = time.monotonic() - inicio_acciones
                if duracion_acciones > INTERVALO_SEGUNDOS:
                    log(f"AVISO: el ciclo ACCIONES ha tardado {duracion_acciones:.0f}s, mas que el "
                        f"intervalo configurado ({INTERVALO_SEGUNDOS}s).")
                proxima_revision_acciones = inicio_acciones + INTERVALO_SEGUNDOS
                actualizar_latido()

            if ahora_mono >= proxima_revision_historial:
                try:
                    verificar_historial_completo()
                except Exception as e:
                    log(f"ERROR inesperado en verificar_historial_completo: {type(e).__name__}: {e}")
                proxima_revision_historial = ahora_mono + INTERVALO_REVISION_HISTORIAL_SEGUNDOS

            proxima_revision = min(proxima_revision_cripto, proxima_revision_acciones)
            segundos_espera = max(proxima_revision - time.monotonic(), 1)
            log(f"Esperando {segundos_espera:.0f}s hasta la siguiente revision "
                f"(cripto cada {CRYPTO_INTERVALO_SEGUNDOS}s, acciones cada {INTERVALO_SEGUNDOS}s)...")
            time.sleep(segundos_espera)
            actualizar_latido()
        except KeyboardInterrupt:
            log("Detenido por el usuario (Ctrl+C).")
            break
        except Exception as e:
            log(f"ERROR FATAL fuera del ciclo principal: {type(e).__name__}: {e}. "
                f"Reiniciando el ciclo en 15 segundos...")
            notificar_telegram(f"⚠️ <b>ERROR FATAL</b> en el bot de Alpaca: {type(e).__name__}: {e}. "
                               f"Reiniciando el ciclo en 15s.")
            time.sleep(15)


if __name__ == "__main__":
    main()

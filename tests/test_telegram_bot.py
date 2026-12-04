"""
Tests manuales (sin pytest) para telegram_bot.py: solo la logica pura de
procesar_comando() y los helpers de systemctl/journalctl, con subprocess y
cartera_alpaca sustituidos por dobles de prueba. No hace ninguna llamada de
red real a Telegram ni al sistema.
"""
import os
import sys
import tempfile
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

os.environ.setdefault("ALPACA_API_KEY", "test-key")
os.environ.setdefault("ALPACA_SECRET_KEY", "test-secret")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_CHAT_ID", "999")

import telegram_bot as tb

tb.bot.ARCHIVO_TIPO_CAMBIO_EUR_USD = os.path.join(tempfile.mkdtemp(), "tipo_cambio_eur_usd_test.json")

fallos = []


def check(nombre, condicion, detalle=""):
    estado = "OK  " if condicion else "FAIL"
    print(f"[{estado}] {nombre}" + (f" -- {detalle}" if detalle and not condicion else ""))
    if not condicion:
        fallos.append(nombre)


# --- Dobles de prueba ---
tb.cartera.formatear_posiciones_abiertas = lambda html=False, client=None, modo_etiqueta=None: (
    f"POSICIONES_FALSAS[{modo_etiqueta}]" if modo_etiqueta else "POSICIONES_FALSAS")
tb.cartera.formatear_operaciones_cerradas = lambda d, h, html=False: f"CERRADAS de {d} a {h}"
tb.cartera.formatear_actividad = lambda d, h, html=False: f"ACTIVIDAD de {d} a {h}"

llamadas_subprocess = []


def _run_falso_ok(cmd, **kwargs):
    llamadas_subprocess.append(cmd)
    if cmd[:2] == ["systemctl", "is-active"]:
        return types.SimpleNamespace(stdout="active\n", returncode=0)
    if cmd[:2] == ["sudo", "systemctl"]:
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    if cmd[0] == "journalctl":
        return types.SimpleNamespace(stdout="linea 1\nlinea 2", returncode=0)
    return types.SimpleNamespace(returncode=1, stdout="", stderr="comando no reconocido")


tb.subprocess.run = _run_falso_ok

# --- 1. Consultas de solo lectura ---
check("/estado -> activo", tb.procesar_comando("/estado") == "🟢 Estado del bot: active")
check("/cartera -> reutiliza cartera_alpaca.formatear_posiciones_abiertas",
      tb.procesar_comando("/cartera") == "POSICIONES_FALSAS")

# --- /carterapaper (peticion del usuario, sept. 2026): consulta la cuenta
#     PAPER aparte, incluso con el bot operando en REAL ---
check("/carterapaper sin ALPACA_PAPER_API_KEY/SECRET_KEY -> aviso claro, no revienta",
      "ALPACA_PAPER_API_KEY" in tb.procesar_comando("/carterapaper"))

tb.ALPACA_PAPER_API_KEY = "paper-key-test"
tb.ALPACA_PAPER_SECRET_KEY = "paper-secret-test"
tb.bot.TradingClient = lambda *a, **k: types.SimpleNamespace(_falso_cliente_paper=True)
tb.bot._forzar_timeout_por_defecto = lambda cliente: None
try:
    check("/carterapaper con claves puestas -> reutiliza formatear_posiciones_abiertas con modo_etiqueta=PAPER",
          tb.procesar_comando("/carterapaper") == "POSICIONES_FALSAS[PAPER]",
          f"resultado={tb.procesar_comando('/carterapaper')!r}")
finally:
    tb.ALPACA_PAPER_API_KEY = ""
    tb.ALPACA_PAPER_SECRET_KEY = ""
    tb._cliente_paper = None
check("/log -> reutiliza journalctl, en forma de lista con viñetas",
      "linea 1\nlinea 2".replace("\n", "") not in tb.procesar_comando("/log").replace("\n", "")
      and "• linea 1" in tb.procesar_comando("/log") and "• linea 2" in tb.procesar_comando("/log"))
check("/log -> usa 'journalctl -o cat' (sin prefijo de fecha/host/PID duplicado)",
      any(cmd == ["journalctl", "-u", "bot-alpaca", "-n", "150", "--no-pager", "-o", "cat"]
          for cmd in llamadas_subprocess if cmd and cmd[0] == "journalctl"),
      f"llamadas={[c for c in llamadas_subprocess if c and c[0] == 'journalctl']}")

# --- 1b. /log quita separadores y ruido rutinario, y convierte numeros a formato español ---


def _run_falso_log_con_ruido(cmd, **kwargs):
    if cmd[0] == "journalctl":
        return types.SimpleNamespace(
            # El separador y las lineas rutinarias de cripto llevan el
            # prefijo "[fecha hora] " de verdad (log() lo antepone SIEMPRE,
            # a toda linea sin excepcion) -bug real, sept. 2026: una version
            # anterior de este fixture no llevaba ese prefijo en el
            # separador, lo que ocultaba que _es_linea_separadora() no
            # sabia quitarlo-.
            stdout="[2026-08-31 12:47:21] ============================================================\n"
                   "[2026-08-31 12:47:22] Iniciando nuevo ciclo de revision.\n"
                   "[2026-08-31 12:47:22] COMPRAS: analizando 30 valores en lote...\n"
                   "[2026-08-31 12:47:22] Esperando 130s hasta la siguiente revision (cripto cada 60s, "
                   "acciones cada 130s)...\n"
                   "[2026-08-31 12:47:22] ============================================================\n"
                   "[2026-08-31 12:47:22] Iniciando nuevo ciclo de revision CRIPTO.\n"
                   "[2026-08-31 12:47:22] COMPRAS: analizando 6 criptomonedas en lote...\n"
                   "\n"
                   "########## VENTAS ##########\n"
                   "[2026-08-31 12:47:23] VENTAS: AMD - beneficio -2.42%, por debajo del umbral -> se mantiene.\n"
                   "[2026-08-31 12:47:24] VENTAS: META - beneficio 1.16%, MACD 5min BAJISTA -> VENDIENDO "
                   "(orden limitada al precio exacto).\n"
                   "[2026-08-31 12:47:24] VENTAS: META - orden colocada, estado: filled\n"
                   "[2026-08-31 12:47:25] COMPRAS: 6 analizados, 0 señales de compra, 0 errores.\n"
                   "[2026-08-31 12:47:26] COMPRAS CRIPTO: 6 analizados, 1 señales de compra, 0 errores.",
            returncode=0)
    return types.SimpleNamespace(returncode=1, stdout="", stderr="")


run_original_log = tb.subprocess.run
tb.subprocess.run = _run_falso_log_con_ruido
try:
    resultado_log = tb.procesar_comando("/log")
    check("/log: quita las lineas separadoras puramente decorativas ('===...')",
          "====" not in resultado_log, f"resultado={resultado_log!r}")
    check("/log: quita el ruido rutinario ('se mantiene', 'Iniciando nuevo ciclo', cabecera de seccion)",
          "se mantiene" not in resultado_log and "Iniciando nuevo ciclo" not in resultado_log
          and "##########" not in resultado_log,
          f"resultado={resultado_log!r}")
    check("/log: SI conserva las lineas de accion real (VENDIENDO, orden colocada)",
          "VENDIENDO" in resultado_log and "orden colocada" in resultado_log)
    check("/log: convierte el punto decimal a coma (formato español)",
          "1,16%" in resultado_log and "1.16%" not in resultado_log, f"resultado={resultado_log!r}")
    check("/log: quita el resumen de analisis SIN señales (0 señales de compra, 0 errores)",
          "0 señales de compra" not in resultado_log, f"resultado={resultado_log!r}")
    check("/log: SI conserva el resumen de analisis CON señales de compra (bug corregido sept. 2026: "
          "antes se filtraba por error cualquier resumen con 0 errores, aunque hubiera señales)",
          "1 señales de compra" in resultado_log, f"resultado={resultado_log!r}")
    check("/log: quita el separador '====...' aunque lleve el prefijo '[fecha hora] ' delante "
          "(bug real, sept. 2026: la comprobacion no lo quitaba antes de comprobar los caracteres)",
          "====" not in resultado_log, f"resultado={resultado_log!r}")
    check("/log: quita 'Iniciando nuevo ciclo de revision CRIPTO.' (bug real: el fragmento de ruido "
          "con el punto pegado no coincidia con la variante de cripto)",
          "Iniciando nuevo ciclo" not in resultado_log, f"resultado={resultado_log!r}")
    check("/log: quita 'analizando 6 criptomonedas en lote...' (bug real: el fragmento de ruido "
          "solo cubria la variante de acciones, '30 valores')",
          "en lote" not in resultado_log, f"resultado={resultado_log!r}")
    check("/log: quita 'Esperando Ns hasta la siguiente revision...' (no estaba en la lista de ruido)",
          "siguiente revision" not in resultado_log, f"resultado={resultado_log!r}")
finally:
    tb.subprocess.run = run_original_log
check("/ayuda -> lista de comandos", "/estado" in tb.procesar_comando("/ayuda"))
check("comando desconocido -> mensaje de error amigable, no excepcion",
      "No entiendo" in tb.procesar_comando("/algo_que_no_existe"))

# --- 2. Rangos de fecha por comando (hoy/ayer/semana) ---
llamadas_subprocess.clear()
resultado_hoy = tb.procesar_comando("/hoy")
resultado_ayer = tb.procesar_comando("/ayer")
resultado_semana = tb.procesar_comando("/semana")
check("/hoy y /ayer piden rangos DISTINTOS", resultado_hoy != resultado_ayer,
      f"hoy={resultado_hoy!r} ayer={resultado_ayer!r}")
check("/semana no lanza excepcion y devuelve texto", isinstance(resultado_semana, str) and resultado_semana)
check("/hoy combina el resumen de ACTIVIDAD con el detalle de CERRADAS",
      resultado_hoy.startswith("ACTIVIDAD de") and "CERRADAS de" in resultado_hoy,
      f"resultado_hoy={resultado_hoy!r}")

# --- 3. Arrancar/parar: exito ---
tb.subprocess.run = _run_falso_ok
check("/arrancar -> llama a 'systemctl start' via sudo, sin error",
      tb.procesar_comando("/arrancar") == "🟢 Bot arrancado.")
check("/parar -> llama a 'systemctl stop' via sudo, sin error",
      tb.procesar_comando("/parar") == "🔴 Bot parado.")
check("/arrancar SI ejecuto el comando sudo systemctl start bot-alpaca",
      ["sudo", "systemctl", "start", "bot-alpaca"] in llamadas_subprocess,
      f"llamadas={llamadas_subprocess}")

# --- 4. Arrancar/parar: fallo (p.ej. falta el permiso de sudoers) ---


def _run_falso_falla(cmd, **kwargs):
    if cmd[:2] == ["sudo", "systemctl"]:
        return types.SimpleNamespace(returncode=1, stdout="", stderr="sudo: a password is required")
    return types.SimpleNamespace(returncode=1, stdout="", stderr="")


run_original = tb.subprocess.run
tb.subprocess.run = _run_falso_falla
try:
    resultado_fallo = tb.procesar_comando("/arrancar")
    check("/arrancar con fallo de permisos -> devuelve aviso claro, no revienta",
          "No se pudo" in resultado_fallo and "password" in resultado_fallo,
          f"resultado={resultado_fallo!r}")
finally:
    tb.subprocess.run = run_original


# --- 4b. /actualizar (peticion del usuario, sept. 2026: poder desplegar
#     cambios sin SSH, solo desde Telegram): git pull + reinicio del
#     servicio si trajo cambios. ---
def _run_falso_pull_con_cambios(cmd, **kwargs):
    llamadas_subprocess.append(cmd)
    if cmd[:2] == ["git", "pull"]:
        return types.SimpleNamespace(returncode=0, stdout="Updating abc123..def456\n 3 files changed\n", stderr="")
    if cmd[:2] == ["sudo", "systemctl"]:
        return types.SimpleNamespace(returncode=0, stdout="", stderr="")
    return types.SimpleNamespace(returncode=1, stdout="", stderr="comando no reconocido")


llamadas_popen = []


def _popen_falso(cmd, **kwargs):
    llamadas_popen.append(cmd)
    return types.SimpleNamespace()


popen_original = tb.subprocess.Popen

# Peticion del usuario (dic. 2026): /actualizar ahora TAMBIEN refresca el
# tipo de cambio EUR/USD (ver actualizar_tipo_cambio_eur_usd()), asi que
# estos tests necesitan requests.get simulado para no intentar una
# consulta de red real durante los tests.
class _RespuestaFalsaCSVActualizar:
    def __init__(self, texto):
        self.text = texto

    def raise_for_status(self):
        pass


requests_get_original_actualizar = tb.requests.get
tb.requests.get = lambda url, params=None, timeout=None: _RespuestaFalsaCSVActualizar(
    "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n"
    "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-12-04,1.0801\n"
)

llamadas_subprocess.clear()
llamadas_popen.clear()
tb.subprocess.run = _run_falso_pull_con_cambios
tb.subprocess.Popen = _popen_falso
try:
    resultado_actualizar = tb.procesar_comando("/actualizar")
    check("/actualizar: con cambios nuevos, hace git pull Y reinicia bot-alpaca",
          "✅" in resultado_actualizar and "actualizado" in resultado_actualizar.lower()
          and ["sudo", "systemctl", "restart", "bot-alpaca"] in llamadas_subprocess,
          f"resultado={resultado_actualizar!r}, llamadas={llamadas_subprocess}")
    check("/actualizar: el mensaje incluye la salida de git pull",
          "abc123" in resultado_actualizar, f"resultado={resultado_actualizar!r}")
    check("/actualizar: peticion del usuario (sept. 2026) de poder actualizar tambien "
          "telegram_bot.py desde el movil -> programa su propio reinicio diferido "
          "(systemctl restart telegram-bot)",
          len(llamadas_popen) == 1 and "restart telegram-bot" in llamadas_popen[0][-1],
          f"llamadas_popen={llamadas_popen}")
    check("/actualizar: peticion del usuario (dic. 2026) de refrescar TAMBIEN el tipo de "
          "cambio EUR/USD cada vez que se llama, aunque haya cambios de codigo",
          "1,0801" in resultado_actualizar, f"resultado={resultado_actualizar!r}")
finally:
    tb.subprocess.run = run_original
    tb.subprocess.Popen = popen_original


def _run_falso_pull_sin_cambios(cmd, **kwargs):
    llamadas_subprocess.append(cmd)
    if cmd[:2] == ["git", "pull"]:
        return types.SimpleNamespace(returncode=0, stdout="Already up to date.\n", stderr="")
    return types.SimpleNamespace(returncode=1, stdout="", stderr="no deberia llamarse")


llamadas_subprocess.clear()
tb.subprocess.run = _run_falso_pull_sin_cambios
try:
    resultado_sin_cambios = tb.procesar_comando("/actualizar")
    check("/actualizar: sin cambios nuevos (Already up to date), NO reinicia el bot",
          "Ya estaba actualizado" in resultado_sin_cambios
          and not any(cmd[:2] == ["sudo", "systemctl"] for cmd in llamadas_subprocess),
          f"resultado={resultado_sin_cambios!r}, llamadas={llamadas_subprocess}")
    check("/actualizar: peticion del usuario (dic. 2026) de refrescar el tipo de cambio "
          "EUR/USD TAMBIEN cuando NO hay cambios de codigo (el caso mas habitual)",
          "1,0801" in resultado_sin_cambios, f"resultado={resultado_sin_cambios!r}")
finally:
    tb.subprocess.run = run_original
    tb.requests.get = requests_get_original_actualizar


def _run_falso_pull_conflicto(cmd, **kwargs):
    llamadas_subprocess.append(cmd)
    if cmd[:2] == ["git", "pull"]:
        return types.SimpleNamespace(returncode=1, stdout="",
                                      stderr="error: your local changes would be overwritten by merge")
    return types.SimpleNamespace(returncode=1, stdout="", stderr="no deberia llamarse")


llamadas_subprocess.clear()
tb.subprocess.run = _run_falso_pull_conflicto
try:
    resultado_conflicto = tb.procesar_comando("/actualizar")
    check("/actualizar: si git pull falla (p.ej. cambios locales sin commitear), avisa "
          "claramente y NO reinicia el bot",
          "⚠️" in resultado_conflicto and "local changes" in resultado_conflicto
          and not any(cmd[:2] == ["sudo", "systemctl"] for cmd in llamadas_subprocess),
          f"resultado={resultado_conflicto!r}, llamadas={llamadas_subprocess}")
finally:
    tb.subprocess.run = run_original


# --- 4c. /version (peticion derivada de un analisis de operaciones, sept.
#     2026: sirve para confirmar de un vistazo si un fix concreto ya esta
#     REALMENTE desplegado en el servidor, sin fiarse de la memoria). ---
def _run_falso_git_log(cmd, **kwargs):
    llamadas_subprocess.append(cmd)
    if cmd[:2] == ["git", "log"]:
        return types.SimpleNamespace(returncode=0, stdout="abc1234 2026-09-11 10:00:00 +0000 Un commit de prueba\n", stderr="")
    return types.SimpleNamespace(returncode=1, stdout="", stderr="no deberia llamarse")


llamadas_subprocess.clear()
tb.subprocess.run = _run_falso_git_log
try:
    resultado_version = tb.procesar_comando("/version")
    check("/version: devuelve el hash/fecha/mensaje del commit actual (git log -1)",
          "abc1234" in resultado_version and "Un commit de prueba" in resultado_version,
          f"resultado={resultado_version!r}")
finally:
    tb.subprocess.run = run_original


# --- 4d. /eurodolar (dic. 2026, peticion del usuario: el tipo de cambio
#     EUR/USD era una constante fija que solo se podia actualizar editando
#     el codigo a mano, y ademas pidio especificamente el dato OFICIAL del
#     BCE). Prueba primero la API oficial del BCE (CSV); si falla, cae a
#     frankfurter.app como respaldo; si fallan las dos, avisa sin tocar el
#     valor anterior. ---
class _RespuestaFalsaCSV:
    def __init__(self, texto):
        self.text = texto

    def raise_for_status(self):
        pass


class _RespuestaFalsaJSON:
    def __init__(self, datos):
        self._datos = datos

    def raise_for_status(self):
        pass

    def json(self):
        return self._datos


CSV_BCE_FALSO = ("KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n"
                 "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,2026-12-01,1.0812\n")

tipo_cambio_original_test = tb.bot.TIPO_CAMBIO_EUR_USD
requests_get_original = tb.requests.get

# Caso normal: la API del BCE responde bien, ni siquiera se llega a probar
# el respaldo.
tb.requests.get = lambda url, params=None, timeout=None: _RespuestaFalsaCSV(CSV_BCE_FALSO)
try:
    resultado_eurodolar = tb.procesar_comando("/eurodolar")
    check("/eurodolar: actualiza bot.TIPO_CAMBIO_EUR_USD con el valor oficial del BCE",
          tb.bot.TIPO_CAMBIO_EUR_USD == 1.0812, f"valor={tb.bot.TIPO_CAMBIO_EUR_USD}")
    check("/eurodolar: el mensaje confirma el valor nuevo, la fecha del dato y que la fuente es el BCE",
          "1,0812" in resultado_eurodolar and "2026-12-01" in resultado_eurodolar
          and "BCE (oficial)" in resultado_eurodolar,
          f"resultado={resultado_eurodolar!r}")
finally:
    tb.requests.get = requests_get_original
    tb.bot.TIPO_CAMBIO_EUR_USD = tipo_cambio_original_test

# Caso BCE caido: cae al respaldo (frankfurter.app) y lo deja claro en el mensaje.
def _get_falso_bce_caido_respaldo_ok(url, params=None, timeout=None):
    if "ecb.europa.eu" in url:
        raise ConnectionError("fallo simulado del BCE")
    return _RespuestaFalsaJSON({"amount": 1.0, "base": "EUR", "date": "2026-11-30", "rates": {"USD": 1.09}})


tb.requests.get = _get_falso_bce_caido_respaldo_ok
try:
    resultado_eurodolar_respaldo = tb.procesar_comando("/eurodolar")
    check("/eurodolar: si el BCE falla, cae al respaldo (frankfurter.app) y SI actualiza el valor",
          tb.bot.TIPO_CAMBIO_EUR_USD == 1.09, f"valor={tb.bot.TIPO_CAMBIO_EUR_USD}")
    check("/eurodolar: el mensaje deja claro que se uso el respaldo, no el BCE directamente",
          "respaldo" in resultado_eurodolar_respaldo, f"resultado={resultado_eurodolar_respaldo!r}")
finally:
    tb.requests.get = requests_get_original
    tb.bot.TIPO_CAMBIO_EUR_USD = tipo_cambio_original_test

# Caso ambas fuentes caidas: avisa claramente y NO toca el valor anterior.
def _get_falso_que_falla(url, params=None, timeout=None):
    raise ConnectionError("fallo simulado de red")


tb.requests.get = _get_falso_que_falla
try:
    resultado_eurodolar_error = tb.procesar_comando("/eurodolar")
    check("/eurodolar: si fallan BCE y respaldo, avisa claramente y NO revienta",
          "⚠️" in resultado_eurodolar_error and "ConnectionError" in resultado_eurodolar_error,
          f"resultado={resultado_eurodolar_error!r}")
    check("/eurodolar: con un fallo de red total, el valor en memoria NO cambia",
          tb.bot.TIPO_CAMBIO_EUR_USD == tipo_cambio_original_test,
          f"valor={tb.bot.TIPO_CAMBIO_EUR_USD}")
finally:
    tb.requests.get = requests_get_original


# --- 5. Comando que lanza una excepcion inesperada no rompe el bucle principal ---
def _formatear_que_falla(html=False):
    raise RuntimeError("fallo simulado en cartera")


formatear_original = tb.cartera.formatear_posiciones_abiertas
tb.cartera.formatear_posiciones_abiertas = _formatear_que_falla
try:
    # procesar_comando() propaga la excepcion (se captura en bucle_principal,
    # no aqui); comprobamos que al menos no corrompe el estado del modulo.
    exception_capturada = None
    try:
        tb.procesar_comando("/cartera")
    except RuntimeError as e:
        exception_capturada = e
    check("/cartera con fallo interno: la excepcion se propaga limpia (la captura bucle_principal)",
          exception_capturada is not None and "fallo simulado" in str(exception_capturada))
finally:
    tb.cartera.formatear_posiciones_abiertas = formatear_original


if fallos:
    print(f"\n{len(fallos)} test(s) FALLARON: {fallos}")
    sys.exit(1)
else:
    print("\nTodos los tests pasaron correctamente.")

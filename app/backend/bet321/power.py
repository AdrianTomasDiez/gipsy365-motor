"""Hiberna el PC cuando no hay nadie y lo despierta antes de la siguiente actualización (solo Windows).

Solo se activa con BET321_AUTO_HIBERNATE=1, que pone run_backend.ps1: el backend de desarrollo nunca hiberna.
"Hay alguien" = una sesión abierta y sin bloquear. Con la pantalla de bloqueo o sin sesión, no hay nadie.
"""

import ctypes
import functools
import logging
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta

log = logging.getLogger(__name__)

CHECK_EVERY = timedelta(minutes=5)
WAKE_EARLY = timedelta(minutes=3)  # el despertador suena antes de la tarea: Windows tarda en volver
STAY_IF_JOB_WITHIN = timedelta(minutes=15)  # no compensa hibernar para despertar enseguida
AWAY_FOR = timedelta(minutes=20)  # bloqueado al menos esto: una pausa corta no hiberna el PC
GRACE = timedelta(minutes=15)  # tras encenderlo tú, tiempo para meter la contraseña
# tareas que no despiertan al PC: solo se hacen mientras está encendido
NOT_WAKING = ("news", "power")

ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
_busy = 0
_timer = None


def enabled() -> bool:
    return sys.platform == "win32" and os.environ.get("BET321_AUTO_HIBERNATE") == "1"


class AutoHibernate:
    """Decide cuándo hibernar. Sin efectos: recibe la hora y el estado, devuelve la hora del despertador o None."""

    def __init__(self, now: datetime):
        self.away_since = None
        self.grace_until = now + GRACE  # al arrancar puede ser que lo acabes de encender tú
        self.wake_at = None
        self.last_check = now

    def check(self, now: datetime, active: bool, busy: bool, next_job: datetime | None) -> datetime | None:
        if now - self.last_check > 2 * CHECK_EVERY:  # el reloj ha saltado: el PC estaba hibernado
            # la primera comprobación tras despertar llega hasta 5 min tarde (va cada 5 min)
            ours = self.wake_at is not None and abs(now - self.wake_at) <= 2 * CHECK_EVERY
            if not ours:
                self.grace_until = now + GRACE
        self.last_check = now
        if active:
            self.away_since = None
            return None
        self.away_since = self.away_since or now
        if busy or next_job is None or now < self.grace_until or now - self.away_since < AWAY_FOR:
            return None
        if next_job - now <= STAY_IF_JOB_WITHIN:
            return None
        self.wake_at = next_job - WAKE_EARLY
        return self.wake_at


def busy(fn):
    """Marca una tarea como trabajo en curso: ni Bet321 ni Windows duermen el PC hasta que acabe."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        global _busy
        if not enabled():
            return fn(*args, **kwargs)
        _busy += 1
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        try:
            return fn(*args, **kwargs)
        finally:
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
            _busy -= 1

    return wrapper


def user_active() -> bool:
    """¿Hay una sesión abierta y sin bloquear en la pantalla del PC? Si no se puede saber, se supone que sí."""
    wts = ctypes.windll.wtsapi32
    session = ctypes.windll.kernel32.WTSGetActiveConsoleSessionId()
    buf, size = ctypes.c_void_p(), ctypes.c_ulong()
    if not wts.WTSQuerySessionInformationW(None, session, 25, ctypes.byref(buf), ctypes.byref(size)):  # WTSSessionInfoEx
        log.warning("Could not read the session state (error %s): assuming someone is using the PC", ctypes.GetLastError())
        return True
    try:
        # WTSINFOEXW: Level (4 bytes) y la unión alineada a 8: SessionId, SessionState (+12), SessionFlags (+16)
        state = ctypes.c_long.from_address(buf.value + 12).value
        flags = ctypes.c_long.from_address(buf.value + 16).value
    finally:
        wts.WTSFreeMemory(buf)
    return state == 0 and flags == 1  # WTSActive y WTS_SESSIONSTATE_UNLOCK


def set_wake(at: datetime) -> None:
    """Despertador de Windows (temporizador con reanudación) para la hora `at`."""
    global _timer
    k32 = ctypes.windll.kernel32
    k32.CreateWaitableTimerW.restype = ctypes.c_void_p
    k32.SetWaitableTimer.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_longlong), ctypes.c_long,
                                     ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool]  # fmt: skip
    if _timer is None:
        _timer = k32.CreateWaitableTimerW(None, True, None)
    # hora absoluta en FILETIME: unidades de 100 ns desde 1601 (UTC)
    due = ctypes.c_longlong((at - datetime(1601, 1, 1, tzinfo=UTC)) // timedelta(microseconds=1) * 10)
    if not k32.SetWaitableTimer(_timer, ctypes.byref(due), 0, None, None, True):
        raise ctypes.WinError()


def hibernate() -> None:
    subprocess.run(["shutdown", "/h"], check=True)


def night_shutdown() -> None:
    """Apaga el PC de madrugada si nadie lo usa; la alarma de la BIOS lo enciende a las 9:55.

    Sustituye a hibernar entre tareas: con la alarma de la BIOS activa (placa MSI, "Wake Up Event By: BIOS")
    los despertadores de Windows no encienden el PC (probado el 30/11), así que de día se queda encendido.
    """
    if user_active():
        log.info("Someone is using the PC: not shutting down tonight")
        return
    log.info("Nobody is using the PC: shutting down until the BIOS alarm (9:55)")
    subprocess.run(["shutdown", "/s", "/t", "60"], check=True)  # 1 min de margen para lo que esté a medias


def check(scheduler, auto: AutoHibernate) -> None:
    now = datetime.now(UTC)
    runs = [j.next_run_time for j in scheduler.get_jobs() if j.next_run_time and not j.id.startswith(NOT_WAKING)]
    wake = auto.check(now, user_active(), _busy > 0, min(runs, default=None))
    if wake:
        log.info("Nobody is using the PC: hibernating until %s", wake.astimezone().strftime("%d %H:%M"))
        set_wake(wake)
        hibernate()


if __name__ == "__main__":  # prueba: `python -m bet321.power` hiberna el PC y lo despierta a los 3 min
    import time

    logging.basicConfig(level=logging.INFO)
    wake = datetime.now(UTC) + timedelta(minutes=3)
    log.info("user_active=%s, waking at %s", user_active(), wake.astimezone().strftime("%H:%M:%S"))
    set_wake(wake)
    hibernate()
    time.sleep(300)  # el despertador muere con el proceso: hay que seguir vivo hasta que suene
    log.info("Woke up at %s", datetime.now().strftime("%H:%M:%S"))

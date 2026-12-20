"""Cliente del Worker de Cloudflare (app/worker): lee las ✅ de los picks aunque el PC esté apagado."""

import logging
import os

import httpx

log = logging.getLogger(__name__)


def _call(method: str, path: str, body=None):
    url, key = os.environ.get("WORKER_URL"), os.environ.get("WORKER_KEY")
    if not url or not key:
        return None
    try:
        r = httpx.request(method, url + path, json=body, headers={"Authorization": f"Bearer {key}"}, timeout=15)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        log.warning("Worker %s %s failed: %s", method, path, type(e).__name__)
        return None


def register(picks: list[dict]) -> bool:
    """picks: [{message_id, channel_id, kickoff (ms UTC)}]. El Worker los vigila hasta que empiezan."""
    return not picks or _call("PUT", "/picks", picks) is not None


def status(odds: dict) -> bool:
    """odds: {"used": n, "limit": m} de OddsPAPI del mes. El panel de estado del Worker lo enseña."""
    return _call("PUT", "/status", {"odds": odds}) is not None


def placed() -> dict[str, list[str]] | None:
    """Mensaje -> ids de Discord con ✅ vistos por última vez antes del partido. None si no responde."""
    return _call("GET", "/placed")


def radar(candidates: list[dict]) -> bool:
    """Props cerca de ser pick (bet321.radar): el Worker los mira cada minuto y lanza una pasada si alguno llega."""
    return _call("PUT", "/radar", candidates) is not None


def linked_bets() -> list[dict] | None:
    """Apuestas de la web (cuota y euros) de quien tiene Discord vinculado, en picks sin liquidar. None si no responde."""
    return _call("GET", "/linked-bets")


def discord_bets(body: dict) -> bool:
    """Apuestas de Discord y bancas, para quien vincule Discord en la web (el Worker solo escribe lo que cambia)."""
    return _call("PUT", "/discord-bets", body) is not None


def vip_picks(rows: list[dict]) -> bool:
    """Picks VIP sin censura para la web: solo los ve quien tiene la condición VIP (el Worker los guarda)."""
    return not rows or _call("PUT", "/vip-picks", rows) is not None


def web_picks(rows: list[dict]) -> bool:
    """Picks enviados y sus resultados para las cuentas de la web (el Worker solo escribe los que cambian)."""
    return not rows or _call("PUT", "/web-picks", rows) is not None


def bet_edits() -> list[dict] | None:
    """Euros y cuota apuntados con el botón "✏️ Mi apuesta" de los picks. None si no responde."""
    return _call("GET", "/bet-edits")


def ack_bet_edits(edits: list[dict]) -> bool:
    """Borra del Worker las ediciones ya aplicadas (las que se corrigieron entre medias se quedan para la siguiente)."""
    keys = [{k: e[k] for k in ("pick_id", "discord_id", "updated_at")} for e in edits]
    return not keys or _call("DELETE", "/bet-edits", keys) is not None


def own_bets() -> list[dict] | None:
    """Apuestas propias apuntadas con el botón "➕ Apuesta propia" (nuevas o cambiadas). None si no responde."""
    return _call("GET", "/own-bets")


def ack_own_bets(rows: list[dict]) -> bool:
    """Marca en el Worker las apuestas propias ya guardadas (las que cambiaron entre medias se quedan pendientes)."""
    return not rows or _call("DELETE", "/own-bets", rows) is not None


def own_legs() -> list[dict] | None:
    """Apuestas pendientes subidas con captura, con sus selecciones (own_bets.track). None si no responde."""
    return _call("GET", "/own-legs")


def save_own_legs(rows: list[dict]) -> bool:
    """Guarda las selecciones enlazadas y el resultado de las apuestas que han cambiado."""
    return not rows or _call("PUT", "/own-legs", rows) is not None

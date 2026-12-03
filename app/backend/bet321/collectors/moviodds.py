"""MoviOdds: Bet365 internacional (bet365.com/.com.au), casi al minuto y gratis.

Sus cuotas no se publican (no son las de bet365.es, la que apuesta el usuario). Solo sirve de alarma: dice cuándo movió
Bet365 cada mercado, para no mandar un aviso con una cuota de bet365.es (OddsPapi, pocas descargas al día) ya cambiada.
"""

import logging
import os
from datetime import UTC, datetime, timedelta

import httpx

from bet321.players_api import _fold

log = logging.getLogger(__name__)

URL = "https://moviodds.com/odds"
GAME_LINES = {"totals": "Total", "spreads": "Line", "h2h": "To Win"}  # dentro del grupo "Game"
ALT_GROUPS = {"totals": ("Alternative Game Total", "Alternative Game Total 2"),
              "spreads": ("Alternative Line", "Alternative Line 2")}  # fmt: skip
PROP_GROUPS = {"player_points": "Points", "player_rebounds": "Rebounds", "player_assists": "Assists",
               "player_threes": "Threes Made", "player_points_rebounds_assists": "Points, Assists & Rebounds",
               "player_steals": "Steals", "player_blocks": "Blocks"}  # fmt: skip


def snapshot() -> list[dict] | None:
    """Partidos de la NBA con sus cuotas (una petición); None sin claves o si todas fallan."""
    keys = [k.strip() for k in os.environ.get("MOVIODDS_KEYS", "").split(",") if k.strip()]
    for key in keys:  # una clave que falla no para: se prueba la siguiente (comparten la cuota de la cuenta)
        try:
            r = httpx.get(URL, params={"league": "NBA"}, headers={"X-API-Key": key}, timeout=30)
        except httpx.HTTPError as e:
            log.warning("MoviOdds failed: %s", type(e).__name__)
            continue
        if r.is_success:
            return r.json().get("matches", [])
        log.warning("MoviOdds %s", r.status_code)  # sin el cuerpo ni la URL: nunca la clave en el log
    return None


def _team(name: str) -> str:
    return _fold(name).split()[-1]  # "CHI Bulls" y "Chicago Bulls" -> "bulls"


def _ts(text: str) -> datetime:
    return datetime.fromisoformat(text[:19]).replace(tzinfo=UTC)  # "2026-12-03T13:35:18.829241209Z" (nanosegundos)


def last_change(matches: list[dict], item: dict) -> datetime | None:
    """Cuándo cambió Bet365 por última vez el mercado del aviso (en un prop, el de ese jugador); None si no está.

    `ts` de cada selección es su último cambio de cuota. shortcut: en un prop mira todo el mercado del jugador (sus
    escalones 10+, 15+...), no la línea exacta: Bet365 los mueve a la vez.
    """
    game, market = item["game"], item["market"]
    start = datetime.fromisoformat(game["start_time"])
    start = start if start.tzinfo else start.replace(tzinfo=UTC)
    teams = {_team(game["home"]["name"]), _team(game["away"]["name"])}
    player = item.get("player") and _fold(item["player"]["name"])
    for m in matches:
        if {_team(m["home"]), _team(m["away"])} != teams or abs(_ts(m["kickoff_utc"]) - start) > timedelta(hours=3):
            continue
        if player:
            quotes = [q for q in m["quotes"] if q["group_name"] == PROP_GROUPS.get(market) and _fold(q.get("line", "")) == player]
        else:
            quotes = [q for q in m["quotes"] if (q["group_name"] == "Game" and q.get("line") == GAME_LINES.get(market))
                      or q["group_name"] in ALT_GROUPS.get(market, ())]  # fmt: skip
        return max((_ts(q["ts"]) for q in quotes), default=None)
    return None

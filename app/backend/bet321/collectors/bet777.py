"""Cuotas de Bet777 (España) desde api.sportify.bet, la API pública de su web: sin clave, sin cookies.

Solo referencia (no va en SPANISH_BOOKS). Lee NBA, LaLiga y Champions de las próximas 72 h: ganador, hándicap NBA,
totales (y por equipo) y props de jugador NBA (puntos, rebotes, asistencias, triples, PRA).
Los nombres de mercado vienen en español e inglés mezclados: se usa `name_untranslated` (siempre inglés).
Las líneas "N or More" (una cuota por jugador) equivalen a "más de N - 0,5", como hace kambi.py.
"""

import logging
import os
import re
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from bet321.collectors.odds import _name_key, store_odds_snapshot
from bet321.collectors.oddspapi import same_team
from bet321.db import SessionLocal
from bet321.models import Game, Player, Team

log = logging.getLogger(__name__)

BASE = "https://api.sportify.bet/echo/v1"
BOOK = "Bet777"
PARAMS = {"bookmaker": "bet777es", "lang": "es"}
LISTS = {("baloncesto", "nba"): "nba", ("futbol", "espana-la-liga"): "football", ("futbol", "champions-league"): "football"}
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}
HOURS = 72
MIN_GAP = 1.0  # s entre peticiones: API pública, sin pasarse
PLAYER_STATS = {  # "Nombre (Equipo) <stat>" (más/menos) y "Player ... N or More <stat>" -> el nuestro
    "points": "player_points", "rebounds": "player_rebounds", "assists": "player_assists",
    "three-point made": "player_threes", "three-points": "player_threes",
    "points, assists and rebounds": "player_points_rebounds_assists",
}  # fmt: skip
PLAYER_OU = re.compile(r"^(.+?) \(([^)]+)\) (.+)$")  # "Bam Adebayo (Miami Heat) Rebounds"
PLAYER_PLUS = re.compile(r"^player (?:to score|to record|made) (\d+) or more (.+)$")  # "Player To Score 20 or More Points"
SIDES = {"W1": "home", "X": "draw", "W2": "away", "Home": "home", "Away": "away", "Over": "over", "Under": "under"}

_last_call = 0.0


def _get(path: str, **params) -> dict:
    global _last_call
    time.sleep(max(0.0, _last_call + MIN_GAP - time.monotonic()))
    try:
        if os.environ.get("WINAMAX_VIA_WORKER") == "1":  # en la nube (EE. UU.) Bet777 no da cuotas: puente del Worker
            r = httpx.get(os.environ["WORKER_URL"] + "/bet777", params=PARAMS | params | {"path": path}, timeout=60,
                          headers={"Authorization": f"Bearer {os.environ['WORKER_KEY']}"})  # fmt: skip
        else:
            r = httpx.get(f"{BASE}/{path}", params=PARAMS | params, headers=HEADERS, timeout=30)
    finally:
        _last_call = time.monotonic()
    r.raise_for_status()
    return r.json()


def market_rows(market: dict, sport: str, home: str, away: str) -> list[dict]:
    """Un mercado de Bet777 -> filas de Odds sin game_id/fetched_at/bookmaker; "player" es el nombre o None."""
    name = market.get("name_untranslated") or ""
    low = name.lower()
    ou, plus = PLAYER_OU.match(name), PLAYER_PLUS.match(low)
    rows = []
    for o in market.get("outcomes", []):
        if o.get("suspended") or not o.get("visible", True) or not o.get("odds") or o["odds"] <= 1:
            continue
        side, line, player, kind = SIDES.get(o.get("kind")), o.get("handicap"), None, None
        if low in ("match winner", "match result") and side in ("home", "draw", "away"):
            kind, line = "h2h", None  # "Match Winner" (NBA) incluye prórroga; el 1X2 de tiempo regular se ignora
        elif sport == "nba" and low == "points handicap" and side in ("home", "away"):
            kind, line = "spreads", line if side == "home" else -line  # nuestra línea es la del local
        elif low in ("total points", "total goals") and side in ("over", "under"):
            kind = "totals"
        elif low in ("team 1 total points", "team 1 total goals") and side in ("over", "under"):
            kind = "team_totals_home"
        elif low in ("team 2 total points", "team 2 total goals") and side in ("over", "under"):
            kind = "team_totals_away"
        elif sport == "nba" and ou and ou[2] in (home, away) and ou[3].lower() in PLAYER_STATS and side in ("over", "under"):
            kind, player = PLAYER_STATS[ou[3].lower()], ou[1]  # el equipo entre paréntesis descarta "Both Teams To Score (100) Points"
        elif sport == "nba" and plus and plus[2] in PLAYER_STATS and o.get("name"):
            kind, player, side, line = PLAYER_STATS[plus[2]], o["name"], "over", int(plus[1]) - 0.5
        if kind and side:
            rows.append({"market": kind, "side": side, "line": line, "price": float(o["odds"]), "player": player})
    return rows


def _link(s, sport: str, event: dict) -> tuple[Game | None, bool]:
    """Partido de la base con los mismos equipos a ±12 h, y si Bet777 los da al revés.

    En la NBA Bet777 pone primero al visitante ("Miami Heat vs Indiana Pacers" se juega en Indiana) y su
    "Home"/W1 es ese primero: hay que darle la vuelta a las filas.
    """
    start = datetime.fromisoformat(event["starts_at"])
    teams = {t.id: t.name for t in s.scalars(select(Team).where(Team.sport == sport))}
    best, score, swapped = None, 0, False
    for g in s.scalars(select(Game).where(Game.sport == sport, Game.start_time.between(
            (start - timedelta(hours=12)).replace(tzinfo=None), (start + timedelta(hours=12)).replace(tzinfo=None)))):  # fmt: skip
        home, away = teams[g.home_team_id], teams[g.away_team_id]
        for rev, (x, y) in ((False, (home, away)), (True, (away, home))):
            h, a = same_team(event["home_team"], x), same_team(event["away_team"], y)
            if h and a and h + a > score:
                best, score, swapped = g, h + a, rev
    return best, swapped


def swap_sides(r: dict) -> dict:
    """Fila con local y visitante cambiados: lado, mercado por equipo y línea del hándicap (siempre la del local)."""
    flip = {"home": "away", "away": "home"}
    market = {"team_totals_home": "team_totals_away", "team_totals_away": "team_totals_home"}.get(r["market"], r["market"])
    line = -r["line"] if r["market"] == "spreads" else r["line"]
    return r | {"market": market, "side": flip.get(r["side"], r["side"]), "line": line}


def sync() -> dict:
    """Lee Bet777 y guarda sus cuotas. Una competición o partido que falla no para los demás."""
    fetched_at, soon = datetime.now(UTC), datetime.now(UTC) + timedelta(hours=HOURS)
    counts, unknown = Counter(), set()
    with SessionLocal() as s:
        players = {"nba": {}, "football": {}}
        for p, sport in s.execute(select(Player, Team.sport).outerjoin(Team, Team.id == Player.team_id)):
            players[sport or "nba"][_name_key(p.name)] = p.id
        for (sport_slug, comp), sport in LISTS.items():
            try:
                data = _get("events-simple", sport=sport_slug, competition=comp, key="market_type")
            except httpx.HTTPError as e:
                log.warning("Bet777 %s: %s", comp, type(e).__name__)
                continue
            for ev in (e for c in data.get("competitions", []) for e in c.get("events", [])):
                start = datetime.fromisoformat(ev["starts_at"])
                if ev.get("is_live") or not fetched_at < start < soon or not ev.get("home_team"):
                    continue
                game, swapped = _link(s, sport, ev)
                if game is None:
                    unknown.add(ev["name"])
                    continue
                if (game.external_ids or {}).get("bet777") != ev["id"]:
                    game.external_ids = (game.external_ids or {}) | {"bet777": ev["id"]}
                try:
                    markets = _get("markets", event_id=ev["id"], group="all").get("markets", [])
                except httpx.HTTPError as e:
                    status = getattr(getattr(e, "response", None), "status_code", None)  # para ver qué responde desde la nube
                    log.warning("Bet777 event %s: %s %s", ev["id"], type(e).__name__, status)
                    continue
                rows = {}  # una fila por (mercado, jugador, línea, lado): la escalera "20 or More" repite la línea 19,5 del más/menos
                for m in markets:
                    for r in market_rows(m, sport, ev["home_team"], ev["away_team"]):
                        r = swap_sides(r) if swapped else r
                        name = r.pop("player")
                        if name is not None:
                            r["player_id"] = players[sport].get(_name_key(name))
                            if r["player_id"] is None:
                                continue
                        rows.setdefault((r["market"], r.get("player_id"), r["line"], r["side"]), r)
                store_odds_snapshot(s, fetched_at, [(game.id, {"bookmaker": BOOK, **r}) for r in rows.values()])
                counts[BOOK] += len(rows)
            s.commit()
    if unknown:
        log.info("Bet777: %d events without a game: %s", len(unknown), sorted(unknown)[:10])
    log.info("Bet777: rows %s", dict(counts))
    return dict(counts)

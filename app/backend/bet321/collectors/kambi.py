"""Cuotas de LeoVegas, Paf, Enracha y YoSports (España) desde la API pública de Kambi, su plataforma: sin clave y sin límite mensual.

Lee NBA, LaLiga y Champions de los partidos de las próximas 72 h: ganador, hándicap NBA, totales (y por equipo),
props de jugador NBA (puntos, rebotes, asistencias, triples, PRA...) y en fútbol goleador y tarjeta.
Las líneas "N+" (solo "Sí") equivalen a "más de N - 0,5", como hace winamax.py con "marca N o más".
"""

import logging
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from bet321.collectors.odds import _name_key, store_odds_snapshot
from bet321.collectors.oddspapi import same_team
from bet321.db import SessionLocal
from bet321.models import Game, Odds, Player, Team

log = logging.getLogger(__name__)

BASE = "https://eu-offering-api.kambicdn.com/offering/v2018"
BOOKS = {"leoes": "LeoVegas", "pafes": "Paf", "rankes": "Enracha", "yosportses": "YoSports"}  # código en Kambi (España) -> nombre
# Enracha y YoSports (07/12/2026): solo referencia hasta que el usuario abra cuenta (no van en SPANISH_BOOKS)
LISTS = {"football/spain/la_liga": "football", "football/champions_league": "football", "basketball/nba": "nba"}
PARAMS = {"lang": "en_GB", "market": "ES"}  # etiquetas en inglés (más estables); cuotas del mercado español
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"}
HOURS, QUICK_HOURS = 72, 36
MIN_GAP = 0.3  # s entre peticiones: API pública, sin pasarse
OT = " - including overtime"
PLAYER_OU = {  # mercado más/menos de jugador (NBA) -> el nuestro
    "points scored by the player": "player_points", "rebounds by the player": "player_rebounds",
    "assists by the player": "player_assists", "3-point field goals made by the player": "player_threes",
    "points, rebounds & assists by the player": "player_points_rebounds_assists",
    "steals by the player": "player_steals", "blocks by the player": "player_blocks",
    "points & rebounds by the player": "player_points_rebounds", "points & assists by the player": "player_points_assists",
    "rebounds & assists by the player": "player_rebounds_assists",
}  # fmt: skip
PLAYER_PLUS = {  # "N+ ... by the player" (solo Sí) -> el nuestro
    "points scored by the player": "player_points", "rebounds by the player": "player_rebounds",
    "assists by the player": "player_assists", "three-point field goals made by the player": "player_threes",
    "points, rebounds & assists by the player": "player_points_rebounds_assists",
    "points & rebounds by the player": "player_points_rebounds", "points & assists by the player": "player_points_assists",
    "rebounds & assists by the player": "player_rebounds_assists",
}  # fmt: skip
SIDES = {"OT_OVER": "over", "OT_UNDER": "under", "OT_ONE": "home", "OT_CROSS": "draw", "OT_TWO": "away"}

_last_call = 0.0


def _get(path: str) -> dict:
    global _last_call
    time.sleep(max(0.0, _last_call + MIN_GAP - time.monotonic()))
    try:
        r = httpx.get(f"{BASE}/{path}", params=PARAMS, headers=HEADERS, timeout=30)
    finally:
        _last_call = time.monotonic()
    r.raise_for_status()
    return r.json()


def offer_rows(offer: dict, sport: str, home: str, away: str) -> list[dict]:
    """Una oferta de Kambi -> filas de Odds sin game_id/fetched_at/bookmaker; "player" es el nombre o None."""
    label = (offer["criterion"].get("englishLabel") or offer["criterion"].get("label") or "").lower()
    base = label.removesuffix(OT)
    if sport == "nba" and not label.endswith(OT) and "by the player" not in label:
        return []  # en la NBA solo partido completo con prórroga (fuera cuartos y mitades)
    rows = []
    for o in offer["outcomes"]:
        if o.get("status", "OPEN") != "OPEN" or not o.get("odds"):
            continue
        price, line, kind = o["odds"] / 1000, (o["line"] / 1000 if o.get("line") is not None else None), o.get("type")
        player, market, side = None, None, SIDES.get(kind)
        if base in ("moneyline", "full time") and kind in ("OT_ONE", "OT_CROSS", "OT_TWO"):
            market = "h2h"
        elif base == "point spread" and kind in ("OT_ONE", "OT_TWO") and line is not None:
            market = "spreads"  # nuestra línea es la del local
            line = line if kind == "OT_ONE" else -line
        elif base in ("total points", "total goals") and side in ("over", "under"):
            market = "totals"
        elif base in (f"total points by {home.lower()}", f"total goals by {home.lower()}") and side in ("over", "under"):
            market = "team_totals_home"
        elif base in (f"total points by {away.lower()}", f"total goals by {away.lower()}") and side in ("over", "under"):
            market = "team_totals_away"
        elif base in PLAYER_OU and side in ("over", "under") and o.get("participant"):
            market, player = PLAYER_OU[base], o["participant"]
        elif kind == "OT_YES" and o.get("participant") and line is not None:
            plus = base.split("+ ", 1)
            if len(plus) == 2 and plus[1] in PLAYER_PLUS:
                market, player, side, line = PLAYER_PLUS[plus[1]], o["participant"], "over", line - 0.5
            elif sport == "football" and base == "to score":
                market, player, side, line = "player_goals", o["participant"], "over", 0.5
            elif sport == "football" and base == "to get a card":
                market, player, side, line = "player_cards", o["participant"], "over", 0.5
        if market and side:
            ref = f"{offer['id']}:{o['id']}:{o.get('line')}" if "id" in offer and "id" in o else None
            rows.append({"market": market, "side": side, "line": line, "price": price, "player": player, "ref": ref})
    return rows


def _link(s, sport: str, event: dict) -> Game | None:
    start = datetime.fromisoformat(event["start"].replace("Z", "+00:00"))
    teams = {t.id: t.name for t in s.scalars(select(Team).where(Team.sport == sport))}
    best, score = None, 0
    for g in s.scalars(select(Game).where(Game.sport == sport, Game.start_time.between(
            (start - timedelta(hours=12)).replace(tzinfo=None), (start + timedelta(hours=12)).replace(tzinfo=None)))):  # fmt: skip
        h, a = same_team(event["homeName"], teams[g.home_team_id]), same_team(event["awayName"], teams[g.away_team_id])
        if h and a and h + a > score:
            best, score = g, h + a
    return best


def fetch(quick: bool = False) -> tuple[list[tuple[str, str, dict, list[dict]]], datetime]:
    """Baja [(casa, deporte, partido, ofertas)] sin tocar la base. Una fuente que falla no para la otra.
    quick: solo la NBA de las próximas QUICK_HOURS."""
    fetched_at = datetime.now(UTC)
    soon, out = fetched_at + timedelta(hours=QUICK_HOURS if quick else HOURS), []
    for code, book in BOOKS.items():
        for path, sport in LISTS.items():
            if quick and sport != "nba":
                continue
            try:
                events = _get(f"{code}/listView/{path}.json").get("events", [])
            except httpx.HTTPError as e:
                log.warning("Kambi %s %s: %s", book, path, type(e).__name__)
                continue
            for ev in (item["event"] for item in events):
                start = datetime.fromisoformat(ev["start"].replace("Z", "+00:00"))
                if ev.get("state") != "NOT_STARTED" or not fetched_at < start < soon or "homeName" not in ev:
                    continue
                try:
                    out.append((book, sport, ev, _get(f"{code}/betoffer/event/{ev['id']}.json").get("betOffers", [])))
                except httpx.HTTPError as e:
                    log.warning("Kambi %s event %s: %s", book, ev["id"], type(e).__name__)
    return out, fetched_at


def store(found: list[tuple[str, str, dict, list[dict]]], fetched_at: datetime) -> dict:
    """Guarda las cuotas de los partidos que tenemos. Devuelve filas por casa."""
    counts, unknown, missing = Counter(), set(), set()
    with SessionLocal() as s:
        players = {"nba": {}, "football": {}}
        for p, sport in s.execute(select(Player, Team.sport).outerjoin(Team, Team.id == Player.team_id)):
            players[sport or "nba"][_name_key(p.name)] = p.id
        for book, sport, ev, offers in found:
            game = _link(s, sport, ev)
            if game is None:
                unknown.add(ev["name"])
                continue
            if (game.external_ids or {}).get("kambi") != ev["id"]:
                game.external_ids = (game.external_ids or {}) | {"kambi": ev["id"]}
            items = []
            for offer in offers:
                for r in offer_rows(offer, sport, ev["homeName"], ev["awayName"]):
                    name = r.pop("player")
                    if name is not None:
                        r["player_id"] = players[sport].get(_name_key(name))
                        if r["player_id"] is None:
                            if sport == "nba":
                                missing.add(name)
                            continue
                    items.append((game.id, {"bookmaker": book, **r}))
                    counts[book] += 1
            store_odds_snapshot(s, fetched_at, items)
        s.commit()
    if unknown:
        log.info("Kambi: %d events without a game: %s", len(unknown), sorted(unknown)[:10])
    if missing:
        log.info("Kambi: %d players without a match: %s", len(missing), sorted(missing)[:30])
    log.info("Kambi: rows %s", dict(counts))
    return dict(counts)

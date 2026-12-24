"""Cuotas de Winamax España leyendo su web pública (winamax.es): NBA, LaLiga y Champions."""

import argparse
import json
import logging
import os
import re
import threading
import time
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from bet321.collectors.odds import _name_key, store_odds_snapshot
from bet321.collectors.oddspapi import same_team
from bet321.db import Base, SessionLocal, engine
from bet321.models import Game, Odds, Player, Team
from bet321.players_api import _fold

log = logging.getLogger(__name__)

BASE_URL = "https://www.winamax.es"
BOOKMAKER = "Winamax"
# páginas de competición: solo traen la apuesta principal de cada partido
LISTINGS = (
    "/apuestas-deportivas/sports/2/15/177",  # NBA
    "/apuestas-deportivas/sports/1/32/36",  # LaLiga
    "/apuestas-deportivas/sports/1/800000542/151665",  # Champions
)
# srTournamentId aceptados (las páginas pueden colar otras competiciones o "ganador del torneo")
SPORTS = {"sr:tournament:132": "nba", "sr:tournament:8": "football", "sr:tournament:7": "football"}
# (deporte, marketId) -> mercado; solo partido completo: mitades y cuartos tienen otros marketId
MARKETS = {
    ("nba", 219): "h2h",  # "Ganador" con prórroga; el 1 es el 1X2 del tiempo reglamentario
    ("nba", 223): "spreads",
    ("nba", 225): "totals",
    ("nba", 921): "player_points",
    ("nba", 922): "player_assists",
    ("nba", 923): "player_rebounds",
    ("nba", 924): "player_threes",
    ("nba", 9053): "player_points_rebounds_assists",
    ("nba", 9054): "player_points_assists",
    ("nba", 9055): "player_rebounds_assists",
    ("nba", 9056): "player_points_rebounds",
    ("nba", 9060): "player_points",  # logros (1 vía "N+"): mismo formato over total=N-0.5
    ("nba", 9067): "player_assists",
    ("nba", 9068): "player_rebounds",
    ("nba", 9070): "player_threes",
    ("nba", 9178): "player_points_rebounds_assists",
    ("nba", 9179): "player_points_assists",  # logros de dos estadísticas: como el 9178, no van en LOGROS
    ("nba", 9180): "player_rebounds_assists",
    ("nba", 9181): "player_points_rebounds",
    ("nba", 9174): "player_steals",
    ("nba", 9175): "player_blocks",
    ("football", 1): "h2h",
    ("football", 7016): "spreads",
    ("football", 18): "totals",
    ("football", 166): "corners_totals",
    ("football", 139): "cards_totals",
    ("football", 40): "player_goals",  # Goleador: una cuota por jugador = más de 0,5
    ("football", 9001): "player_goals",  # Marca N goles o más
    ("football", 1678): "player_shots_on_target",
    ("football", 1577): "player_fouls",
    ("football", 1680): "player_cards",
}
H2H = {"1": "home", "x": "draw", "2": "away"}
# logros ("N+"): se guardan igual que el "más de" de los 2 vías; ref los distingue porque son los que se pueden combinar
# en MyMatch solo se combinan los logros sueltos (puntos, rebotes, asistencias, triples, robos y tapones), no los de
# PTS+REB+AST (9178): ese solo vale para apuestas simples
LOGROS, LOGRO = {9060, 9067, 9068, 9070, 9174, 9175}, "logro"
# shortcut: nombres en español que same_team no empareja; añadir aquí los que salgan en "Unmatched Winamax match"
ALIASES = {"Sporting Portugal": "Sporting", "Club Brujas": "Club Brugge"}
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept-Language": "es-ES,es;q=0.9",
}
MARK = "PRELOADED_STATE = "
MIN_GAP = 2.5  # s entre peticiones
FULL_HOURS = 72  # con full, página completa de los partidos que empiezan en este plazo
QUICK_HOURS = 36  # con quick, solo la NBA de este plazo (el de los picks)

_last_call = 0.0
_running = threading.Lock()


class Blocked(RuntimeError):
    """Respuesta que no es la página normal (error, captcha, reto): se para la ejecución sin reintentar."""


def parse_state(html: str) -> dict:
    return json.JSONDecoder().raw_decode(html, html.index(MARK) + len(MARK))[0]


def _page(path: str) -> dict:
    global _last_call
    time.sleep(max(0.0, _last_call + MIN_GAP - time.monotonic()))
    try:
        if os.environ.get("WINAMAX_VIA_WORKER") == "1":  # en la nube (fuera de España) Winamax sale vacío
            r = httpx.get(os.environ["WORKER_URL"] + "/winamax", params={"path": path}, timeout=60,
                          headers={"Authorization": f"Bearer {os.environ['WORKER_KEY']}"})  # fmt: skip
        else:
            # httpx.get suelto: sin cookies guardadas entre peticiones y sin seguir redirecciones
            r = httpx.get(BASE_URL + path, headers=HEADERS, timeout=30)
    finally:
        _last_call = time.monotonic()
    if r.status_code != 200 or MARK not in r.text:
        raise Blocked(f"Winamax {r.status_code} on {path} ({len(r.content)} bytes)")
    return parse_state(r.text)


def bet_rows(bet: dict, state: dict, sport: str) -> list[dict]:
    """Apuesta -> filas de Odds sin game_id/fetched_at; "player" es el nombre (props) o None."""
    key = MARKETS.get((sport, bet.get("marketId")))
    if key is None:
        return []
    special = dict(p.split("=", 1) for p in (bet.get("specialBetValue") or "").split("|") if "=" in p)
    rows = []
    for i, oid in enumerate(bet["outcomes"]):
        o, price = state["outcomes"].get(str(oid)), state["odds"].get(str(oid))
        if not o or not o.get("available", True) or not price:
            continue
        code, player, line = o.get("code"), None, None
        if key == "h2h":
            side = H2H.get(code)
        elif key == "spreads":
            # hcp es la línea del local, que va siempre primero ("Wizards -7.5" / "Magic +7.5" con hcp=-7.5)
            side, line = ("home", "away")[i] if len(bet["outcomes"]) == 2 else None, float(special["hcp"])
        elif code in ("over", "under"):
            side, line = code, float(special["total"])
            if key.startswith("player_"):
                player = bet["betTitle"].rsplit(" - ", 1)[1]  # "Número de puntos del jugador - Desmond Bane"
        elif key.startswith("player_") and (code or "").startswith("sr:player:"):
            # lista de jugadores "N o más": equivale a más de N - 0,5
            side, line, player = "over", int(special.get("count") or special.get("goals") or 1) - 0.5, o["label"].strip()
        else:
            side = None
        if side:
            rows.append({"market": key, "side": side, "line": line, "bookmaker": BOOKMAKER, "price": float(price), "player": player}
                        | ({"ref": LOGRO} if sport == "nba" and bet.get("marketId") in LOGROS else {}))
    return rows


def upcoming(states: list[dict], now: datetime) -> dict[int, dict]:
    """Partidos de nuestras competiciones aún sin empezar (sin apuestas de ganador del torneo)."""
    return {
        m["matchId"]: m
        for st in states
        for m in st.get("matches", {}).values()
        if m.get("srTournamentId") in SPORTS and m.get("status") == "PREMATCH"
        and m.get("competitor2Name") and m["matchStart"] > now.timestamp()
    }  # fmt: skip


def link(s, matches: dict[int, dict]) -> dict[int, Game]:
    """matchId -> Game existente con los mismos equipos a ±12 h (como en OddsPapi)."""
    teams = {t.id: t.name for t in s.scalars(select(Team))}
    linked = {}
    for m in matches.values():
        start = datetime.fromtimestamp(m["matchStart"], UTC)
        home, away = (ALIASES.get(m[k].strip(), m[k]) for k in ("competitor1Name", "competitor2Name"))
        games = s.scalars(select(Game).where(
            Game.sport == SPORTS[m["srTournamentId"]],
            Game.start_time.between(start - timedelta(hours=12), start + timedelta(hours=12)),
        ))  # fmt: skip
        best, score = None, 0
        for g in games:
            h, a = same_team(home, teams[g.home_team_id]), same_team(away, teams[g.away_team_id])
            if h and a and h + a > score:
                best, score = g, h + a
        if best is None:
            log.warning("Unmatched Winamax match %s (%s): %s at %s", m["matchId"], m["srTournamentId"], m["title"], start)
            continue
        best.external_ids = best.external_ids | {"winamax": m["matchId"]}  # dict nuevo: SQLAlchemy no ve cambios dentro del JSON
        linked[m["matchId"]] = best
    return linked


def _tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", _fold(name)) if t]


def _match_football_player(name: str, roster: list[tuple[int, list[str]]]) -> int | None:
    """Empareja un futbolista por apodo/apellido dentro de los dos equipos del partido (solo si es único)."""
    wt = _tokens(name)
    if not wt:
        return None
    wset = set(wt)
    hits = [pid for pid, pt in roster if set(pt) <= wset or wset <= set(pt)]
    if not hits and len(wt) >= 2:
        # mismo apellido (≥4 letras) e inicial del nombre ("Daniel Ceballos" vs "Dani Ceballos", "Abdelkabir Abqar" vs "Abdel Abqar")
        hits = [
            pid for pid, pt in roster
            if len(pt) >= 2 and pt[0][0] == wt[0][0] and (
                (len(wt[-1]) >= 4 and wt[-1] in pt[1:]) or (len(pt[-1]) >= 4 and pt[-1] in wt[1:])
            )
        ]
    return hits[0] if len(hits) == 1 else None


def store(states: list[dict], fetched_at: datetime) -> dict:
    matches = upcoming(states, fetched_at)
    merged = {k: {kk: v for st in states for kk, v in st.get(k, {}).items()} for k in ("bets", "outcomes", "odds")}
    by_market, unmatched, skipped = Counter(), set(), 0
    with SessionLocal() as s:
        games = link(s, matches)
        players = {"nba": {}, "football": {}}
        by_team: dict[int, list[tuple[int, list[str]]]] = defaultdict(list)
        for p, sport in s.execute(select(Player, Team.sport).outerjoin(Team, Team.id == Player.team_id)):
            players[sport or "nba"][_name_key(p.name)] = p.id  # sin equipo: hoy solo hay jugadores NBA
            if sport == "football" and p.team_id is not None:
                if pt := _tokens(p.name):
                    by_team[p.team_id].append((p.id, pt))
        dedup: dict[tuple, tuple[int, dict]] = {}
        for bet in merged["bets"].values():
            if not bet:  # Winamax manda null cuando retira un mercado
                continue
            m = matches.get(bet.get("matchId"))
            game = m and games.get(m["matchId"])
            if game is None:
                continue
            sport = SPORTS[m["srTournamentId"]]
            roster = (by_team.get(game.home_team_id, []) + by_team.get(game.away_team_id, [])) if sport == "football" else None
            for r in bet_rows(bet, merged, sport):
                name = r.pop("player")
                if name is not None:
                    r["player_id"] = players[sport].get(_name_key(name))
                    if r["player_id"] is None and roster:
                        r["player_id"] = _match_football_player(name, roster)
                    if r["player_id"] is None:
                        skipped += 1
                        unmatched.add(name)
                        continue
                # con ref: el logro y el 2 vías de la misma línea se guardan los dos (solo el logro se puede combinar)
                key = (game.id, r["bookmaker"], r["market"], r.get("player_id"), r.get("line"), r["side"], r.get("ref"))
                if key not in dedup or r["price"] > dedup[key][1]["price"]:
                    if key not in dedup:
                        by_market[r["market"]] += 1
                    dedup[key] = (game.id, r)
        store_odds_snapshot(s, fetched_at, list(dedup.values()))
        s.commit()
    if unmatched:
        log.info("Winamax: skipped %d prop rows of %d unknown players: %s", skipped, len(unmatched), sorted(unmatched)[:30])
    log.info("Winamax: %d matches, %d linked, rows %s", len(matches), len(games), dict(by_market))
    return {"matches": len(matches), "linked": len(games), "rows": sum(by_market.values()), "skipped_players": skipped}


def fetch(full: bool = False, quick: bool = False) -> tuple[list[dict], datetime]:
    """Baja las 3 competiciones; con full, también la página completa de cada partido en las próximas 72 h. No toca la base."""
    fetched_at = datetime.now(UTC)
    states = []
    try:
        for path in LISTINGS[:1] if quick else LISTINGS:
            states.append(_page(path))
        if full:
            soon = fetched_at + timedelta(hours=QUICK_HOURS if quick else FULL_HOURS)
            for match_id, m in upcoming(states, fetched_at).items():
                if m["matchStart"] <= soon.timestamp():
                    states.append(_page(f"/apuestas-deportivas/match/{match_id}"))
    except Blocked as e:
        log.error("%s: stopping this run", e)  # se guarda lo ya leído; nada de reintentos
    return states, fetched_at


def sync(full: bool = False) -> dict:
    """Baja y guarda."""
    if not _running.acquire(blocking=False):
        log.warning("Winamax sync already running: skipping")
        return {"pages": 0, "matches": 0, "linked": 0, "rows": 0, "skipped_players": 0}
    try:
        states, fetched_at = fetch(full)
        return {"pages": len(states), **store(states, fetched_at)}
    finally:
        _running.release()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--full", action="store_true", help="también mercados completos de los partidos en 72 h")
    Base.metadata.create_all(engine)
    print(sync(parser.parse_args().full))

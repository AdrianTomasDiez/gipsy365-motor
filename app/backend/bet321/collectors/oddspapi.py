"""Cuotas de las casas españolas del usuario (bet365.es, betway.es; betfair.es da 404) desde OddsPapi."""

import argparse
import calendar
import difflib
import json
import logging
import os
import re
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from sqlalchemy import select

from bet321.collectors.odds import _name_key, _utc, store_odds_snapshot
from bet321.db import Base, SessionLocal, engine
from bet321.models import Game, Odds, Player, Team
from bet321.players_api import _fold

log = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx registra la URL completa, que lleva la clave

BASE_URL = "https://api.oddspapi.io/v4"
BOOKS = {
    "bet365.es": "Bet365", "betfair.es": "Betfair Sportsbook", "betway.es": "Betway", "bwin.es": "bwin",
    "888sport.es": "888sport", "codere.es": "Codere", "pokerstars.es": "PokerStars",
}  # las 3 últimas son solo referencia hasta que el usuario abra cuenta (no van en SPANISH_BOOKS)
TOURNAMENTS = "132,8,7"  # NBA, LaLiga, Champions
SPORTS = {11: "nba", 10: "football"}
MIN_GAP = 1.5  # s entre dos llamadas cualesquiera (límite por endpoint: 0.5-1 s)
MIN_REMAINING = 20
PACE_SLACK = 10
HERE = Path(__file__).parent
# subconjunto de GET /v4/markets (20 MB): marketId -> [market, línea, {outcomeId: side}]; la línea va en el mercado
MARKETS = json.loads((HERE / "oddspapi_markets.json").read_text(encoding="utf-8"))
PARTICIPANTS_FILE = HERE / "oddspapi_participants.json"  # participantId -> nombre; los fixtures solo traen ids
STOPWORDS = {"fc", "cf", "cd", "rc", "ud", "sd", "ca", "sc", "ssc", "osc", "afc", "fk", "cp", "club", "de", "la", "a"}

_last_call = 0.0


def _get(path: str, **params):
    global _last_call
    key = os.environ.get("ODDSPAPI_KEY")
    if not key:
        raise RuntimeError("ODDSPAPI_KEY is not set")
    time.sleep(max(0.0, _last_call + MIN_GAP - time.monotonic()))
    try:
        r = httpx.get(BASE_URL + path, params={"apiKey": key, **params}, timeout=60)
    finally:
        _last_call = time.monotonic()
    if r.is_error:  # sin raise_for_status ni reintentos: su mensaje lleva la URL con la clave y los 4xx también cuentan
        raise RuntimeError(f"OddsPapi {r.status_code} on {path}: {r.text[:200]}")
    return r.json()


def account() -> tuple[int, int]:
    """(request_count, request_limit) del mes; GET /account no gasta cuota."""
    sub = _get("/account")["subscriptions"][0]
    return sub["request_count"], sub["request_limit"]


def budget_ok(count: int, limit: int, now: datetime, slack: int = PACE_SLACK) -> bool:
    if limit - count < MIN_REMAINING:
        log.warning("OddsPapi: only %d requests left this month: skipping", limit - count)
        return False
    pace = limit * now.day / calendar.monthrange(now.year, now.month)[1] + slack
    if count > pace:
        log.warning("OddsPapi: %d requests used, above pace %.0f for day %d: skipping", count, pace, now.day)
        return False
    return True


def _player_name(name: str) -> str:
    last, _, first = name.partition(", ")  # la API da "Carter Jr., Wendell"
    return f"{first} {last}" if first else name


def fixture_rows(fixture: dict) -> list[dict]:
    """Fixture -> filas de Odds sin game_id/fetched_at; "player" es el nombre (props) o None."""
    rows = []
    for slug, book in fixture.get("bookmakerOdds", {}).items():
        if slug not in BOOKS:
            continue
        bfid = str(book.get("bookmakerFixtureId") or "")
        for market_id, market in book.get("markets", {}).items():
            known = MARKETS.get(market_id)
            if known is None:
                continue
            key, line, sides = known
            # bet365.es en España solo ofrece logros de 1 vía en jugador (sin over/under); OddsPapi mezcla líneas 2-way
            two_way_players = set()
            if slug == "bet365.es" and key.startswith("player_"):
                two_way_players = {
                    pid
                    for oid, outcome in market["outcomes"].items()
                    if sides.get(oid) == "under"
                    for pid, p in outcome.get("players", {}).items()
                    if p.get("active") and p.get("price")
                }
            for outcome_id, outcome in market["outcomes"].items():
                side = sides.get(outcome_id)
                for player_id, p in outcome.get("players", {}).items():
                    if side is None or not p.get("active") or not p.get("price"):
                        continue
                    # OddsPapi a veces deja mercados huérfanos de un eventId antiguo (p. ej. bwin.es) con otro /events/<id>
                    if bfid and (m := re.search(r"/events/([^/?]+)", str(p.get("betslip") or ""))) and m.group(1) != bfid:
                        continue
                    if slug == "bet365.es" and key.startswith("player_") and (side == "under" or player_id in two_way_players):
                        continue
                    rows.append({
                        "market": key, "side": side, "line": None if key.startswith("h2h") else line,
                        "bookmaker": BOOKS[slug], "price": p["price"],
                        "player": _player_name(p["playerName"] or "") if player_id != "0" else None,
                    })  # fmt: skip
    return rows


def _tokens(name: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", _fold(name)) if t and t not in STOPWORDS]


def same_team(a: str, b: str) -> int:
    """Tokens del nombre más corto que aparecen (con erratas) en el otro, o 0 si falta alguno.

    Tolera "Deportivo Alaves"/"Alavés" o "Atletico Madrid"/"Atlético de Madrid", y no junta
    "Real Madrid" con "Real Sociedad".
    """
    short, long_ = sorted((_tokens(a), _tokens(b)), key=len)
    ok = all(any(difflib.SequenceMatcher(None, t, u).ratio() >= 0.75 for u in long_) for t in short)
    return len(short) if short and ok else 0


def link(s, fixtures: list[dict], names: dict[str, str]) -> dict[str, Game]:
    """fixtureId -> Game existente (NBA o creado por The Odds API) con los mismos equipos a ±12 h."""
    teams = {t.id: t.name for t in s.scalars(select(Team))}
    linked = {}
    for fx in fixtures:
        home, away = names.get(str(fx["participant1Id"]), ""), names.get(str(fx["participant2Id"]), "")
        start = _utc(fx["startTime"])
        games = s.scalars(select(Game).where(
            Game.sport == SPORTS[fx["sportId"]],
            Game.start_time.between(start - timedelta(hours=12), start + timedelta(hours=12)),
        ))  # fmt: skip
        best, score = None, 0
        for g in games:
            h, a = same_team(home, teams[g.home_team_id]), same_team(away, teams[g.away_team_id])
            if h and a and h + a > score:
                best, score = g, h + a
        if best is None:
            log.warning("Unmatched OddsPapi fixture %s (t%s): %s vs %s at %s", fx["fixtureId"], fx["tournamentId"], home, away, start)
            continue
        best.external_ids = best.external_ids | {"oddspapi": fx["fixtureId"]}  # dict nuevo: SQLAlchemy no ve cambios dentro del JSON
        linked[fx["fixtureId"]] = best
    return linked


def _names(fixtures: list[dict], offline: bool) -> dict[str, str]:
    names = json.loads(PARTICIPANTS_FILE.read_text(encoding="utf-8"))
    missing = {fx["sportId"] for fx in fixtures for k in ("participant1Id", "participant2Id") if str(fx[k]) not in names}
    if missing and not offline:
        # raro (equipo nuevo en la competición): 1 petición por deporte, y se guardan solo los ids que faltaban
        wanted = {str(fx[k]) for fx in fixtures for k in ("participant1Id", "participant2Id")}
        for sport in missing:
            names |= {k: v for k, v in _get("/participants", sportId=sport).items() if k in wanted}
        PARTICIPANTS_FILE.write_text(json.dumps(dict(sorted(names.items())), ensure_ascii=False, indent=0), encoding="utf-8")
    return names


def store(fixtures: list[dict], offline: bool = False) -> dict:
    """Vincula y guarda una respuesta de odds-by-tournaments. Devuelve un resumen."""
    fetched_at = datetime.now(UTC)
    fixtures = [fx for fx in fixtures if _utc(fx["startTime"]) > fetched_at]  # sin cuotas en directo
    names = _names(fixtures, offline)
    stats = {"fixtures": Counter(), "unlinked": Counter(), "rows": Counter(), "players_matched": set(), "players_unmatched": set()}
    with SessionLocal() as s:
        linked = link(s, fixtures, names)
        players = {sport: {} for sport in SPORTS.values()}
        for p, sport in s.execute(select(Player, Team.sport).outerjoin(Team, Team.id == Player.team_id)):
            players[sport or "nba"][_name_key(p.name)] = p.id  # sin equipo: hoy solo hay jugadores NBA
        football_props, items = 0, []
        for fx in fixtures:
            stats["fixtures"][fx["tournamentId"]] += 1
            game = linked.get(fx["fixtureId"])
            if game is None:
                stats["unlinked"][fx["tournamentId"]] += 1
                continue
            sport = SPORTS[fx["sportId"]]
            for r in fixture_rows(fx):
                name = r.pop("player")
                if name is not None:
                    if not players[sport]:
                        football_props += 1
                        continue
                    r["player_id"] = players[sport].get(_name_key(name))
                    stats["players_matched" if r["player_id"] else "players_unmatched"].add(name)
                    if r["player_id"] is None:
                        continue
                items.append((game.id, r))
                stats["rows"][r["market"]] += 1
        store_odds_snapshot(s, fetched_at, items)
        s.commit()
    if football_props:
        log.info("Skipped %d football prop rows: no football players in the DB yet", football_props)
    if stats["players_unmatched"]:
        log.warning("%d unmatched OddsPapi players: %s", len(stats["players_unmatched"]), sorted(stats["players_unmatched"])[:30])
    stats["football_props_skipped"] = football_props
    log.info("OddsPapi: %d fixtures, %d linked, %d rows", len(fixtures), len(linked), sum(stats["rows"].values()))
    return stats


def sync_book(slug: str) -> dict:
    """1 petición: todas las cuotas de una casa para NBA, LaLiga y Champions."""
    fixtures = _get("/odds-by-tournaments", bookmaker=slug, tournamentIds=TOURNAMENTS, oddsFormat="decimal")
    return store(fixtures)


def run_scheduled(books: list[str]) -> None:
    """Job del scheduler: salta sin clave o si el gasto del mes va por delante del ritmo previsto."""
    if not os.environ.get("ODDSPAPI_KEY"):
        log.info("ODDSPAPI_KEY not set: skipping OddsPapi")
        return
    for slug in books:
        try:
            if budget_ok(*account(), datetime.now(UTC)):
                sync_book(slug)
        except Exception:  # una casa que falla no debe impedir la otra ni las alertas
            log.exception("OddsPapi sync failed for %s", slug)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--book", default="bet365.es", choices=list(BOOKS))
    parser.add_argument("--from-file", help="respuesta guardada de odds-by-tournaments (no gasta peticiones)")
    args = parser.parse_args()
    Base.metadata.create_all(engine)
    if args.from_file:
        result = store(json.loads(Path(args.from_file).read_text(encoding="utf-8")), offline=True)
    else:
        print("account before", account())
        result = sync_book(args.book)
        print("account after", account())
    for k, v in result.items():
        print(k, len(v) if isinstance(v, set) else v)

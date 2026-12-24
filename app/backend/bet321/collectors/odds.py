import calendar
import logging
import os
import re
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased

from bet321.db import Base, SessionLocal, engine
from bet321.models import Game, Odds, Player, Team
from bet321.players_api import _fold

log = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx registra la URL completa, que lleva la clave

BASE_URL = "https://api.the-odds-api.com/v4"
FEATURED = {
    "basketball_nba": "h2h,spreads,totals",
    "soccer_spain_la_liga": "h2h,totals",
    "soccer_uefa_champs_league": "h2h,totals",
}
FOOTBALL_LEAGUES = {"soccer_spain_la_liga": "laliga", "soccer_uefa_champs_league": "ucl"}
PROPS_MARKETS = (
    "player_points,player_rebounds,player_assists,player_threes,"
    "player_points_rebounds_assists,player_steals,player_blocks"
)
# Comprobado (2026-11-28): en "eu" solo Pinnacle y BetOnline dan props NBA; bastan para la cuota justa
# y cuesta la mitad que "us,eu". Ninguna casa española del usuario ofrece props en la API.
PROPS_REGIONS = "eu"
MIN_CREDITS = 30
MONTHLY_CREDITS = 500  # plan gratuito
PACE_SLACK = 15

credits: dict[str, int] = {}  # remaining / used / last de la última llamada


def _get(path: str, **params):
    key = os.environ.get("ODDS_API_KEY")
    if not key:
        raise RuntimeError("ODDS_API_KEY is not set")
    params = {"apiKey": key, "oddsFormat": "decimal", "dateFormat": "iso", **params}
    r = httpx.get(BASE_URL + path, params=params, timeout=30)
    for name in ("remaining", "used", "last"):
        if f"x-requests-{name}" in r.headers:
            credits[name] = int(float(r.headers[f"x-requests-{name}"]))
    log.info("The Odds API %s: %s credits remaining (last call cost %s)", path, credits.get("remaining"), credits.get("last"))
    if r.is_error:  # sin raise_for_status: su mensaje incluye la URL con la clave
        raise RuntimeError(f"The Odds API {r.status_code} on {path}: {r.text[:200]}")
    return r.json()


def _utc(iso: str) -> datetime:
    return datetime.fromisoformat(iso).astimezone(UTC)


SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}
ALIASES = {  # la casa dice el nombre entero (o con una errata) y nosotros el de la NBA
    "nicolasclaxton": "nicclaxton", "alexandresarr": "alexsarr", "sviatoslavmykhailiuk": "svimykhailiuk", "egordenim": "egordemin",
}  # fmt: skip


def _name_key(name: str) -> str:
    """Nombre para emparejar: solo letras y sin "Jr." ni "III", que cada casa escribe a su manera ("P.J. Washington" ==
    "PJ Washington Jr.", "Day'Ron Sharpe" == "Day Ron Sharpe"). Ningún par de jugadores de la NBA coincide (24/12)."""
    words = re.sub(r"[^a-z0-9 ]", "", _fold(name)).split()
    if len(words) > 1 and words[-1] in SUFFIXES:
        words.pop()
    key = "".join(words)
    return ALIASES.get(key, key)


def _book_name(book: dict) -> str:
    # la API llama "Betfair" al Exchange; el usuario apuesta en Betfair Sportsbook, que es otra casa
    return "Betfair Exchange" if book["key"].startswith("betfair_ex") else book["title"]


def event_rows(event: dict) -> list[dict]:
    """Evento v4 -> filas de Odds sin game_id/fetched_at; "player" es el nombre del jugador (props) o None."""
    sides = {event["home_team"]: "home", event["away_team"]: "away", "Draw": "draw", "Over": "over", "Under": "under"}
    rows = []
    for book in event.get("bookmakers", []):
        for market in book["markets"]:
            # los exchanges (Betfair, Matchbook) añaden "h2h_lay": cuotas para apostar en contra, no comparables
            if market["key"].endswith("_lay"):
                continue
            for o in market["outcomes"]:
                side = sides.get(o["name"])
                if side is None:
                    continue
                # en spreads la línea es siempre la del local: la del visitante es -su punto
                line = -o["point"] if market["key"] == "spreads" and side == "away" else o.get("point")
                rows.append({
                    "market": market["key"], "side": side, "line": line,
                    "bookmaker": _book_name(book), "price": o["price"], "player": o.get("description"),
                })  # fmt: skip
    return rows


def prop_rows(event: dict, player_ids: dict[str, int]) -> tuple[list[dict], set[str]]:
    """Filas de props con player_id; player_ids va de _name_key(nombre) a id. Devuelve también los no encontrados."""
    rows, unmatched = [], set()
    for r in event_rows(event):
        name = r.pop("player") or ""
        r["player_id"] = player_ids.get(_name_key(name))
        if r["player_id"] is None:
            unmatched.add(name)
        else:
            rows.append(r)
    return rows, unmatched


def link_nba(s, events: list[dict]) -> dict[str, Game]:
    """event id -> Game NBA existente con los mismos equipos y a ±12 h; guarda el id en external_ids."""
    names = {t.id: _fold(t.name) for t in s.scalars(select(Team).where(Team.sport == "nba"))}
    linked = {}
    for ev in events:
        start = _utc(ev["commence_time"])
        games = s.scalars(
            select(Game).where(Game.sport == "nba", Game.start_time.between(start - timedelta(hours=12), start + timedelta(hours=12)))
        )
        home, away = _fold(ev["home_team"]), _fold(ev["away_team"])
        game = next((g for g in games if names[g.home_team_id] == home and names[g.away_team_id] == away), None)
        if game is None:
            log.warning("Unmatched NBA event %s: %s vs %s at %s", ev["id"], ev["home_team"], ev["away_team"], start)
            continue
        game.external_ids = game.external_ids | {"oddsapi": ev["id"]}  # dict nuevo: SQLAlchemy no ve cambios dentro del JSON
        linked[ev["id"]] = game
    return linked


def link_football(s, events: list[dict], league: str) -> dict[str, Game]:
    """event id -> Game de fútbol; reutiliza equipos y partidos que ya creó ESPN antes de crear otros."""
    from bet321.collectors.espn_football import team_key  # import aquí: espn_football importa este módulo

    teams = {team_key(t.name): t for t in s.scalars(select(Team).where(Team.sport == "football"))}
    football = list(s.scalars(select(Game).where(Game.sport == "football")))
    games = {g.external_ids["oddsapi"]: g for g in football if "oddsapi" in g.external_ids}
    for ev in events:
        for name in (ev["home_team"], ev["away_team"]):
            if team_key(name) not in teams:
                teams[team_key(name)] = Team(sport="football", league=league, name=name, short_name=name, external_ids={"oddsapi": name})
                s.add(teams[team_key(name)])
    s.flush()
    for ev in events:
        home, away = teams[team_key(ev["home_team"])], teams[team_key(ev["away_team"])]
        start = _utc(ev["commence_time"])
        game = games.get(ev["id"]) or next(
            (g for g in football if {g.home_team_id, g.away_team_id} == {home.id, away.id}
             and abs(g.start_time.replace(tzinfo=UTC) - start) < timedelta(hours=6)), None)  # creado por ESPN
        if game is None:
            game = Game(sport="football", league=league, status="scheduled", home_team_id=home.id, away_team_id=away.id)
            s.add(game)
        game.external_ids = {**(game.external_ids or {}), "oddsapi": ev["id"]}
        games[ev["id"]] = game
        game.start_time = start
    s.flush()
    return {ev["id"]: games[ev["id"]] for ev in events}


snapshots = 0  # descargas guardadas en este proceso: picks.prop_rows sabe así si las cuotas han cambiado


def store_odds_snapshot(session: Session, fetched_at: datetime, items: list[tuple[int, dict]]) -> tuple[int, int]:
    """Guarda una descarga sin duplicar filas idénticas a la anterior: si (partido, casa, mercado,
    jugador, línea, lado, ref) mantiene precio, actualiza `fetched_at` en vez de insertar otra fila;
    así `_latest()` sigue viendo todas las líneas activas y las retiradas dejan de verse."""
    global snapshots
    if not items:
        return 0, 0
    snapshots += 1
    game_ids = {gid for gid, _ in items}
    books = {r["bookmaker"] for _, r in items}
    last = func.max(Odds.fetched_at).over(partition_by=(Odds.game_id, Odds.bookmaker)).label("last")
    sub = select(Odds, last).where(Odds.game_id.in_(game_ids), Odds.bookmaker.in_(books)).subquery()
    odds_alias = aliased(Odds, sub)
    prev = {}
    for o in session.scalars(select(odds_alias).where(sub.c.fetched_at == sub.c.last)):
        prev[(o.game_id, o.bookmaker, o.market, o.player_id, o.line, o.side, o.ref)] = o
    inserted = bumped = 0
    for gid, r in items:
        key = (gid, r["bookmaker"], r["market"], r.get("player_id"), r.get("line"), r["side"], r.get("ref"))
        old = prev.pop(key, None)
        if old is not None and old.price == r["price"] and old.ref == r.get("ref"):
            old.fetched_at = fetched_at
            bumped += 1
        else:
            session.add(Odds(game_id=gid, fetched_at=fetched_at, **r))
            inserted += 1
    return inserted, bumped


def sync_featured(sport_key: str, markets: str | None = None) -> int:
    """Una foto de h2h/spreads/totals de la región eu. Cuesta mercados × 1 región créditos. Devuelve filas guardadas."""
    events = _get(f"/sports/{sport_key}/odds", regions="eu", markets=markets or FEATURED[sport_key])
    fetched_at = datetime.now(UTC)
    # sin cuotas en directo (fuera de alcance): la API también devuelve partidos ya empezados
    events = [ev for ev in events if _utc(ev["commence_time"]) > fetched_at]
    with SessionLocal() as s:
        if sport_key == "basketball_nba":
            linked = link_nba(s, events)
        else:
            linked = link_football(s, events, FOOTBALL_LEAGUES[sport_key])
        items = []
        for ev in events:
            if ev["id"] not in linked:
                continue
            gid = linked[ev["id"]].id
            for r in event_rows(ev):
                r.pop("player")
                items.append((gid, r))
        store_odds_snapshot(s, fetched_at, items)
        rows = len(items)
        s.commit()
    log.info("%s: %d events, %d linked, %d odds rows", sport_key, len(events), len(linked), rows)
    return rows


def fetch_event_props(game_id: int, manual: bool = True, markets: str = PROPS_MARKETS) -> dict | None:
    """Props NBA de un partido ya vinculado. Cuesta mercados × regiones créditos (7 con PROPS_MARKETS y 1 región)."""
    if not manual and _low_credits():
        return None
    with SessionLocal() as s:
        game = s.get(Game, game_id)
        event = _get(
            f"/sports/basketball_nba/events/{game.external_ids['oddsapi']}/odds",
            regions=PROPS_REGIONS, markets=markets,
        )  # fmt: skip
        nba_teams = select(Team.id).where(Team.sport == "nba")
        players = s.scalars(select(Player).where(or_(Player.team_id.in_(nba_teams), Player.team_id.is_(None))))
        # los jugadores de los dos equipos van al final para que ganen en nombres repetidos
        in_game = (game.home_team_id, game.away_team_id)
        player_ids = {_name_key(p.name): p.id for p in sorted(players, key=lambda p: p.team_id in in_game)}
        rows, unmatched = prop_rows(event, player_ids)
        fetched_at = datetime.now(UTC)
        store_odds_snapshot(s, fetched_at, [(game_id, r) for r in rows])
        s.commit()
    if unmatched:
        log.warning("Game %s props: %d unmatched players: %s", game_id, len(unmatched), sorted(unmatched))
    return {"rows": len(rows), "credits_used": credits.get("last"), "credits_remaining": credits.get("remaining")}


def _low_credits() -> bool:
    # sin dato todavía (recién arrancado) se deja pasar: la llamada registra los créditos
    if credits.get("remaining", MIN_CREDITS) < MIN_CREDITS:
        log.warning("Only %s The Odds API credits left: skipping scheduled call", credits["remaining"])
        return True
    return False


def has_event_soon(sport_key: str, days: int = 3) -> bool:
    """GET /events no gasta créditos: sirve para no pagar una foto de cuotas en semanas sin partidos."""
    now = datetime.now(UTC)
    return any(now <= _utc(ev["commence_time"]) <= now + timedelta(days=days) for ev in _get(f"/sports/{sport_key}/events"))


def pace_ok(used: int, remaining: int, now: datetime) -> bool:
    if remaining < MIN_CREDITS:
        log.warning("Only %d The Odds API credits left: skipping scheduled call", remaining)
        return False
    pace = MONTHLY_CREDITS * now.day / calendar.monthrange(now.year, now.month)[1] + PACE_SLACK
    if used > pace:
        log.warning("The Odds API: %d credits used, above pace %.0f for day %d: skipping", used, pace, now.day)
        return False
    return True


def run_scheduled(sport_key: str) -> None:
    """Job del scheduler: salta sin clave, sin partidos en 3 días o si el gasto va por delante del ritmo del mes."""
    if not os.environ.get("ODDS_API_KEY"):
        log.info("ODDS_API_KEY not set: skipping %s odds", sport_key)
        return
    # /events es gratis y además trae en las cabeceras los créditos actuales para decidir
    if not has_event_soon(sport_key):
        log.info("No %s events in the next 3 days: skipping odds", sport_key)
        return
    if pace_ok(credits.get("used", 0), credits.get("remaining", MIN_CREDITS), datetime.now(UTC)):
        sync_featured(sport_key)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    Base.metadata.create_all(engine)
    for sport in FEATURED:
        print(sport, sync_featured(sport), "rows")
    print("credits remaining", credits.get("remaining"))

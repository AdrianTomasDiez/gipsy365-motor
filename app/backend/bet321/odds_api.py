import math
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session, aliased

from bet321.analysis.value import SPANISH_BOOKS, analyze_group, net_price
from bet321.models import Game, Odds, Player, Team
from bet321.players_api import SessionDep, _get_player, _next_game

router = APIRouter(prefix="/api")
Sport = Literal["nba", "football"]

PROP_STATS = {
    "player_points": "pts",
    "player_rebounds": "reb",
    "player_assists": "ast",
    "player_threes": "fg3m",
    "player_points_rebounds_assists": "pra",
    "player_points_rebounds": "pr",  # 07/12: solo Winamax y Kambi
    "player_points_assists": "pa",
    "player_rebounds_assists": "ra",
    "player_steals": "stl",
    "player_blocks": "blk",
}
# mismo mercado, otra clave: en fútbol "player_assists" son asistencias de gol
FOOTBALL_PROP_STATS = {
    "player_goals": "goals",
    "player_assists": "assists",
    "player_shots_on_target": "sot",
    "player_fouls": "fouls",
    "player_cards": "cards",
}
MARKET_ORDER = ["h2h", "h2h_2up", "spreads", "totals", "team_totals_home", "team_totals_away", *PROP_STATS, *FOOTBALL_PROP_STATS]
# valor y arbitraje solo entre cuotas descargadas casi a la vez: con horas de diferencia la línea ya se ha movido
MAX_SKEW = timedelta(minutes=15)


def _iso(dt: datetime) -> str:
    # SQLite pierde la zona horaria al guardar; todo se escribe en UTC
    return dt.replace(tzinfo=UTC).isoformat()


def _team(team: Team) -> dict:
    return {"id": team.id, "name": team.name, "short_name": team.short_name}


def _game(game: Game, home: Team, away: Team) -> dict:
    return {"id": game.id, "sport": game.sport, "league": game.league, "start_time": _iso(game.start_time),
            "home": _team(home), "away": _team(away), "external_ids": game.external_ids or {}}


def _games_query():
    home, away = aliased(Team), aliased(Team)
    return (
        select(Game, home, away)
        .join(home, home.id == Game.home_team_id)
        .join(away, away.id == Game.away_team_id)
        .order_by(Game.start_time)
    )


def _upcoming(sport: str | None):
    query = _games_query().where(
        Game.status == "scheduled", Game.start_time >= datetime.now(UTC) - timedelta(hours=3)
    )
    return query.where(Game.sport == sport) if sport else query


def _latest(session: Session, *where) -> list:
    """Filas de la última descarga de cada casa para cada (partido, mercado), con el nombre del jugador.

    Se toma la descarga entera, no la última fila de cada línea: si una casa retira una línea,
    su precio viejo no debe seguir contando (daría arbitrajes falsos).
    """
    last = func.max(Odds.fetched_at).over(partition_by=(Odds.game_id, Odds.market, Odds.bookmaker)).label("last")
    sub = select(Odds, last).where(*where).subquery()
    odds = aliased(Odds, sub)
    query = (
        select(odds, Player.name)
        .outerjoin(Player, Player.id == odds.player_id)
        .where(sub.c.fetched_at == sub.c.last)
    )
    return session.execute(query).all()


def _groups(rows: list) -> dict[tuple, list]:
    groups = defaultdict(list)
    for odds, name in rows:
        groups[(odds.game_id, odds.market, odds.player_id, odds.line)].append((odds, name))
    return groups


def _labels(market: str, line: float | None, home: Team | None, away: Team | None) -> dict[str, str]:
    if market in ("h2h", "h2h_2up"):
        return {"home": home.name, "away": away.name, "draw": "Empate"}
    if market == "spreads":
        return {"home": f"{home.short_name} {line:+g}", "away": f"{away.short_name} {-line:+g}"}
    if market in ("team_totals_home", "team_totals_away"):
        team = (home if market == "team_totals_home" else away).short_name
        return {"over": f"{team} más de {line:g}", "under": f"{team} menos de {line:g}"}
    return {"over": f"Más de {line:g}", "under": f"Menos de {line:g}"}


def _books(rows: list) -> dict[str, dict[str, float]]:
    books = defaultdict(dict)
    for odds, _ in rows:
        # en exchanges se analiza (y se muestra) la cuota neta de comisión
        books[odds.bookmaker][odds.side] = net_price(odds.bookmaker, odds.price)
    return books


def _reference(key: tuple, rows: list, groups: dict) -> dict | None:
    """El 2Up no tiene consenso propio: su cuota justa es la del 1X2 del mismo partido, descargado a la vez.

    Cobra al menos lo mismo que el 1X2 (también paga si tu equipo va 2 goles arriba), así que su EV es un mínimo.
    """
    if key[1] != "h2h_2up":
        return None
    newest = max(odds.fetched_at for odds, _ in rows)
    ref = [row for row in groups.get((key[0], "h2h", None, None), []) if abs(newest - row[0].fetched_at) <= MAX_SKEW]
    return _books(ref)


def _market(key: tuple, rows: list, home: Team | None, away: Team | None, all_books: bool = False,
            reference: dict | None = None) -> dict:
    _, market, player_id, line = key
    player = player_id and {"id": player_id, "name": rows[0][1]}
    return {"market": market, "player": player, "line": line,
            **analyze_group(market, _books(rows), _labels(market, line, home, away), SPANISH_BOOKS, all_books, reference)}


def _market_sort(item: tuple) -> tuple:
    (_, market, player_id, line), rows = item
    order = MARKET_ORDER.index(market) if market in MARKET_ORDER else len(MARKET_ORDER)
    return player_id is not None, rows[0][1] or "", order, market, line or 0


def _upcoming_markets(session: Session, sport: str | None):
    cache = session.info.get("markets")  # candidates() lo activa: valor, surebets y picks leen las cuotas una vez
    if cache is None:
        return _read_upcoming_markets(session, sport)
    if None not in cache:
        cache[None] = list(_read_upcoming_markets(session, None))
    return [(g, m) for g, m in cache[None] if sport is None or g["sport"] == sport]


def _read_upcoming_markets(session: Session, sport: str | None):
    # valor y arbitraje solo antes del inicio: con el partido en juego las cuotas de cada casa van desfasadas
    not_started = _upcoming(sport).where(Game.start_time > datetime.now(UTC))
    games = {game.id: (game, home, away) for game, home, away in session.execute(not_started)}
    groups = _groups(_latest(session, Odds.game_id.in_(list(games))))
    for key, rows in groups.items():
        game, home, away = games[key[0]]
        newest = max(odds.fetched_at for odds, _ in rows)
        rows = [row for row in rows if newest - row[0].fetched_at <= MAX_SKEW]
        yield _game(game, home, away), _market(key, rows, home, away, reference=_reference(key, rows, groups))


def _best(side: dict | None) -> dict | None:
    return side and side["best"] and {"bookmaker": side["best"]["bookmaker"], "price": side["best"]["price"]}


@router.get("/games")
def list_games(session: SessionDep, sport: Sport | None = None, days: Annotated[int, Query(ge=1, le=30)] = 2):
    until = datetime.now(UTC) + timedelta(days=days)
    games = session.execute(_upcoming(sport).where(Game.start_time <= until)).all()
    rows = _latest(session, Odds.game_id.in_([game.id for game, _, _ in games]))
    counts = Counter(odds.game_id for odds, _ in rows)
    best = defaultdict(dict)
    for odds, _ in rows:
        current = best[odds.game_id].get(odds.side)
        if odds.market == "h2h" and odds.bookmaker in SPANISH_BOOKS and (current is None or odds.price > current["price"]):
            best[odds.game_id][odds.side] = {"bookmaker": odds.bookmaker, "price": odds.price}
    return [{**_game(game, home, away), "odds_count": counts[game.id], "best_h2h": best.get(game.id) or None}
            for game, home, away in games]


@router.get("/games/{game_id}/odds")
def game_odds(session: SessionDep, game_id: int, all_books: bool = False):
    """Por defecto solo las casas españolas; all_books=true añade las demás a prices como referencia."""
    row = session.execute(_games_query().where(Game.id == game_id)).first()
    if row is None:
        raise HTTPException(404, "Game not found")
    game, home, away = row
    rows = _latest(session, Odds.game_id == game_id)
    by_key = _groups(rows)
    groups = sorted(by_key.items(), key=_market_sort)
    from bet321.picks import team_streaks  # perezoso: picks importa este módulo

    g = _game(game, home, away)
    return {
        "game": g,
        "fetched_at": _iso(max(odds.fetched_at for odds, _ in rows)) if rows else None,
        "markets": [_market(key, group, home, away, all_books, _reference(key, group, by_key)) for key, group in groups],
        "streaks": team_streaks(session, g, _main_total(rows)),
    }


def _main_total(rows: list) -> float | None:
    """La línea de más/menos del partido más equilibrada en las casas (la "principal"), o None."""
    prices = defaultdict(lambda: defaultdict(list))
    for odds, _ in rows:
        # solo líneas ,5: las asiáticas (3,25, 2,75...) no se leen bien en "Más de X goles"
        if (odds.market == "totals" and odds.player_id is None and odds.line is not None and odds.line % 1 == 0.5
                and odds.side in ("over", "under")):
            prices[odds.line][odds.side].append(odds.price)
    both = [(abs(math.log(max(p["over"]) / max(p["under"]))), line) for line, p in prices.items() if p["over"] and p["under"]]
    return min(both)[1] if both else None


@router.get("/value-bets")
def value_bets(session: SessionDep, min_ev: float = 0.02, sport: Sport | None = None):
    bets = [
        {"game": game, "market": m["market"], "player": m["player"], "line": m["line"], "side": side["side"],
         "label": side["label"], "bookmaker": p["bookmaker"], "price": p["price"],
         "fair_price": side["fair_price"], "ev": p["ev"], "n_books": m["n_books"]}
        for game, m in _upcoming_markets(session, sport)
        for side in m["sides"]
        for p in side["prices"]
        if p["ev"] is not None and p["ev"] >= min_ev
    ]
    return sorted(bets, key=lambda b: -b["ev"])


@router.get("/arbitrage")
def list_arbitrage(session: SessionDep, sport: Sport | None = None):
    found = [
        {"game": game, "market": m["market"], "player": m["player"], "line": m["line"], **m["arbitrage"]}
        for game, m in _upcoming_markets(session, sport)
        if m["arbitrage"]
    ]
    return sorted(found, key=lambda a: -a["profit"])


@router.get("/players/{player_id}/props")
def player_props(session: SessionDep, player_id: int):
    player = _get_player(session, player_id)
    next_game = _next_game(session, player["team"] and player["team"]["id"])
    if next_game is None:
        return {"game_id": None, "props": []}
    prop_stats = FOOTBALL_PROP_STATS if player["sport"] == "football" else PROP_STATS
    rows = _latest(session, Odds.game_id == next_game["game_id"], Odds.player_id == player_id,
                   Odds.market.in_(list(prop_stats)))
    # varias líneas por mercado: la que tenga más casas; si empatan, la principal (cuota más cercana a 2),
    # no una alternativa como el hat-trick; después, la más reciente
    chosen = {}
    for key, group in _groups(rows).items():
        score = (len({odds.bookmaker for odds, _ in group}), -min(abs(odds.price - 2) for odds, _ in group),
                 max(odds.fetched_at for odds, _ in group))
        if key[1] not in chosen or score > chosen[key[1]][0]:
            chosen[key[1]] = (score, key, group)
    props = []
    for market, stat in prop_stats.items():
        if market not in chosen:
            continue
        m = _market(chosen[market][1], chosen[market][2], None, None)
        sides = {s["side"]: s for s in m["sides"]}
        over, under = sides.get("over"), sides.get("under")
        props.append({"stat": stat, "market": market, "line": m["line"], "n_books": m["n_books"],
                      "fair_prob_over": over and over["fair_prob"],
                      "best_over": _best(over), "best_under": _best(under)})
    return {"game_id": next_game["game_id"], "props": props}

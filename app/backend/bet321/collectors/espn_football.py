"""Fútbol (LaLiga y Champions) desde la API no oficial de ESPN: partidos, jugadores y stats por partido."""

import argparse
import logging
import re
import time
from datetime import UTC, date, datetime, timedelta

import httpx
from sqlalchemy import select

from bet321.collectors.odds import _utc
from bet321.db import Base, SessionLocal, engine
from bet321.models import Game, Odds, Player, PlayerGameStats, Team
from bet321.players_api import _fold

log = logging.getLogger(__name__)

BASE_URL = "https://site.api.espn.com/apis/site/v2/sports/soccer"
LEAGUES = {"laliga": "esp.1", "ucl": "uefa.champions"}
SEASON_START = date(2026, 8, 1)
STOPWORDS = {"cf", "fc", "club", "ca", "rc", "de"}
# clave ESPN -> clave del nombre de The Odds API, para los que no casan solos
ALIASES = {
    "athletic": "athletic bilbao",
    "bodo glimt": "bod glimt",  # _fold quita la "ø" de "Bodø"
    "deportivo": "deportivo la coruna",
    "racing santander": "real racing santander",
    "feyenoord rotterdam": "feyenoord",
    "internazionale": "inter milan",
    "lask linz": "lask",
    "slavia prague": "slavia praha",
    "slovan bratislava": "sk slovan bratislava",
    "sporting cp": "sporting lisbon",
}
STATS = {
    "goals": "totalGoals", "assists": "goalAssists", "shots": "totalShots", "sot": "shotsOnTarget",
    "fouls": "foulsCommitted", "fouls_drawn": "foulsSuffered", "yellow": "yellowCards", "red": "redCards",
    "saves": "saves", "offsides": "offsides",
}  # fmt: skip
EXTRA_TIME = {"STATUS_FINAL_AET", "STATUS_FINAL_PEN"}


def _get(league: str, path: str, **params) -> dict:
    r = httpx.get(f"{BASE_URL}/{LEAGUES[league]}/{path}", params=params, timeout=30)
    r.raise_for_status()
    time.sleep(1)  # API gratuita sin límite publicado: ~1 petición por segundo
    return r.json()


def team_key(name: str) -> str:
    key = " ".join(t for t in re.split(r"[^a-z0-9]+", _fold(name)) if t and t not in STOPWORDS)
    return ALIASES.get(key, key)


def parse_scoreboard(data: dict) -> list[dict]:
    games = []
    for ev in data.get("events", []):
        final = ev["status"]["type"].get("completed", False)
        sides = {c["homeAway"]: c for c in ev["competitions"][0]["competitors"]}
        g = {"espn_id": ev["id"], "start": _utc(ev["date"]), "final": final}
        for side, c in sides.items():
            g[side] = {"id": c["team"]["id"], "name": c["team"]["displayName"],
                       "short": c["team"].get("shortDisplayName", c["team"]["displayName"])}
            # en programados ESPN pone "0": solo vale el marcador de los terminados
            g[f"{side}_score"] = int(c["score"]) if final and c.get("score") not in (None, "") else None
        games.append(g)
    return games


def _minute(clock: str) -> int:
    base, added = re.match(r"(\d+)'(?:\+(\d+))?", clock).groups()
    return int(base) + int(added or 0)


def _minutes(p: dict, full: int) -> float | None:
    subs = sorted(_minute(x["clock"]["displayValue"]) for x in p.get("plays", []) if x.get("substitution"))
    if len(subs) != p.get("subbedIn", False) + p.get("subbedOut", False):
        return None  # falta algún cambio en el JSON: mejor sin dato que inventado
    start = subs[0] if p.get("subbedIn") else 0
    ends = [subs[-1]] if p.get("subbedOut") else []
    # roja en el campo (la del banquillo, tras ser cambiado, no cuenta: min() se queda con el cambio)
    ends += [m for x in p.get("plays", []) if x.get("redCard") and (m := _minute(x["clock"]["displayValue"])) >= start]
    end = min(ends, default=max(full, start))
    return float(max(end - start, 1))  # quien salió en el descuento jugó algo


def player_stat_rows(summary: dict) -> list[dict]:
    """Summary de ESPN -> una fila por jugador que jugó (titular o suplente que entró)."""
    status = summary["header"]["competitions"][0]["status"]["type"]["name"]
    full = 120 if status in EXTRA_TIME else 90
    rows = []
    for roster in summary.get("rosters", []):
        for p in roster.get("roster", []):
            if not (p.get("starter") or p.get("subbedIn")):
                continue
            raw = {s["name"]: s.get("value") or 0 for s in p.get("stats", [])}
            stats = {k: int(raw.get(v, 0)) for k, v in STATS.items()} | {"starter": bool(p.get("starter"))}
            pos = p.get("position") or {}
            rows.append({
                "espn_id": p["athlete"]["id"], "name": p["athlete"]["displayName"], "team_espn_id": roster["team"]["id"],
                "position": None if pos.get("abbreviation") == "SUB" else pos.get("displayName") or pos.get("abbreviation"),
                "minutes": _minutes(p, full), "stats": stats,
            })  # fmt: skip
    return rows


def lineup(summary: dict) -> dict[str, str] | None:
    """Summary de ESPN -> id ESPN del jugador -> "starter"/"bench"; None si aún no hay alineaciones (~1 h antes)."""
    rows = {p["athlete"]["id"]: "starter" if p.get("starter") else "bench"
            for r in summary.get("rosters", []) for p in r.get("roster", [])}  # fmt: skip
    return rows if "starter" in rows.values() else None


def game_lineup(s, game: Game) -> dict[int, str] | None:
    """Jugador de la base -> "starter"/"bench" en este partido; None sin alineaciones o sin id de ESPN."""
    if not (espn := game.external_ids.get("espn")) or game.league not in LEAGUES:
        return None
    if not (rows := lineup(_get(game.league, "summary", event=espn))):
        return None
    players = s.execute(select(Player.id, Player.external_ids)).all()
    return {pid: rows[ids["espn"]] for pid, ids in players if (ids or {}).get("espn") in rows}


def _team(s, t: dict, league: str) -> Team:
    teams = list(s.scalars(select(Team).where(Team.sport == "football")))
    team = next((x for x in teams if x.external_ids.get("espn") == t["id"]), None)
    team = team or next((x for x in teams if team_key(x.name) == team_key(t["name"])), None)
    if team is None:
        team = Team(sport="football", league=league, name=t["name"], short_name=t["short"], external_ids={})
        s.add(team)
    if team.external_ids.get("espn") != t["id"]:
        team.external_ids = team.external_ids | {"espn": t["id"]}  # dict nuevo: SQLAlchemy no ve cambios dentro del JSON
    s.flush()
    return team


def _game(s, g: dict, league: str, home: Team, away: Team) -> Game:
    by_espn = s.scalars(select(Game).where(Game.sport == "football")).all()
    game = next((x for x in by_espn if x.external_ids.get("espn") == g["espn_id"]), None)
    near = [
        x for x in s.scalars(select(Game).where(
            Game.sport == "football", Game.start_time.between(g["start"] - timedelta(hours=6), g["start"] + timedelta(hours=6)),
        )) if {x.home_team_id, x.away_team_id} == {home.id, away.id}
    ]  # fmt: skip
    odds_game = next((x for x in near if "oddsapi" in x.external_ids), None)
    if odds_game and game and game is not odds_game and set(game.external_ids) == {"espn"} and not _has_rows(s, game):
        # creado antes por ESPN y luego duplicado por The Odds API: se queda el de las cuotas
        s.delete(game)
        game = None
    game = game or odds_game or (near[0] if near else None)
    if game is None:
        game = Game(sport="football", league=league, start_time=g["start"], home_team_id=home.id, away_team_id=away.id,
                    status="scheduled", external_ids={})
        s.add(game)
    game.start_time, game.status = g["start"], "final" if g["final"] else "scheduled"
    game.home_score, game.away_score = (g["home_score"], g["away_score"]) if game.home_team_id == home.id else (g["away_score"], g["home_score"])
    if game.external_ids.get("espn") != g["espn_id"]:
        game.external_ids = game.external_ids | {"espn": g["espn_id"]}
    s.flush()
    return game


def _has_rows(s, game: Game) -> bool:
    return any(s.scalars(select(Odds.id).where(Odds.game_id == game.id).limit(1))) or _has_stats(s, game)


def _has_stats(s, game: Game) -> bool:
    return any(s.scalars(select(PlayerGameStats.id).where(PlayerGameStats.game_id == game.id).limit(1)))


def save_stats(s, game: Game, rows: list[dict], teams: dict[str, Team]) -> int:
    players = {p.external_ids["espn"]: p for p in s.scalars(select(Player)) if "espn" in (p.external_ids or {})}
    for r in rows:
        team = teams[r["team_espn_id"]]
        player = players.get(r["espn_id"])
        if player is None:
            player = players[r["espn_id"]] = Player(name=r["name"], team_id=team.id, position=r["position"], external_ids={"espn": r["espn_id"]})
            s.add(player)
            s.flush()
        last = s.scalar(
            select(Game.start_time).join(PlayerGameStats, PlayerGameStats.game_id == Game.id)
            .where(PlayerGameStats.player_id == player.id).order_by(Game.start_time.desc()).limit(1)
        )  # fmt: skip
        # SQLite devuelve fechas sin zona: se comparan en UTC
        if last is None or last.replace(tzinfo=UTC) <= game.start_time.replace(tzinfo=UTC):
            player.team_id = team.id
            player.position = r["position"] or player.position
        row = s.scalar(select(PlayerGameStats).where(PlayerGameStats.player_id == player.id, PlayerGameStats.game_id == game.id))
        if row is None:
            row = PlayerGameStats(player_id=player.id, game_id=game.id)
            s.add(row)
        row.team_id, row.minutes, row.stats = team.id, r["minutes"], r["stats"]
    s.flush()
    return len(rows)


def sync_day(league: str, day: date) -> dict:
    out = {"games": 0, "final": 0, "stats_games": 0, "stats_rows": 0}
    events = parse_scoreboard(_get(league, "scoreboard", dates=day.strftime("%Y%m%d")))
    with SessionLocal() as s:
        for g in events:
            home, away = _team(s, g["home"], league), _team(s, g["away"], league)
            game = _game(s, g, league, home, away)
            out["games"] += 1
            if g["final"]:
                out["final"] += 1
                if not _has_stats(s, game):
                    rows = player_stat_rows(_get(league, "summary", event=g["espn_id"]))
                    out["stats_rows"] += save_stats(s, game, rows, {home.external_ids["espn"]: home, away.external_ids["espn"]: away})
                    out["stats_games"] += 1
            s.commit()
    return out


def sync_range(start: date, end: date) -> dict:
    total = {"games": 0, "final": 0, "stats_games": 0, "stats_rows": 0}
    day = start
    while day <= end:
        for league in LEAGUES:
            try:
                for k, v in sync_day(league, day).items():
                    total[k] += v
            except httpx.HTTPError as e:
                log.warning("ESPN %s %s failed: %s", league, day, e)
        day += timedelta(days=1)
    log.info("ESPN football %s..%s: %s", start, end, total)
    return total


def sync_recent(days: int = 3) -> dict:
    today = datetime.now(UTC).date()
    return sync_range(today - timedelta(days=days), today + timedelta(days=7))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    parser = argparse.ArgumentParser()
    parser.add_argument("--backfill", action="store_true", help="temporada 2026-27 entera hasta hoy")
    args = parser.parse_args()
    Base.metadata.create_all(engine)
    print(sync_range(SEASON_START, datetime.now(UTC).date()) if args.backfill else sync_recent())

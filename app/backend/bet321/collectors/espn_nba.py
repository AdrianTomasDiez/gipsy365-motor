"""Resultados y estadísticas por jugador de la NBA desde ESPN.

NBA.com bloquea los servidores de la nube (GitHub, Cloudflare), así que en la nube se usa esto en vez de nba.py.
Los partidos y jugadores ya están en la base (los trajo nba.py); aquí se completan resultados y stats, y se crean
los que falten (partidos del calendario nuevo, jugadores nuevos).
"""

import logging
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from bet321.collectors.odds import _name_key
from bet321.db import SessionLocal
from bet321.models import Game, Player, PlayerGameStats, Team

log = logging.getLogger(__name__)

BASE = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
ABBR = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "UTAH": "UTA", "WSH": "WAS"}  # ESPN -> NBA.com
ESPN_ABBR = {ours: theirs for theirs, ours in ABBR.items()}
# clave de ESPN -> clave nuestra (las de nba.STAT_COLUMNS); "X-Y" son anotadas-intentadas
KEYS = {
    "points": ("pts",), "rebounds": ("reb",), "offensiveRebounds": ("oreb",), "defensiveRebounds": ("dreb",),
    "assists": ("ast",), "steals": ("stl",), "blocks": ("blk",), "turnovers": ("tov",), "fouls": ("pf",),
    "fieldGoalsMade-fieldGoalsAttempted": ("fgm", "fga"),
    "threePointFieldGoalsMade-threePointFieldGoalsAttempted": ("fg3m", "fg3a"),
    "freeThrowsMade-freeThrowsAttempted": ("ftm", "fta"),
}  # fmt: skip


SUFFIXES = (" jr", " sr", " ii", " iii", " iv")


def _key(name: str) -> str:
    """Nombre para emparejar: "Bobby Portis Jr." (NBA.com) == "Bobby Portis" (ESPN)."""
    k = _name_key(name)
    for suffix in SUFFIXES:
        if k.endswith(suffix):
            return k[: -len(suffix)].strip()
    return k


def _get(path: str, **params) -> dict:
    r = httpx.get(f"{BASE}/{path}", params=params, timeout=30)
    r.raise_for_status()
    return r.json()


def parse_box(summary: dict) -> list[dict]:
    """Jugadores que jugaron: equipo (abreviatura NBA.com), nombre, id de ESPN, minutos y stats como en nba.py."""
    out = []
    for team in summary.get("boxscore", {}).get("players", []):
        abbr = ABBR.get(team["team"]["abbreviation"], team["team"]["abbreviation"])
        for block in team["statistics"]:
            keys = block["keys"]
            for a in block["athletes"]:
                if a.get("didNotPlay") or not a.get("stats"):
                    continue
                raw = dict(zip(keys, a["stats"]))
                stats = {}
                for key, names in KEYS.items():
                    parts = str(raw.get(key, "0")).split("-")
                    for name, value in zip(names, parts):
                        stats[name] = int(value or 0)
                pm = raw.get("plusMinus")
                stats["plus_minus"] = None if pm in (None, "", "--") else int(pm)
                minutes = raw.get("minutes")
                out.append({"team": abbr, "name": a["athlete"]["displayName"], "espn": a["athlete"]["id"],
                            "minutes": float(minutes) if minutes not in (None, "", "--") else None,
                            "stats": stats})  # fmt: skip
    return out


def _game(s, teams: dict, event: dict) -> Game | None:
    c = event["competitions"][0]
    side = {t["homeAway"]: t for t in c["competitors"]}
    home, away = (teams.get(ABBR.get(side[k]["team"]["abbreviation"], side[k]["team"]["abbreviation"])) for k in ("home", "away"))
    if not home or not away:
        return None
    start = datetime.fromisoformat(event["date"].replace("Z", "+00:00"))
    game = s.scalar(select(Game).where(
        Game.sport == "nba", Game.home_team_id == home.id, Game.away_team_id == away.id,
        Game.start_time.between((start - timedelta(hours=12)).replace(tzinfo=None), (start + timedelta(hours=12)).replace(tzinfo=None)),
    ))  # fmt: skip
    if game is None:  # calendario nuevo que nba.py no trajo
        game = Game(sport="nba", league="nba", status="scheduled", start_time=start, home_team_id=home.id,
                    away_team_id=away.id, external_ids={})  # fmt: skip
        s.add(game)
    game.external_ids = (game.external_ids or {}) | {"espn": event["id"]}
    if event["status"]["type"]["completed"]:
        game.status = "final"
        game.home_score, game.away_score = int(side["home"]["score"]), int(side["away"]["score"])
    return game


def sync_recent(days: int = 3, ahead: int = 7) -> dict:
    """Resultados y stats de los últimos `days` días y calendario de los próximos `ahead` (fechas de EE. UU.)."""
    today = datetime.now(UTC).date()
    done = {"games": 0, "stats": 0, "new_players": 0}
    with SessionLocal() as s:
        teams = {t.short_name: t for t in s.scalars(select(Team).where(Team.sport == "nba"))}
        by_team = {}
        for p in s.scalars(select(Player).join(Team, Team.id == Player.team_id, isouter=True)):
            by_team.setdefault(_key(p.name), []).append(p)
        by_espn = {p.external_ids["espn"]: p for ps in by_team.values() for p in ps if (p.external_ids or {}).get("espn")}
        for offset in range(-days, ahead + 1):
            day = today + timedelta(days=offset)
            for event in _get("scoreboard", dates=day.strftime("%Y%m%d")).get("events", []):
                game = _game(s, teams, event)
                if game is None or not event["status"]["type"]["completed"]:
                    continue
                s.flush()
                done["games"] += 1
                existing = {st.player_id: st for st in s.scalars(select(PlayerGameStats).where(PlayerGameStats.game_id == game.id))}
                for row in parse_box(_get("summary", event=event["id"])):
                    team = teams.get(row["team"])
                    player = by_espn.get(row["espn"])
                    if player is None:  # el mismo nombre; si hay varios, el de su equipo
                        same = by_team.get(_key(row["name"]), [])
                        player = next((p for p in same if team and p.team_id == team.id), same[0] if same else None)
                    if player is None:
                        player = Player(name=row["name"], team_id=team.id if team else None, external_ids={})
                        s.add(player)
                        by_team.setdefault(_key(row["name"]), []).append(player)
                        done["new_players"] += 1
                    player.external_ids = (player.external_ids or {}) | {"espn": row["espn"]}
                    by_espn[row["espn"]] = player
                    s.flush()
                    st = existing.get(player.id)
                    if st is None:
                        st = existing[player.id] = PlayerGameStats(player_id=player.id, game_id=game.id)
                        s.add(st)
                    st.team_id = team.id if team else st.team_id
                    st.minutes, st.stats = row["minutes"], row["stats"]
                    done["stats"] += 1
        s.commit()
    log.info("ESPN NBA: %s", done)
    return done


def sync_rosters() -> dict:
    """El equipo de cada jugador, de las plantillas de ESPN (30 peticiones, ~7 s). Con el equipo viejo de un traspasado, los picks
    miran un rival y unas bajas que no son."""
    seen, moved = 0, []
    with SessionLocal() as s:
        teams = list(s.scalars(select(Team).where(Team.sport == "nba")))
        names = {t.id: t.short_name for t in teams}
        players = list(s.scalars(select(Player).join(Team, Team.id == Player.team_id).where(Team.sport == "nba")))
        by_espn = {e: p for p in players if (e := (p.external_ids or {}).get("espn"))}
        by_name = {_key(p.name): p for p in players if not (p.external_ids or {}).get("espn")}
        for team in teams:
            try:
                people = _get(f"teams/{ESPN_ABBR.get(team.short_name, team.short_name)}/roster")["athletes"]
            except Exception:  # los demás equipos se miran igual
                log.exception("ESPN roster failed: %s", team.short_name)
                continue
            for a in people:
                if not (player := by_espn.get(a["id"]) or by_name.get(_key(a["displayName"]))):
                    continue  # sin partidos todavía: lo crea sync_recent cuando juegue
                seen += 1
                if player.team_id != team.id:
                    moved.append(f"{player.name}: {names[player.team_id]} -> {team.short_name}")
                    player.team_id = team.id
        s.commit()
    log.info("ESPN rosters: %d players, moved: %s", seen, moved)
    return {"players": seen, "moved": moved}

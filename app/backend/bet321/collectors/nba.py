import time
from datetime import UTC, date, datetime

from nba_api.stats.endpoints import leaguegamelog, playerindex, scheduleleaguev2
from nba_api.stats.static import teams as static_teams
from sqlalchemy import func, select

from bet321.db import Base, SessionLocal, engine
from bet321.models import Game, Player, PlayerGameStats, Team

STAT_COLUMNS = {
    "pts": "PTS", "reb": "REB", "oreb": "OREB", "dreb": "DREB", "ast": "AST",
    "stl": "STL", "blk": "BLK", "tov": "TOV", "pf": "PF", "fgm": "FGM", "fga": "FGA",
    "fg3m": "FG3M", "fg3a": "FG3A", "ftm": "FTM", "fta": "FTA",
}  # fmt: skip


def season_for(d: date) -> str:
    start = d.year if d.month >= 10 else d.year - 1
    return f"{start}-{(start + 1) % 100:02d}"


def parse_matchup(matchup: str) -> tuple[bool, str]:
    """"PHI vs. BOS" -> (True, "BOS"): PHI juega en casa; "PHI @ BOS" -> (False, "BOS")."""
    if " vs. " in matchup:
        return True, matchup.split(" vs. ")[1]
    return False, matchup.split(" @ ")[1]


def stats_from_row(row: dict) -> dict:
    stats = {key: int(row[col] or 0) for key, col in STAT_COLUMNS.items()}
    stats["plus_minus"] = None if row["PLUS_MINUS"] is None else int(row["PLUS_MINUS"])
    return stats


def _fetch(endpoint, data_set: str, **params) -> list[dict]:
    time.sleep(1)  # stats.nba.com bloquea ráfagas de peticiones
    ds = getattr(endpoint(**params, timeout=30), data_set).get_dict()
    return [dict(zip(ds["headers"], row)) for row in ds["data"]]


def _by_nba_id(session, model) -> dict:
    return {r.external_ids["nba"]: r for r in session.scalars(select(model)) if "nba" in r.external_ids}


def _upsert(session, existing: dict, model, nba_id, **fields):
    row = existing.get(nba_id)
    if row is None:
        row = existing[nba_id] = model(external_ids={"nba": nba_id})
        session.add(row)
    for name, value in fields.items():
        setattr(row, name, value)
    return row


def sync_season(season: str) -> None:
    """Equipos, jugadores, partidos (jugados y calendario pendiente) y stats por jugador de una temporada."""
    # shortcut: solo temporada regular, añadir playoffs cuando haga falta el H2H de playoffs
    log_params = {"season": season, "season_type_all_star": "Regular Season"}
    with SessionLocal() as s:
        teams = _by_nba_id(s, Team)
        for t in static_teams.get_teams():
            _upsert(s, teams, Team, t["id"], sport="nba", league="nba", name=t["full_name"], short_name=t["abbreviation"])
        s.flush()

        # el equipo del jugador queda el de la última temporada sincronizada: sincronizar la actual la última
        players = _by_nba_id(s, Player)
        for r in _fetch(playerindex.PlayerIndex, "player_index", season=season):
            team = teams.get(r["TEAM_ID"])
            _upsert(
                s, players, Player, r["PERSON_ID"],
                name=f"{r['PLAYER_FIRST_NAME']} {r['PLAYER_LAST_NAME']}".strip(),
                position=r["POSITION"] or None,
                team_id=team.id if team else None,
            )  # fmt: skip

        games = _by_nba_id(s, Game)
        start_times = {}
        for g in _fetch(scheduleleaguev2.ScheduleLeagueV2, "season_games", season=season):
            home, away = teams.get(g["homeTeam_teamId"]), teams.get(g["awayTeam_teamId"])
            # 002 = temporada regular; fuera pretemporada, All-Star y cruces de Copa aún sin equipos
            if not g["gameId"].startswith("002") or not home or not away:
                continue
            start_times[g["gameId"]] = datetime.fromisoformat(g["gameDateTimeUTC"])
            _upsert(
                s, games, Game, g["gameId"], sport="nba", league="nba", status="scheduled",
                start_time=start_times[g["gameId"]], home_team_id=home.id, away_team_id=away.id,
                home_score=None, away_score=None,
            )  # fmt: skip
        for r in _fetch(leaguegamelog.LeagueGameLog, "league_game_log", player_or_team_abbreviation="T", **log_params):
            if r["GAME_ID"] in start_times:  # manda el calendario: en sede neutral ambos MATCHUP pueden salir con "@"
                is_home = games[r["GAME_ID"]].home_team_id == teams[r["TEAM_ID"]].id
            else:
                is_home = parse_matchup(r["MATCHUP"])[0]
            side = "home" if is_home else "away"
            start = start_times.get(r["GAME_ID"]) or datetime.fromisoformat(r["GAME_DATE"]).replace(tzinfo=UTC)
            _upsert(
                s, games, Game, r["GAME_ID"], sport="nba", league="nba", status="final", start_time=start,
                **{f"{side}_team_id": teams[r["TEAM_ID"]].id, f"{side}_score": r["PTS"]},
            )  # fmt: skip

        rows = _fetch(leaguegamelog.LeagueGameLog, "league_game_log", player_or_team_abbreviation="P", **log_params)
        for r in rows:  # jugadores que no salen en PlayerIndex (cortados, traspasados fuera de la liga...)
            if r["PLAYER_ID"] not in players:
                _upsert(s, players, Player, r["PLAYER_ID"], name=r["PLAYER_NAME"], team_id=teams[r["TEAM_ID"]].id)
        s.flush()

        season_game_ids = [games[r["GAME_ID"]].id for r in rows]
        existing = {
            (st.player_id, st.game_id): st
            for st in s.scalars(select(PlayerGameStats).where(PlayerGameStats.game_id.in_(set(season_game_ids))))
        }
        for r in rows:
            key = (players[r["PLAYER_ID"]].id, games[r["GAME_ID"]].id)
            st = existing.get(key)
            if st is None:
                st = existing[key] = PlayerGameStats(player_id=key[0], game_id=key[1])
                s.add(st)
            st.team_id = teams[r["TEAM_ID"]].id
            st.minutes = None if r["MIN"] is None else float(r["MIN"])
            st.stats = stats_from_row(r)
        s.commit()


def sync_current() -> None:
    sync_season(season_for(date.today()))


if __name__ == "__main__":
    Base.metadata.create_all(engine)
    started = time.perf_counter()
    current = season_for(date.today())
    sync_season(season_for(date(int(current[:4]), 1, 1)))  # 1 de enero del año de inicio = temporada anterior
    sync_season(current)
    with SessionLocal() as s:
        for model in (Team, Player, Game, PlayerGameStats):
            print(model.__tablename__, s.scalar(select(func.count()).select_from(model)))
    print(f"{time.perf_counter() - started:.1f}s")

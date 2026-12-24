from datetime import UTC, datetime

from fastapi import APIRouter
from sqlalchemy import func, select

from bet321.collectors.espn import status_es
from bet321.models import Game, Injury, Player, PlayerGameStats, Team
from bet321.odds_api import _iso, _team
from bet321.players_api import SessionDep, _season

router = APIRouter(prefix="/api")


@router.get("/injuries")
def list_injuries(session: SessionDep, sport: str = "nba"):
    query = (
        select(Injury, Player, Team)
        .join(Player, Player.id == Injury.player_id)
        .outerjoin(Team, Team.id == Injury.team_id)
        .where(Injury.sport == sport)
        .order_by(Team.name, Player.name)
    )
    # lo que pierde su equipo: minutos y puntos de media esta temporada (null si no ha jugado)
    since = datetime(int(_season(sport, datetime.now(UTC).date())[:4]), 7, 1)
    usual = {pid: (mins, pts) for pid, mins, pts in session.execute(
        select(PlayerGameStats.player_id, func.avg(PlayerGameStats.minutes), func.avg(PlayerGameStats.stats["pts"].as_float()))
        .join(Game, Game.id == PlayerGameStats.game_id)
        .where(PlayerGameStats.player_id.in_(select(Injury.player_id).where(Injury.sport == sport)),
               PlayerGameStats.minutes > 0, Game.start_time >= since)
        .group_by(PlayerGameStats.player_id))}  # fmt: skip
    return [{"player": {"id": player.id, "name": player.name}, "team": team and _team(team),
             "status": inj.status, "status_es": status_es(inj.status), "comment": inj.comment,
             "reported_at": _iso(inj.reported_at),
             **dict(zip(("minutes", "points"), (x and round(x, 1) for x in usual.get(player.id, (None, None)))))}
            for inj, player, team in session.execute(query)]

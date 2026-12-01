from fastapi import APIRouter
from sqlalchemy import select

from bet321.collectors.espn import status_es
from bet321.models import Injury, Player, Team
from bet321.odds_api import _iso, _team
from bet321.players_api import SessionDep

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
    return [{"player": {"id": player.id, "name": player.name}, "team": team and _team(team),
             "status": inj.status, "status_es": status_es(inj.status), "comment": inj.comment,
             "reported_at": _iso(inj.reported_at)}
            for inj, player, team in session.execute(query)]

from typing import Annotated, Literal

from fastapi import APIRouter, Query
from sqlalchemy import select

from bet321.models import News, Player, Team
from bet321.odds_api import _iso, _team
from bet321.players_api import SessionDep

router = APIRouter(prefix="/api")


@router.get("/news")
def list_news(
    session: SessionDep,
    sport: Literal["nba", "football"] | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
):
    # las de la ESPN en inglés dejaron de recogerse el 20/12/2026; las guardadas no se enseñan
    query = select(News).where(News.source != "espn").order_by(News.published_at.desc(), News.id.desc()).limit(limit)
    news = session.scalars(query.where(News.sport == sport) if sport else query).all()
    player_ids = {i for n in news for i in n.entities.get("players", [])}
    team_ids = {i for n in news for i in n.entities.get("teams", [])}
    players = {p.id: p for p in session.scalars(select(Player).where(Player.id.in_(player_ids)))}
    teams = {t.id: t for t in session.scalars(select(Team).where(Team.id.in_(team_ids)))}
    return [
        {"id": n.id, "source": n.source, "title": n.title, "url": n.url, "published_at": _iso(n.published_at),
         "kind": n.kind, "sport": n.sport,
         "players": [{"id": i, "name": players[i].name} for i in n.entities.get("players", []) if i in players],
         "teams": [_team(teams[i]) for i in n.entities.get("teams", []) if i in teams]}
        for n in news
    ]

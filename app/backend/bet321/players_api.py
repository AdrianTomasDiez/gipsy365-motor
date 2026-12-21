import unicodedata
from datetime import UTC, date, datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import case, or_, select
from sqlalchemy.orm import Session, aliased

from bet321.collectors.nba import season_for
from bet321.db import get_session
from bet321.models import Game, Player, PlayerGameStats, Team

router = APIRouter(prefix="/api/players")
SessionDep = Annotated[Session, Depends(get_session)]


def _fold(text: str) -> str:
    return unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()


def _player_query():
    return select(Player, Team).outerjoin(Team, Player.team_id == Team.id)


def _player_dict(player: Player, team: Team | None) -> dict:
    return {
        "id": player.id,
        "name": player.name,
        "position": player.position,
        "team": team and {"id": team.id, "name": team.name, "short_name": team.short_name},
        "sport": team.sport if team else "nba",
    }


def _season(sport: str, d: date) -> str:
    if sport == "nba":
        return season_for(d)
    start = d.year if d.month >= 8 else d.year - 1  # fútbol: agosto a junio
    return f"{start}-{(start + 1) % 100:02d}"


def _get_player(session: Session, player_id: int) -> dict:
    row = session.execute(_player_query().where(Player.id == player_id)).first()
    if row is None:
        raise HTTPException(404, "Player not found")
    return _player_dict(*row)


@router.get("")
def list_players(
    session: SessionDep,
    search: str = "",
    sport: str | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
):
    # shortcut: filtra en Python para ignorar tildes ("doncic" → "Dončić"); vale para ~700 jugadores, pasar a columna normalizada si crece
    needle = _fold(search)
    rows = session.execute(_player_query().order_by(Player.name))
    players = (_player_dict(*row) for row in rows if needle in _fold(row[0].name))
    return [p for p in players if sport is None or p["sport"] == sport][:limit]


@router.get("/{player_id}")
def get_player(session: SessionDep, player_id: int):
    return _get_player(session, player_id)


@router.get("/{player_id}/games")
def player_games(
    session: SessionDep, player_id: int, limit: Annotated[int, Query(ge=1, le=200)] = 20
):
    player = _get_player(session, player_id)
    team_id = player["team"] and player["team"]["id"]
    is_home = PlayerGameStats.team_id == Game.home_team_id
    opponent = aliased(Team)
    query = (
        select(PlayerGameStats, Game, opponent)
        .join(Game, PlayerGameStats.game_id == Game.id)
        .join(opponent, opponent.id == case((is_home, Game.away_team_id), else_=Game.home_team_id))
        .where(PlayerGameStats.player_id == player_id)
        .order_by(Game.start_time.desc())
        .limit(limit)
    )
    if player["sport"] == "nba":  # ESPN deja a veces una fila a cero de quien no jugó: contaba como un "menos de" acertado
        query = query.where(PlayerGameStats.minutes > 0)
    games = []
    for stats, game, opp in session.execute(query):
        home = stats.team_id == game.home_team_id
        games.append(
            {
                "game_id": game.id,
                # SQLite pierde la zona horaria al guardar; el colector escribe siempre UTC
                "date": game.start_time.replace(tzinfo=UTC).isoformat(),
                "season": _season(game.sport, game.start_time.date()),
                "home": home,
                "opponent": {"id": opp.id, "short_name": opp.short_name},
                "team_score": game.home_score if home else game.away_score,
                "opponent_score": game.away_score if home else game.home_score,
                "minutes": stats.minutes,
                "stats": stats.stats,
            }
        )
    return {"player": player, "games": games, "next_game": _next_game(session, team_id)}


def _next_game(session: Session, team_id: int | None) -> dict | None:
    if team_id is None:
        return None
    is_home = Game.home_team_id == team_id
    opponent = aliased(Team)
    row = session.execute(
        select(Game, opponent)
        .join(opponent, opponent.id == case((is_home, Game.away_team_id), else_=Game.home_team_id))
        .where(Game.status == "scheduled", Game.start_time >= datetime.now(UTC))
        .where(or_(is_home, Game.away_team_id == team_id))
        .order_by(Game.start_time)
        .limit(1)
    ).first()
    if row is None:
        return None
    game, opp = row
    return {
        "game_id": game.id,
        "date": game.start_time.replace(tzinfo=UTC).isoformat(),
        "home": game.home_team_id == team_id,
        "opponent": {"id": opp.id, "short_name": opp.short_name},
    }

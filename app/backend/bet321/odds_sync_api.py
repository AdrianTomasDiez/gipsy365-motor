import hmac
import os
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy.orm import Session

from bet321.collectors import odds
from bet321.db import get_session
from bet321.models import Game
from bet321.notify.alerts import safe_send_alerts

router = APIRouter(prefix="/api")


@router.post("/games/{game_id}/props/refresh")
def refresh_props(
    game_id: int,
    request: Request,
    session: Annotated[Session, Depends(get_session)],
    tasks: BackgroundTasks,
):
    admin_token = os.environ.get("ADMIN_TOKEN")
    if admin_token:
        if not hmac.compare_digest(request.headers.get("X-Admin-Token", ""), admin_token):
            raise HTTPException(401, "Invalid admin token")
    elif not request.client or request.client.host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(403, "Forbidden")
    game = session.get(Game, game_id)
    if game is None:
        raise HTTPException(404, "Game not found")
    if game.sport != "nba" or "oddsapi" not in game.external_ids:
        raise HTTPException(400, "Game is not an NBA game linked to The Odds API")
    if not os.environ.get("ODDS_API_KEY"):
        raise HTTPException(503, "ODDS_API_KEY is not set")
    try:
        result = odds.fetch_event_props(game_id)
    except RuntimeError as e:  # p. ej. 404 de The Odds API si el partido ya empezó
        raise HTTPException(502, "Error al refrescar cuotas del proveedor") from e
    tasks.add_task(safe_send_alerts)  # tras la respuesta: el envío a Discord no la retrasa
    return result

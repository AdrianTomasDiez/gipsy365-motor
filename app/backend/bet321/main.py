import logging
import os
import threading
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import APIRouter, Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.orm import Session

from bet321 import board_api, injuries_api, models, news_api, odds_api, odds_sync_api, players_api  # noqa: F401  models registra las tablas en Base.metadata
from bet321.db import Base, add_missing_columns, engine, get_session
from bet321.scheduler import start_scheduler


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # shortcut: create_all sin migraciones, pasar a Alembic cuando cambie el esquema con datos reales
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")  # logs de bet321 en la consola
    Base.metadata.create_all(engine)
    add_missing_columns()
    # desde el 01/12 todo lo hace la nube: aquí las tareas mandarían a Discord dos veces (solo con GIPSY_LOCAL_JOBS=1)
    scheduler = start_scheduler() if os.environ.get("GIPSY_LOCAL_JOBS") == "1" else None
    threading.Thread(target=board_api.warm_forever, daemon=True).start()  # la primera visita no espera ~8 s
    yield
    if scheduler:
        scheduler.shutdown()


router = APIRouter(prefix="/api")


@router.get("/health")
def health(session: Annotated[Session, Depends(get_session)]):
    session.execute(text("SELECT 1"))
    return {"status": "ok", "db": True}


app = FastAPI(title="Gipsy365", lifespan=lifespan)
app.include_router(router)
app.include_router(players_api.router)
app.include_router(odds_api.router)
app.include_router(odds_sync_api.router)
app.include_router(injuries_api.router)
app.include_router(news_api.router)
app.include_router(board_api.router)

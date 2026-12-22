import json
import os
import tempfile

# el engine se crea al importar bet321.db, así que la URL va antes de cualquier import de bet321
os.environ["DATABASE_URL"] = f"sqlite:///{tempfile.mkdtemp()}/test.db".replace("\\", "/")
# personas de prueba (las de verdad van en el secreto GIPSY_BETTORS)
os.environ["GIPSY_BETTORS"] = json.dumps({"111": {"name": "dueño", "channel": "BALANCE", "bank": 100.0},
                                          "222": {"name": "amigo", "channel": "BALANCE_VICNK0", "bank": None}})

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from bet321 import board_api, main, odds_api, players_api  # noqa: E402
from bet321.db import Base, SessionLocal, engine  # noqa: E402

Base.metadata.create_all(engine)

# shortcut: app propia con ambos routers hasta que main.py incluya players_api; luego usar main.app
app = FastAPI()
app.include_router(main.router)
app.include_router(players_api.router)
app.include_router(odds_api.router)
app.include_router(board_api.router)


@pytest.fixture(autouse=True)
def _no_discord_bot(monkeypatch):
    # el .env real se carga al importar bet321: el bot nunca debe llamar a Discord desde los tests
    from bet321.notify import discord

    monkeypatch.setattr(discord, "_bot", lambda *a, **k: None)
    # ni webhooks, Worker ni Telegram reales: un envío que se escape no tiene adónde ir
    for key in [k for k in os.environ if k.startswith(("DISCORD_WEBHOOK_", "WORKER_", "TELEGRAM_", "WHOP_", "BUFFER_", "GEMINI_"))]:
        monkeypatch.delenv(key)


@pytest.fixture(autouse=True)
def _bank_100(monkeypatch):
    # las cuentas de los tests están hechas con una banca de 100 € (la real del usuario puede ser otra)
    from bet321 import tracking

    monkeypatch.setattr(tracking, "START_BANK", 100.0)
    monkeypatch.setitem(tracking.BETTORS[tracking.OWNER], "bank", 100.0)


@pytest.fixture(autouse=True)
def _value_alerts_on(monkeypatch):
    # los avisos de value están apagados desde el 13/12/2026 y los de surebets desde el 22/12, pero su código se sigue probando por si se vuelven a encender
    from bet321.notify import alerts

    monkeypatch.setattr(alerts, "VALUE_ALERTS", True)
    monkeypatch.setattr(alerts, "SUREBET_ALERTS", True)


@pytest.fixture(autouse=True)
def _clean_db():
    yield
    with engine.begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            conn.execute(table.delete())


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture
def session():
    with SessionLocal() as s:
        yield s

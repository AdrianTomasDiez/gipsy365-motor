from sqlalchemy import inspect

from bet321.db import engine

TABLES = {"teams", "players", "games", "player_game_stats", "odds", "news", "alerts_sent"}


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "db": True}


def test_tables_exist():
    assert TABLES <= set(inspect(engine).get_table_names())

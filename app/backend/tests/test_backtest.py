from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from bet321 import picks
from bet321.backtest import _defense_before, _player_history_before, run_backtest
from bet321.db import Base
from bet321.models import Game, Odds, Player, PlayerGameStats, Team


@pytest.fixture
def mem_session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def test_walk_forward_excludes_future_games_and_computes_strict_clv(mem_session, monkeypatch):
    monkeypatch.setattr("bet321.backtest.is_pick", picks.is_projected)  # aquí se prueba que no mira al futuro, no la regla
    t1 = Team(id=1, sport="nba", league="nba", name="Home", short_name="HOM", external_ids={})
    t2 = Team(id=2, sport="nba", league="nba", name="Away", short_name="AWY", external_ids={})
    p1 = Player(id=1, team_id=1, name="Jalen Brunson", position="G", external_ids={})
    mem_session.add_all([t1, t2, p1])
    mem_session.flush()

    base = datetime(2026, 11, 1, 20, 0, tzinfo=UTC)
    # 10 partidos previos donde siempre anota 25 pts (supera 20.5 en 10/10, pero ajustamos 2 de los últimos 5 para 4/5)
    # Orden cronológico: días 0..9 -> L5 son días 5..9: queremos 4/5 y >= 14/20 -> 9 de 10 con 25 y el día 7 con 10
    for i in range(10):
        st = base + timedelta(days=i)
        g = Game(id=i + 1, sport="nba", league="nba", start_time=st, home_team_id=1, away_team_id=2,
                 status="final", home_score=110, away_score=105, external_ids={})
        pts = 10 if i == 7 else 25
        mem_session.add(g)
        mem_session.add(PlayerGameStats(player_id=1, game_id=g.id, team_id=1, minutes=34.0, stats={"pts": pts}))

    # Partido objetivo (día 10)
    target_start = base + timedelta(days=10)
    target_g = Game(id=11, sport="nba", league="nba", start_time=target_start, home_team_id=1, away_team_id=2,
                    status="final", home_score=115, away_score=110, external_ids={})
    mem_session.add(target_g)
    mem_session.add(PlayerGameStats(player_id=1, game_id=11, team_id=1, minutes=35.0, stats={"pts": 26}))

    # Partido FUTURO (día 12) con 99 pts que NO debe contaminar el pasado
    fut_start = base + timedelta(days=12)
    fut_g = Game(id=12, sport="nba", league="nba", start_time=fut_start, home_team_id=1, away_team_id=2,
                 status="final", home_score=130, away_score=120, external_ids={})
    mem_session.add(fut_g)
    mem_session.add(PlayerGameStats(player_id=1, game_id=12, team_id=1, minutes=40.0, stats={"pts": 99}))

    # Cuotas en día 10: apertura 3h antes (2 casas españolas + Pinnacle), cierre 15m antes
    t_open = target_start - timedelta(hours=3)
    t_close = target_start - timedelta(minutes=15)
    for bk, over, under in (("Winamax", 1.90, 1.85), ("Kirolbet", 1.88, 1.88), ("Pinnacle", 1.72, 2.12)):
        mem_session.add(Odds(game_id=11, market="player_points", player_id=1, line=20.5, side="over",
                             bookmaker=bk, price=over, fetched_at=t_open))
        mem_session.add(Odds(game_id=11, market="player_points", player_id=1, line=20.5, side="under",
                             bookmaker=bk, price=under, fetched_at=t_open))
    mem_session.add(Odds(game_id=11, market="player_points", player_id=1, line=20.5, side="over",
                         bookmaker="Pinnacle", price=1.75, fetched_at=t_close))
    mem_session.add(Odds(game_id=11, market="player_points", player_id=1, line=20.5, side="under",
                         bookmaker="Pinnacle", price=2.10, fetched_at=t_close))
    mem_session.commit()

    # Comprobar que _player_history_before y _defense_before ignoran el partido futuro de 99 pts
    all_stats = mem_session.query(Game, PlayerGameStats).join(PlayerGameStats, PlayerGameStats.game_id == Game.id).all()
    hist = _player_history_before(all_stats, {1: t1, 2: t2}, 1, target_start.replace(tzinfo=None))
    assert len(hist) == 10 and all(h["stats"]["pts"] != 99 for h in hist)
    allowed = _defense_before(all_stats, target_start.replace(tzinfo=None), "pts", "2026-27")
    assert allowed[2] < 30

    res = run_backtest(mem_session, days=5)
    assert res["n_picks"] == 1
    assert res["wins"] == 1
    assert res["units"] == pytest.approx(0.90)
    assert res["avg_clv"] is not None and res["avg_clv"] > 0
    assert res["brier_score"] is not None and res["brier_score"] < 0.25

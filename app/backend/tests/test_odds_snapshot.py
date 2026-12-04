from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from bet321.collectors.odds import store_odds_snapshot
from bet321.models import Game, Odds, Team
from bet321.odds_api import _latest


def test_store_odds_snapshot_deduplicates_unchanged_and_drops_removed_lines(session):
    t1 = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)
    t2 = t1 + timedelta(minutes=15)
    t3 = t2 + timedelta(minutes=15)
    home = Team(sport="nba", league="nba", name="Miami Heat", short_name="MIA", external_ids={})
    away = Team(sport="nba", league="nba", name="Washington Wizards", short_name="WAS", external_ids={})
    session.add_all([home, away])
    session.flush()
    game = Game(sport="nba", league="nba", status="scheduled", start_time=t3 + timedelta(hours=3), home_team_id=home.id, away_team_id=away.id, external_ids={})
    session.add(game)
    session.flush()

    row_a = {"bookmaker": "Paf", "market": "totals", "line": 220.5, "side": "over", "price": 1.90, "ref": "1:1:220500"}
    row_b = {"bookmaker": "Paf", "market": "totals", "line": 220.5, "side": "under", "price": 1.90, "ref": "1:2:220500"}

    # 1. Primera descarga: inserta 2 filas
    ins, bump = store_odds_snapshot(session, t1, [(game.id, dict(row_a)), (game.id, dict(row_b))])
    session.commit()
    assert (ins, bump) == (2, 0)
    assert session.scalar(select(func.count(Odds.id))) == 2

    # 2. Segunda descarga: row_a igual, row_b cambia a 1.85 -> 1 bump + 1 insert = 3 filas totales
    row_b2 = {**row_b, "price": 1.85}
    ins, bump = store_odds_snapshot(session, t2, [(game.id, dict(row_a)), (game.id, dict(row_b2))])
    session.commit()
    assert (ins, bump) == (1, 1)
    assert session.scalar(select(func.count(Odds.id))) == 3
    latest_prices = {o.side: o.price for o, _ in _latest(session, Odds.game_id == game.id)}
    assert latest_prices == {"over": 1.90, "under": 1.85}

    # 3. Tercera descarga: Paf retira row_b -> solo row_a se actualiza a t3 y _latest deja de ver row_b
    ins, bump = store_odds_snapshot(session, t3, [(game.id, dict(row_a))])
    session.commit()
    assert (ins, bump) == (0, 1)
    latest_prices = {o.side: o.price for o, _ in _latest(session, Odds.game_id == game.id)}
    assert latest_prices == {"over": 1.90}

"""Mejoras del 03/12: Pinnacle como cuota justa, casas de cada minuto, mercados en pausa, cuotas viejas, unidades
según el CLV y la página de salud."""

from datetime import UTC, datetime, timedelta

from bet321 import picks, tracking
from bet321.analysis.value import analyze_group
from bet321.models import Odds
from bet321.notify import alerts
from tests.test_tracking import _log, _setup


def test_sharp_prob_comes_from_pinnacle_without_margin():
    books = {"Pinnacle": {"over": 1.95, "under": 1.95}, "Bet365": {"over": 2.10, "under": 1.70}}
    sides = {s["side"]: s for s in analyze_group("player_points", books, {"over": "o", "under": "u"})["sides"]}
    assert abs(sides["over"]["sharp_prob"] - 0.5) < 1e-6
    assert analyze_group("player_points", {"Bet365": {"over": 2.1, "under": 1.7}}, {"over": "o", "under": "u"})["sides"][0]["sharp_prob"] is None


def test_beats_sharp_and_paused_markets():
    assert picks.beats_sharp(2.10, 0.5) and not picks.beats_sharp(1.90, 0.52) and not picks.beats_sharp(1.5, None)
    assert not picks.beats_sharp(2.0, 0.51) and picks.beats_sharp(2.0, 0.52)  # +2 % no llega; +4 % sí
    assert "player_steals" in picks.PAUSED_MARKETS and picks.min_ev("LeoVegas") < picks.min_ev("Winamax")


def test_prefer_fresh_book_if_it_pays_almost_the_same():
    side = {"best": {"bookmaker": "Bet365", "price": 2.00},
            "prices": [{"bookmaker": "Bet365", "price": 2.00}, {"bookmaker": "Winamax", "price": 1.95}]}
    assert picks.prefer_fresh(side)["best"]["bookmaker"] == "Winamax"
    side["prices"][1]["price"] = 1.90  # menos del 97 %: manda la mejor
    assert picks.prefer_fresh(side)["best"]["bookmaker"] == "Bet365"


def test_stale_bwin_and_betway_are_not_sent(session):
    _setup(session)
    now = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    session.add(Odds(game_id=1, market="player_points", bookmaker="bwin", side="over", price=2.0,
                     fetched_at=now - timedelta(minutes=30)))
    session.add(Odds(game_id=1, market="player_points", bookmaker="Betway", side="over", price=2.0,
                     fetched_at=now - timedelta(minutes=5)))
    session.commit()
    found = {"PICKS_NBA": [("a", 0.1, {"bookmaker": "bwin"}), ("b", 0.1, {"bookmaker": "Betway"}),
                           ("c", 0.1, {"bookmaker": "Winamax"})]}
    assert alerts._stale(session, found, now) == {"a"}


def test_stale_bet365_pick_waits_but_value_alert_does_not(session):
    # un pick de Bet365 que no se pudo reconfirmar no sale con la cuota vieja; el aviso de value lo filtra MoviOdds
    _setup(session)
    now = datetime(2026, 12, 3, 20, 0, tzinfo=UTC)
    session.add(Odds(game_id=1, market="player_points", bookmaker="Bet365", side="over", price=2.0,
                     fetched_at=now - timedelta(hours=3)))
    session.commit()
    found = {"PICKS_NBA": [("p", 0.1, {"bookmaker": "Bet365"})], "NBA_VALUE": [("v", 0.1, {"bookmaker": "Bet365"})]}
    assert alerts._stale(session, found, now) == {"p"}
    assert alerts._stale(session, found, now - timedelta(hours=2, minutes=55)) == set()  # recién bajada: sale


def test_units_capped_and_halved_with_negative_clv(session, monkeypatch):
    _setup(session)
    pick = {"prob": 0.80, "market_prob": 0.52, "price": 1.92, "market": "player_points", "bookmaker": "Bet365"}
    assert tracking.pick_units(session, pick) == tracking.FLAT_UNITS  # 07/12: stake fijo hasta fiarnos
    monkeypatch.setattr(tracking, "FLAT_UNITS", None)
    assert tracking.pick_units(session, pick) == tracking.CAP_UNITS  # Kelly diría 3 u: tope de 1,5 u
    for i in range(tracking.CLV_MIN_N):
        _log(session, key=f"k{i}", market="player_points", bookmaker="Bet365", clv=-0.05, result="loss")
    assert tracking.units_for(pick, tracking.KELLY_STAKE / 2) < tracking.units_for(pick)
    assert tracking.pick_units(session, pick) == tracking.units_for(pick, tracking.KELLY_STAKE / 2, tracking.CAP_UNITS)
    h = tracking.health(session)
    assert h["total"]["clv_n"] == tracking.CLV_MIN_N and h["by_book"][0]["name"] == "Bet365"
    assert not h["alert"]  # aún no hay 30 picks

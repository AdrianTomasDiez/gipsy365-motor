

from datetime import UTC, datetime, timedelta

from bet321 import picks


def test_prudent_ev_needs_the_market_not_to_disagree_too_much():
    from bet321.picks import prudent_ev

    assert prudent_ev(0.79, 1.80, 0.56) > 0.02  # Reed Sheppard: mezclada 61,8 % -> +11 %
    assert prudent_ev(0.66, 1.80, 0.53) < 0.02  # el mercado le da 53 %: mezclada 56 % -> +0,6 %, no sale


def test_football_defense_ranking_is_per_league():
    from datetime import datetime

    from bet321.picks import defense

    rows = [({"goals": 1}, 2, g, 1, 2, datetime(2026, 11, 1), "laliga") for g in range(5)]  # el 1 concede 1 por partido
    rows += [({"goals": 3}, 4, g, 3, 4, datetime(2026, 11, 1), "champions") for g in range(10, 15)]
    assert defense(rows, "goals") == {1: 1.0, 3: 3.0}
    assert defense(rows, "goals", "laliga") == {1: 1.0}


def test_a_cloud_pass_analyzes_the_props_once_until_new_odds_arrive(monkeypatch):
    now, calls = datetime.now(UTC), []
    row = lambda sport, hours: ({"game": {"sport": sport, "start_time": (now + timedelta(hours=hours)).isoformat()}}, 20)  # noqa: E731
    everything = [row("nba", 2), row("nba", 30), row("football", 2), row("football", 20)]
    monkeypatch.setattr(picks, "_prop_rows", lambda session, sport, within: calls.append((sport, within)) or iter(everything))
    monkeypatch.setattr(picks, "_shared", None)
    picks.share_rows()
    assert list(picks.prop_rows(None)) == everything
    assert list(picks.prop_rows(None, "nba")) == everything[:2]
    assert list(picks.prop_rows(None, "football", timedelta(hours=3))) == everything[2:3]
    assert calls == [(None, picks.WITHIN)]
    monkeypatch.setattr(picks.odds, "snapshots", picks.odds.snapshots + 1)  # cuotas nuevas: se analiza otra vez
    list(picks.prop_rows(None))
    assert len(calls) == 2
    list(picks.prop_rows(None, "nba", timedelta(hours=48)))  # un plazo mayor que el de los picks va aparte
    assert calls[-1] == ("nba", timedelta(hours=48))

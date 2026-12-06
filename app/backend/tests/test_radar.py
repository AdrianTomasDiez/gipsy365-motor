from datetime import UTC, datetime, timedelta

from bet321 import radar
from bet321.models import Game, Odds, Player, Team

START = datetime.now(UTC) + timedelta(hours=5)


def _analysis(price=1.80, prob=0.60):
    return {"game": {"id": 1}, "player": {"id": 11, "name": "P11"}, "market": "player_points", "line": 19.5,
            "side": "over", "price": price, "prob": prob, "edge": prob - 1 / price, "bookmaker": "Winamax",
            "rates": [["L5", 4, 5], ["L10", 7, 10], ["L20", 13, 20]]}


def test_need_price_is_the_first_price_that_makes_it_a_pick(monkeypatch):
    seen = []
    monkeypatch.setattr(radar.picks, "is_pick", lambda a, n: seen.append(a) or a["price"] >= 1.90)
    assert radar.need_price(_analysis(), 20, "Paf", 1.80) == 1.90
    assert seen[0]["bookmaker"] == "Paf" and seen[0]["prob"] < 0.60  # con más cuota la casa ve menos prob.
    monkeypatch.setattr(radar.picks, "is_pick", lambda a, n: a["price"] >= 2.50)  # +39 %: demasiado lejos
    assert radar.need_price(_analysis(), 20, "Paf", 1.80) is None


def test_candidates_for_winamax_and_kambi(session, monkeypatch):
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=START.replace(tzinfo=None), home_team_id=1, away_team_id=2,
                     status="scheduled", external_ids={"winamax": 777}))
    session.add(Player(id=11, team_id=1, name="P11"))
    session.flush()
    now = datetime.now(UTC).replace(tzinfo=None)
    row = {"game_id": 1, "market": "player_points", "player_id": 11, "line": 19.5, "side": "over", "fetched_at": now}
    session.add_all([Odds(**row, bookmaker="Winamax", price=1.80), Odds(**row, bookmaker="Paf", price=1.85, ref="5:6:19500"),
                     Odds(**row, bookmaker="Bet365", price=1.95)])  # Bet365 no se puede mirar desde el Worker
    session.commit()
    monkeypatch.setattr(radar.picks, "prop_rows", lambda s: iter([(_analysis(), 20)]))
    monkeypatch.setattr(radar.picks, "is_pick", lambda a, n: a["price"] >= 1.90)
    found = radar.candidates(session)
    assert [c["need"] for c in found] == [1.90, 1.90]
    assert found[0]["kb"] == {"book": "pafes", "name": "Paf", "offer": "5", "outcome": "6", "line": 19500}  # 1,85 → más cerca
    assert found[1]["wx"]["match"] == 777 and found[1]["wx"]["player"] == "P11" and 9060 in found[1]["wx"]["markets"]

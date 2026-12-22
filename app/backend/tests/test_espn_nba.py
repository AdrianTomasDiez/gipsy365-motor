from datetime import UTC, datetime

from bet321.collectors import espn_nba
from bet321.collectors.espn_nba import _key, parse_box
from bet321.models import Player, Team

KEYS = ["minutes", "points", "fieldGoalsMade-fieldGoalsAttempted", "threePointFieldGoalsMade-threePointFieldGoalsAttempted",
        "freeThrowsMade-freeThrowsAttempted", "rebounds", "assists", "turnovers", "steals", "blocks", "offensiveRebounds",
        "defensiveRebounds", "fouls", "plusMinus"]  # fmt: skip


def test_parse_box_score_like_nba_com():
    summary = {"boxscore": {"players": [{"team": {"abbreviation": "GS"}, "statistics": [{"keys": KEYS, "athletes": [
        {"athlete": {"displayName": "Bobby Portis", "id": "1"},
         "stats": ["18", "8", "2-5", "2-4", "2-2", "9", "0", "1", "1", "0", "1", "8", "1", "+6"]},
        {"athlete": {"displayName": "Dru Smith", "id": "2"}, "stats": [], "didNotPlay": True},
    ]}]}]}}  # fmt: skip
    (row,) = parse_box(summary)  # el que no jugó no cuenta
    assert row["team"] == "GSW" and row["minutes"] == 18.0  # abreviatura de NBA.com
    assert row["stats"] == {"pts": 8, "reb": 9, "oreb": 1, "dreb": 8, "ast": 0, "stl": 1, "blk": 0, "tov": 1, "pf": 1,
                            "fgm": 2, "fga": 5, "fg3m": 2, "fg3a": 4, "ftm": 2, "fta": 2, "plus_minus": 6}  # fmt: skip
    assert _key("Bobby Portis Jr.") == _key("Bobby Portis")


def test_traded_player_moves_to_the_team_of_his_last_game(session, monkeypatch):
    session.add_all([Team(id=i, sport="nba", league="nba", name=n, short_name=n) for i, n in ((1, "LAC"), (2, "DEN"))])
    session.flush()
    session.add(Player(id=10, team_id=1, name="Derrick Jones Jr."))
    session.commit()
    today = f"{datetime.now(UTC):%Y%m%d}"
    event = {"id": "9", "date": f"{datetime.now(UTC):%Y-%m-%d}T01:00Z", "status": {"type": {"completed": True}}, "competitions": [{"competitors": [
        {"homeAway": h, "team": {"abbreviation": a}, "score": "100"} for h, a in (("home", "DEN"), ("away", "LAC"))]}]}  # fmt: skip
    box = {"boxscore": {"players": [{"team": {"abbreviation": "DEN"}, "statistics": [{"keys": KEYS, "athletes": [
        {"athlete": {"displayName": "Derrick Jones Jr.", "id": "5"}, "stats": ["21", "12", "5-9", "2-4", "0-2", "3", "1", "1", "1", "0", "2", "1", "0", "+2"]}]}]}]}}  # fmt: skip
    monkeypatch.setattr(espn_nba, "_get", lambda path, **p: box if path == "summary" else {"events": [event] if p["dates"] == today else []})
    espn_nba.sync_recent()
    session.expire_all()
    assert session.get(Player, 10).team_id == 2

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


def test_rosters_move_traded_players_even_if_one_team_fails(session, monkeypatch):
    session.add_all([Team(id=i, sport=sp, league=sp, name=n, short_name=n) for i, sp, n in ((1, "nba", "LAC"), (2, "nba", "NOP"), (3, "nba", "DEN"), (4, "football", "ATM"))])
    session.flush()
    session.add_all([Player(id=10, team_id=1, name="Derrick Jones Jr."), Player(id=11, team_id=1, name="Kris Dunn", external_ids={"espn": "7"}),
                     Player(id=12, team_id=3, name="Nikola Jokić"), Player(id=13, team_id=4, name="Kris Dunn", external_ids={"espn": "5"})])  # fmt: skip
    session.commit()
    asked = []

    def get(path):
        asked.append(path)
        if "DEN" in path:
            raise OSError("sin red")
        return {"athletes": [{"id": "5", "displayName": "Derrick Jones Jr"}, {"id": "7", "displayName": "Kris Dunn"}, {"id": "9", "displayName": "Nuevo"}] if "/NO/" in path else []}

    monkeypatch.setattr(espn_nba, "_get", get)
    assert espn_nba.sync_rosters() == {"players": 2, "moved": ["Derrick Jones Jr.: LAC -> NOP", "Kris Dunn: LAC -> NOP"]}
    session.expire_all()
    assert [session.get(Player, i).team_id for i in (10, 11, 12, 13)] == [2, 2, 3, 4] and len(asked) == 3  # el futbolista, ni tocarlo

from bet321.collectors.espn_nba import _key, parse_box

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

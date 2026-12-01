from datetime import date

from bet321.collectors.nba import parse_matchup, season_for, stats_from_row


def test_parse_matchup():
    assert parse_matchup("PHI vs. BOS") == (True, "BOS")
    assert parse_matchup("PHI @ BOS") == (False, "BOS")


def test_stats_from_row_maps_and_fills_nulls():
    row = {
        "PTS": 31, "REB": 5, "OREB": 1, "DREB": 4, "AST": 7, "STL": 2, "BLK": None,
        "TOV": 3, "PF": 2, "FGM": 11, "FGA": 22, "FG3M": 4, "FG3A": 10, "FTM": 5,
        "FTA": 6, "PLUS_MINUS": None, "FG_PCT": 0.5,
    }  # fmt: skip
    assert stats_from_row(row) == {
        "pts": 31, "reb": 5, "oreb": 1, "dreb": 4, "ast": 7, "stl": 2, "blk": 0,
        "tov": 3, "pf": 2, "fgm": 11, "fga": 22, "fg3m": 4, "fg3a": 10, "ftm": 5,
        "fta": 6, "plus_minus": None,
    }  # fmt: skip
    assert stats_from_row(row | {"PLUS_MINUS": -7.0})["plus_minus"] == -7


def test_season_for():
    assert season_for(date(2026, 11, 28)) == "2026-27"
    assert season_for(date(2027, 3, 15)) == "2026-27"

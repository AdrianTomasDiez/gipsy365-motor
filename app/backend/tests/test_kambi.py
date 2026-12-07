from bet321.collectors.kambi import offer_rows


def _offer(label, *outcomes):
    return {"criterion": {"englishLabel": label}, "outcomes": list(outcomes)}


def _o(kind, odds, line=None, participant=None):
    return {"type": kind, "odds": odds, "line": line, "participant": participant, "status": "OPEN"}


def test_nba_markets_and_player_props():
    home, away = "Detroit Pistons", "Denver Nuggets"
    spread = _offer("Point Spread - Including Overtime", _o("OT_ONE", 1650, -2500, home), _o("OT_TWO", 2100, 2500, away))
    assert [(r["side"], r["line"], r["price"]) for r in offer_rows(spread, "nba", home, away)] == [("home", -2.5, 1.65), ("away", -2.5, 2.1)]
    pts = _offer("Points scored by the player - Including Overtime", _o("OT_OVER", 1790, 12500, "Ausar Thompson"))
    assert offer_rows(pts, "nba", home, away) == [{"market": "player_points", "side": "over", "line": 12.5, "price": 1.79, "player": "Ausar Thompson", "ref": None}]
    plus = _offer("24+ Points Scored By The Player - Including Overtime", _o("OT_YES", 1470, 24000, "Nikola Jokić"))
    assert offer_rows(plus, "nba", home, away)[0] | {} == {"market": "player_points", "side": "over", "line": 23.5, "price": 1.47, "player": "Nikola Jokić", "ref": None}
    team = _offer("Total Points by Detroit Pistons - Including Overtime", _o("OT_OVER", 1490, 108500))
    assert offer_rows(team, "nba", home, away)[0]["market"] == "team_totals_home"
    assert offer_rows(_offer("Total Points - 1st Half", _o("OT_OVER", 1900, 110500)), "nba", home, away) == []  # solo partido completo


def test_football_markets():
    h2h = _offer("Full Time", _o("OT_ONE", 2500), _o("OT_CROSS", 3400), _o("OT_TWO", 2800))
    assert [r["side"] for r in offer_rows(h2h, "football", "A", "B")] == ["home", "draw", "away"]
    goal = _offer("To Score", _o("OT_YES", 2100, 1000, "Kylian Mbappé"))
    assert offer_rows(goal, "football", "A", "B")[0] == {"market": "player_goals", "side": "over", "line": 0.5, "price": 2.1, "player": "Kylian Mbappé", "ref": None}


def test_kambi_rows_keep_their_offer_for_the_worker():
    offer = _offer("Points scored by the player", {**_o("OT_OVER", 1790, 12500, "Ausar Thompson"), "id": 9})
    assert offer_rows({**offer, "id": 7}, "nba", "A", "B")[0]["ref"] == "7:9:12500"


def test_two_stat_player_combos():
    home, away = "Detroit Pistons", "Denver Nuggets"
    pr = _offer("Points & Rebounds by the player - Including Overtime", _o("OT_UNDER", 1850, 30500, "Jalen Duren"))
    assert offer_rows(pr, "nba", home, away)[0]["market"] == "player_points_rebounds"
    pa = _offer("20+ Points & Assists by the player - Including Overtime", _o("OT_YES", 1600, 20000, "Cade Cunningham"))
    assert offer_rows(pa, "nba", home, away)[0] | {} == {"market": "player_points_assists", "side": "over", "line": 19.5, "price": 1.6, "player": "Cade Cunningham", "ref": None}
    ra = _offer("Rebounds & Assists by the player - Including Overtime", _o("OT_OVER", 1900, 15500, "Nikola Jokić"))
    assert offer_rows(ra, "nba", home, away)[0]["market"] == "player_rebounds_assists"

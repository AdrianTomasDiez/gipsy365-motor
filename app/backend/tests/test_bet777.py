from bet321.collectors.bet777 import market_rows, swap_sides

HOME, AWAY = "Miami Heat", "Indiana Pacers"
# trozo real de api.sportify.bet/echo/v1/markets?event_id=1-31788611 (07/12/2026), recortado
MARKETS = [
    {"name": "Resultado del partido (tiempo regular)", "name_untranslated": "Match Result (Regular Time)", "outcomes": [{"odds": 1.97, "kind": "W1", "name": "Home", "handicap": 0, "suspended": False, "visible": True}]},
    {"name": "Ganador del Partido", "name_untranslated": "Match Winner", "outcomes": [{"odds": 1.88, "kind": "W1", "name": "Home", "handicap": 0, "suspended": False, "visible": True}, {"odds": 1.78, "kind": "W2", "name": "Away", "handicap": 0, "suspended": False, "visible": True}]},
    {"name": "Puntos Hándicap", "name_untranslated": "Points Handicap", "outcomes": [{"odds": 2.23, "kind": "Home", "name": "Home  (-3)", "handicap": -3, "suspended": False, "visible": True}, {"odds": 1.55, "kind": "Away", "name": "Away (3)", "handicap": 3, "suspended": False, "visible": True}]},
    {"name": "Total de puntos", "name_untranslated": "Total Points", "outcomes": [{"odds": 1.68, "kind": "Over", "name": "Más de (234)", "handicap": 234, "suspended": False, "visible": True}, {"odds": 2, "kind": "Under", "name": "Menos de (234)", "handicap": 234, "suspended": False, "visible": True}]},
    {"name": "Total de puntos Indiana Pacers", "name_untranslated": "Team 2 Total Points", "outcomes": [{"odds": 1.63, "kind": "Over", "name": "Más de (116.5)", "handicap": 116.5, "suspended": False, "visible": True}]},
    {"name": "Bam Adebayo (Miami Heat) Rebotes", "name_untranslated": "Bam Adebayo (Miami Heat) Rebounds", "outcomes": [{"odds": 1.85, "kind": "Over", "name": "Más (9.5)", "handicap": 9.5, "suspended": False, "visible": True}, {"odds": 1.85, "kind": "Under", "name": "Menos de (9.5)", "handicap": 9.5, "suspended": True, "visible": True}]},
    {"name": "Ambos equipos anotan (100) x puntos", "name_untranslated": "Both Teams To Score (100) Points", "outcomes": [{"odds": 1.06, "kind": "Yes", "name": "Sí", "handicap": 100, "suspended": False, "visible": True}]},
    {"name": "Bam Adebayo (Miami Heat) puntos en el primer cuarto", "name_untranslated": "Bam Adebayo (Miami Heat) 1st Quarter Points", "outcomes": [{"odds": 1.81, "kind": "Over", "name": "Más de (4.5)", "handicap": 4.5, "suspended": False, "visible": True}]},
    {"name": "El jugador anotará 20 o más puntos", "name_untranslated": "Player To Score 20 or More Points", "outcomes": [{"odds": 1.11, "kind": "", "name": "Giannis Antetokounmpo", "handicap": 0, "suspended": False, "visible": True}]},
]  # fmt: skip


def _rows(sport="nba"):
    return [(r["market"], r["side"], r["line"], r["price"], r["player"]) for m in MARKETS for r in market_rows(m, sport, HOME, AWAY)]


def test_nba_markets_and_player_props():
    assert _rows() == [
        ("h2h", "home", None, 1.88, None), ("h2h", "away", None, 1.78, None),  # el 1X2 de tiempo regular no entra
        ("spreads", "home", -3, 2.23, None), ("spreads", "away", -3, 1.55, None),  # línea siempre la del local
        ("totals", "over", 234, 1.68, None), ("totals", "under", 234, 2.0, None),
        ("team_totals_away", "over", 116.5, 1.63, None),
        ("player_rebounds", "over", 9.5, 1.85, "Bam Adebayo"),  # el under suspendido no entra; cuartos y "Both Teams" tampoco
        ("player_points", "over", 19.5, 1.11, "Giannis Antetokounmpo"),  # "20 or More" -> más de 19,5
    ]  # fmt: skip


def test_football_ignores_nba_only_markets():
    goals = {"name_untranslated": "Total Goals", "outcomes": [{"odds": 1.9, "kind": "Over", "handicap": 2.5}]}
    draw = {"name_untranslated": "Match Result", "outcomes": [{"odds": 3.2, "kind": "X", "handicap": 0}]}
    assert [r["market"] for m in (goals, draw) for r in market_rows(m, "football", "A", "B")] == ["totals", "h2h"]
    assert {r[0] for r in _rows("football")} == {"h2h", "totals", "team_totals_away"}  # sin props ni hándicap de la NBA


def test_swap_sides_when_bet777_lists_the_visitor_first():
    rows = {r["market"] + r["side"]: swap_sides(r) for m in MARKETS for r in market_rows(m, "nba", HOME, AWAY)}
    assert (rows["h2hhome"]["side"], rows["h2hhome"]["price"]) == ("away", 1.88)  # Miami (W1) es el visitante real
    assert (rows["spreadshome"]["side"], rows["spreadshome"]["line"]) == ("away", 3)  # Miami -3 = local (Indiana) +3
    assert (rows["spreadsaway"]["side"], rows["spreadsaway"]["line"]) == ("home", 3)
    assert rows["team_totals_awayover"]["market"] == "team_totals_home"
    assert rows["totalsover"]["side"] == "over" and rows["player_reboundsover"]["side"] == "over"

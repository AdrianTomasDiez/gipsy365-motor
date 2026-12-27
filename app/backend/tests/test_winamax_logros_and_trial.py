
from bet321.collectors.winamax import _match_football_player, _tokens, bet_rows


def test_football_matching():
    roster = [
        (1, _tokens("Dani Ceballos")),
        (2, _tokens("Djené")),
        (3, _tokens("Abdel Abqar")),
        (4, _tokens("Iñaki Williams")),
        (5, _tokens("Nico Williams")),
    ]
    assert _match_football_player("Daniel Ceballos", roster) == 1
    assert _match_football_player("Djené Dakonam", roster) == 2
    assert _match_football_player("Abdelkabir Abqar", roster) == 3
    # Nico vs Iñaki tienen distinta inicial: sí distingue; dos con misma inicial + apellido se descartan
    assert _match_football_player("Nicolás Williams", roster) == 5
    ambiguous = roster + [(6, _tokens("Nathan Williams"))]
    assert _match_football_player("Nicolás Williams", ambiguous) is None


def test_winamax_logros_bet_rows():
    state = {
        "outcomes": {"1": {"code": "over", "available": True}},
        "odds": {"1": 1.85},
    }
    bet = {
        "marketId": 9060,
        "specialBetValue": "player=sr:player:1|total=14.5",
        "betTitle": "Número de puntos del jugador (logros) - Bam Adebayo",
        "outcomes": [1],
    }
    rows = bet_rows(bet, state, "nba")
    assert rows == [{"market": "player_points", "side": "over", "line": 14.5, "bookmaker": "Winamax", "price": 1.85, "player": "Bam Adebayo", "ref": "logro"}]

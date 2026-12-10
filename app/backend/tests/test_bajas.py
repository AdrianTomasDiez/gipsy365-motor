from bet321.notify import bajas
from tests.test_card import _pick


def _row(pid, market, line, price, sin, l20, absent="Luka Dončić", game=1):
    a = _pick(market=market, line=line, bet_line=line, price=price, bookmaker="Paf", absent=absent)
    a["game"] = {**a["game"], "id": game}
    a["player"] = {"id": pid, "name": f"Jugador {pid}"}
    a["rates"] = [["L5", 3, 5], ["L10", 6, 10], ["L20", round(l20 * 20), 20], ["Sin Dončić", *sin]]
    return a


def test_chances_need_enough_games_a_real_jump_and_a_fair_price():
    rows = [
        _row(1, "player_points", 20.5, 1.90, (5, 6), 0.50),  # vale: 83 % sin él frente a 50 %
        _row(1, "player_points", 22.5, 2.20, (4, 6), 0.40),  # misma persona y mercado, peor tramo: fuera
        _row(2, "player_points", 10.5, 1.80, (2, 2), 0.30),  # 2 partidos: poco
        _row(3, "player_points", 10.5, 1.80, (5, 6), 0.75),  # sin salto sobre sus 20 últimos
        _row(4, "player_points", 10.5, 1.20, (6, 6), 0.40),  # cuota demasiado baja
        _row(5, "player_points", 10.5, 1.90, (6, 6), 0.40, absent="Otro"),  # otra baja
        _row(6, "player_points", 10.5, 1.90, (6, 6), 0.40, game=2),  # otro partido
    ]
    found = bajas.chances(rows, 1, "Luka Dončić")
    assert [(a["player"]["id"], a["line"]) for a in found] == [(1, 20.5)]
    text = bajas.embed(found, "Luka Dončić")["description"]
    assert "Sin Dončić: 5 de 6 (83 %) · últimos 20: 50 %" in text and "1,90 en Paf" in text

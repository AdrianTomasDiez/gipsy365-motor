from datetime import UTC, datetime

from bet321.collectors import kirolbet
from bet321.collectors.odds import _name_key

COMP = '''<div class="it_11932642 apuestas_fut" sport-type="Eve" des="NBA 26/27" dt="01/06/2027 00:00:00" sct="NBA">
<div class="it_12526257 apuestas_fut" sport-type="Eve" des="Utah Jazz vs. Milwaukee Bucks" dt="06/12/2026 23:00:00" sct="NBA">'''


def _market(des, *outcomes):
    links = "".join(f'<li> <a class="it_1_{i}_F" des="{d}" href="/esp/BetSlip/AddLine" ip="0" title="{d}"><p class="tipe1 ">'
                    f'<span class="pron">{d}</span><span class="coef">{p}</span></p></a> </li>' for i, (d, p) in enumerate(outcomes))
    return f'<ul market-group-id="market.MarketGroupId" class="it_1_2 mod_jugador" sport-type="Mkt" des="{des}" dt="x"> {links}'


EVENT = "".join([
    _market("Ganador", ("Utah Jazz", "1,66"), ("Milwaukee Bucks", "2,25")),
    _market("Total Puntos (226,5)", ("- 226,5", "2,35"), ("+ 226,5", "1,57")),
    _market("Total Puntos 1er Cuarto (56,5)", ("- 56,5", "1,85"), ("+ 56,5", "1,85")),  # cuarto: fuera
    _market("H&#225;ndicap (-7,5)", ("Local -7,5", "2,50"), ("Visitante +7,5", "1,49")),
    _market("Player Puntos | Herro, Tyler", ("+21,5", "1,48"), ("+23,5", "1,82")),
    _market("Player Puntos m&#225;s/menos (23,5) | Herro, Tyler", ("+23,5", "1,90"), ("-23,5", "1,77")),
    _market("Player Doble-Doble | Herro, Tyler", ("S&#237;", "5,00")),  # fuera
])


def test_events_skip_outrights_and_use_madrid_time():
    assert kirolbet.events(COMP) == [{"id": "12526257", "home": "Utah Jazz", "away": "Milwaukee Bucks",
                                      "start": datetime(2026, 12, 6, 22, 0, tzinfo=UTC)}]


def test_market_rows_read_game_and_player_lines():
    rows = {(r["market"], r["side"], r["line"], r["player"]): r["price"] for r in kirolbet.market_rows(EVENT, "Utah Jazz", "Milwaukee Bucks")}
    assert rows == {
        ("h2h", "home", None, None): 1.66, ("h2h", "away", None, None): 2.25,
        ("totals", "under", 226.5, None): 2.35, ("totals", "over", 226.5, None): 1.57,
        ("spreads", "home", -7.5, None): 2.50, ("spreads", "away", -7.5, None): 1.49,  # la línea es la del local
        ("player_points", "over", 21.5, "Tyler Herro"): 1.48,
        ("player_points", "over", 23.5, "Tyler Herro"): 1.90,  # escalera 1,82 y más/menos 1,90: la mejor
        ("player_points", "under", 23.5, "Tyler Herro"): 1.77,
    }  # fmt: skip


def test_player_id_falls_back_to_a_unique_surname_in_the_game():
    exact = {_name_key("Tyler Herro"): 1}
    roster = [("Ace Bailey", 2), ("Wendell Carter Jr.", 3), ("Jalen Williams", 4), ("Cody Williams", 5)]
    assert kirolbet.player_id("Tyler Herro", exact, roster) == 1
    assert kirolbet.player_id("Airious Bailey", exact, roster) == 2  # otro nombre de pila
    assert kirolbet.player_id("Wendell Carter", exact, roster) == 3  # sin "Jr."
    assert kirolbet.player_id("Jaylin Williams", exact, roster) is None  # dos Williams: no se adivina

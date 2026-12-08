from bet321.links import bet_url


def test_kambi_puts_the_bet_in_the_slip():
    assert bet_url("Paf", {"kambi": 1024}, "55:777:None") == \
        "https://www.paf.es/apuestas#event/1024?coupon=combination%7C777%7C%7Creplace"
    assert bet_url("LeoVegas", {"kambi": 1024}) == "https://www.leovegas.es/apuestas-deportivas#event/1024"


def test_other_books_open_the_game_or_nothing():
    assert bet_url("Winamax", {"winamax": 9}) == "https://www.winamax.es/apuestas-deportivas/match/9"
    assert bet_url("Kirolbet", {"kirolbet": 5}) == "https://apuestas.kirolbet.es/esp/Sport/Evento/5"
    assert bet_url("Winamax", {}) is None
    assert bet_url("Bet365", {"kambi": 1}) is None
    assert bet_url("Paf", None) is None

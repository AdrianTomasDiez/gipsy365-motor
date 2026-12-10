from datetime import UTC, datetime

from bet321.links import bet_url, pick_books
from bet321.models import Game, Odds, Team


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


def test_pick_books_takes_the_last_price_per_book(session):
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", home_team_id=1, away_team_id=2,
                     start_time=datetime(2026, 12, 9, tzinfo=UTC), status="scheduled", external_ids={"winamax": 7}))
    old, new = datetime(2026, 12, 8, 10, tzinfo=UTC), datetime(2026, 12, 8, 12, tzinfo=UTC)
    session.add_all([Odds(game_id=1, market="h2h", side="home", bookmaker="Winamax", price=1.9, fetched_at=old),
                     Odds(game_id=1, market="h2h", side="home", bookmaker="Winamax", price=1.8, fetched_at=new),
                     Odds(game_id=1, market="h2h", side="home", bookmaker="Bet365", price=2.0, fetched_at=new),
                     Odds(game_id=1, market="h2h", side="home", bookmaker="Pinnacle", price=2.2, fetched_at=new)])
    session.commit()
    pick = {"game": {"id": 1, "external_ids": {"winamax": 7}}, "market": "h2h", "side": "home", "player": None, "line": None}
    assert pick_books(session, pick, ["Winamax", "Bet365"]) == [
        {"bookmaker": "Bet365", "price": 2.0, "at": "2026-12-08T12:00:00+00:00", "url": None},
        {"bookmaker": "Winamax", "price": 1.8, "at": "2026-12-08T12:00:00+00:00",
         "url": "https://www.winamax.es/apuestas-deportivas/match/7"},
    ]

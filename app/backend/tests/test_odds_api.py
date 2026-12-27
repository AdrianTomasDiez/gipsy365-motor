from datetime import UTC, datetime, timedelta

import pytest

from bet321.analysis.value import SPANISH_BOOKS, devig
from bet321.models import Game, Odds, Player, Team

NOW = datetime.now(UTC).replace(microsecond=0)
OLD, NEW = NOW - timedelta(hours=2), NOW - timedelta(minutes=10)


def _mean_devig(pairs, side):
    return sum(devig(p)[side] for p in pairs) / len(pairs)


@pytest.fixture
def data(session):
    phi = Team(sport="nba", league="nba", name="Philadelphia 76ers", short_name="PHI")
    bos = Team(sport="nba", league="nba", name="Boston Celtics", short_name="BOS")
    rma = Team(sport="football", league="laliga", name="Real Madrid", short_name="RMA")
    bar = Team(sport="football", league="laliga", name="FC Barcelona", short_name="BAR")
    session.add_all([phi, bos, rma, bar])
    session.flush()
    maxey = Player(name="Tyrese Maxey", position="G", team_id=phi.id)
    free_agent = Player(name="Max Strus", position="F", team_id=None)
    session.add_all([maxey, free_agent])

    def game(sport, league, delta, home, away, status="scheduled"):
        g = Game(sport=sport, league=league, start_time=NOW + delta, home_team_id=home.id,
                 away_team_id=away.id, status=status)
        session.add(g)
        return g

    nba = game("nba", "nba", timedelta(days=1), phi, bos)
    football = game("football", "laliga", timedelta(days=1, hours=12), rma, bar)
    live = game("nba", "nba", timedelta(hours=-1), bos, phi)
    far = game("nba", "nba", timedelta(days=5), bos, phi)
    past = game("nba", "nba", timedelta(hours=-5), phi, bos)
    final = game("nba", "nba", timedelta(hours=2), phi, bos, status="final")
    session.flush()

    def odds(g, market, prices, line=None, player=None, at=NEW):
        session.add_all(
            Odds(game_id=g.id, market=market, player_id=player and player.id, line=line, side=side,
                 bookmaker=book, price=price, fetched_at=at)
            for book, sides in prices.items() for side, price in sides.items()
        )

    odds(nba, "h2h", {"Kirolbet": {"home": 1.50, "away": 2.60}}, at=OLD)  # foto vieja, se ignora
    # línea que Kirolbet ya no ofrece en su última descarga de totals: no debe aparecer
    odds(nba, "totals", {"Kirolbet": {"over": 3.00, "under": 3.00}}, line=230.5, at=OLD)
    # las casas internacionales (Pinnacle, Winamax (FR)) solo cuentan para la cuota justa: nunca se muestran
    odds(nba, "h2h", {"Kirolbet": {"home": 1.60, "away": 2.40}, "Winamax": {"home": 1.55, "away": 2.50},
                      "Paf": {"home": 1.62, "away": 2.35}, "Pinnacle": {"home": 1.70, "away": 2.30}})
    # hándicap visitante solo en casas internacionales: el lado sale sin mejor cuota
    odds(nba, "spreads", {"Kirolbet": {"home": 1.91}, "Pinnacle": {"home": 1.90, "away": 1.95},
                          "Winamax (FR)": {"home": 1.92, "away": 1.88}}, line=-4.5)
    # arbitraje: más a 2.10 en Kirolbet y menos a 2.05 en Winamax (con Winamax (FR) a 2.30 sería mayor)
    odds(nba, "totals", {"Kirolbet": {"over": 2.10, "under": 1.70}, "Winamax": {"over": 1.80, "under": 2.05},
                         "Paf": {"over": 1.90, "under": 1.90}, "Winamax (FR)": {"over": 2.30, "under": 1.60}},
         line=220.5)
    odds(nba, "player_threes", {"Kirolbet": {"over": 1.85, "under": 1.95}, "Winamax": {"over": 1.80, "under": 2.00},
                                "Paf": {"over": 1.90, "under": 1.90}, "Pinnacle": {"over": 2.10, "under": 1.75}},
         line=2.5, player=maxey)
    odds(nba, "player_threes", {"Kirolbet": {"over": 2.60, "under": 1.45}}, line=3.5, player=maxey)
    odds(football, "h2h", {"Kirolbet": {"home": 2.00, "draw": 3.50, "away": 3.80},
                           "Winamax": {"home": 2.10, "draw": 3.40, "away": 3.60},
                           "Paf": {"home": 2.05, "away": 3.70},  # sin empate: no cuenta para la justa
                           "Pinnacle": {"home": 2.20, "draw": 3.60, "away": 3.90}})
    odds(live, "h2h", {"Pinnacle": {"home": 2.00, "away": 1.90}})  # solo internacional: sin mejor cuota
    # partidos fuera de la ventana con valor y arbitraje evidentes: no deben salir
    for g in (past, final):
        odds(g, "h2h", {"Kirolbet": {"home": 3.0, "away": 3.0}, "Winamax": {"home": 1.5, "away": 2.5}})
    session.commit()
    return {"nba": nba.id, "football": football.id, "live": live.id, "far": far.id, "past": past.id,
            "final": final.id, "maxey": maxey.id, "free_agent": free_agent.id}


def test_game_odds_comparator(client, data):
    r = client.get(f"/api/games/{data['nba']}/odds")
    assert r.status_code == 200
    body = r.json()
    assert body["game"]["home"] == {"id": body["game"]["home"]["id"], "name": "Philadelphia 76ers", "short_name": "PHI"}
    assert body["game"]["start_time"] == (NOW + timedelta(days=1)).isoformat()
    assert body["fetched_at"] == NEW.isoformat()
    assert [(m["market"], m["player"] and m["player"]["name"], m["line"]) for m in body["markets"]] == [
        ("h2h", None, None), ("spreads", None, -4.5), ("totals", None, 220.5),
        ("player_threes", "Tyrese Maxey", 2.5), ("player_threes", "Tyrese Maxey", 3.5),
    ]

    h2h = body["markets"][0]
    assert h2h["n_books"] == 4  # Pinnacle cuenta para la justa
    assert h2h["arbitrage"] is None
    home, away = h2h["sides"]
    assert (home["side"], home["label"], away["label"]) == ("home", "Philadelphia 76ers", "Boston Celtics")
    # solo la última foto (Kirolbet a 1.60, no a 1.50) y solo casas españolas (sin Pinnacle a 1.70)
    assert {p["bookmaker"]: p["price"] for p in home["prices"]} == {"Kirolbet": 1.60, "Winamax": 1.55, "Paf": 1.62}
    assert [p["price"] for p in home["prices"]] == [1.62, 1.60, 1.55]
    fair = _mean_devig([{"home": 1.60, "away": 2.40}, {"home": 1.55, "away": 2.50}, {"home": 1.62, "away": 2.35},
                        {"home": 1.70, "away": 2.30}], "home")
    assert home["fair_prob"] == pytest.approx(fair)
    assert home["fair_price"] == pytest.approx(1 / fair)
    assert home["best"] == {"bookmaker": "Paf", "price": 1.62, "ev": pytest.approx(fair * 1.62 - 1)}

    spreads = body["markets"][1]
    assert spreads["n_books"] == 2 and spreads["arbitrage"] is None
    sp_home, sp_away = spreads["sides"]
    assert (sp_home["label"], sp_home["best"]["bookmaker"], len(sp_home["prices"])) == ("PHI -4.5", "Kirolbet", 1)
    assert (sp_away["label"], sp_away["best"], sp_away["prices"]) == ("BOS +4.5", None, [])
    assert sp_away["fair_price"] == pytest.approx(1 / _mean_devig(
        [{"home": 1.90, "away": 1.95}, {"home": 1.92, "away": 1.88}], "away"))

    totals = body["markets"][2]
    assert [s["label"] for s in totals["sides"]] == ["Más de 220.5", "Menos de 220.5"]
    arb = totals["arbitrage"]
    assert arb["profit"] == pytest.approx(1 / (1 / 2.10 + 1 / 2.05) - 1)
    assert [(leg["side"], leg["bookmaker"], leg["price"]) for leg in arb["legs"]] == [
        ("over", "Kirolbet", 2.10), ("under", "Winamax", 2.05)]
    assert sum(leg["stake_pct"] for leg in arb["legs"]) == pytest.approx(1)

    single_book = body["markets"][4]
    assert single_book["n_books"] == 1
    assert all(s["fair_prob"] is None and s["fair_price"] is None and s["best"]["ev"] is None
               for s in single_book["sides"])


def test_football_three_way(client, data):
    h2h, = client.get(f"/api/games/{data['football']}/odds").json()["markets"]
    assert h2h["n_books"] == 3  # Kirolbet, Winamax y Pinnacle tienen los tres lados
    assert [(s["side"], s["label"]) for s in h2h["sides"]] == [
        ("home", "Real Madrid"), ("draw", "Empate"), ("away", "FC Barcelona")]
    assert sum(s["fair_prob"] for s in h2h["sides"]) == pytest.approx(1)
    assert len(h2h["sides"][0]["prices"]) == 3  # Betfair sale en el comparador aunque no cuente para la justa
    assert len(h2h["sides"][1]["prices"]) == 2


def test_game_odds_all_books(client, data):
    markets = client.get(f"/api/games/{data['nba']}/odds", params={"all_books": True}).json()["markets"]
    h2h, spreads, totals = markets[:3]
    # todas las casas en prices, pero best y el arbitraje siguen siendo solo de casas españolas
    assert [p["bookmaker"] for p in h2h["sides"][0]["prices"]] == ["Pinnacle", "Paf", "Kirolbet", "Winamax"]
    assert h2h["sides"][0]["best"]["bookmaker"] == "Paf"
    assert [p["bookmaker"] for p in spreads["sides"][1]["prices"]] == ["Pinnacle", "Winamax (FR)"]
    assert spreads["sides"][1]["best"] is None
    assert [leg["bookmaker"] for leg in totals["arbitrage"]["legs"]] == ["Kirolbet", "Winamax"]


def test_game_without_odds_and_404(client, data):
    assert client.get(f"/api/games/{data['far']}/odds").json()["fetched_at"] is None
    assert client.get("/api/games/9999/odds").status_code == 404


def test_value_bets(client, data):
    bets = client.get("/api/value-bets").json()
    assert bets and all(b["ev"] >= 0.02 for b in bets)
    assert [b["ev"] for b in bets] == sorted((b["ev"] for b in bets), reverse=True)
    top = bets[0]
    assert (top["market"], top["side"], top["bookmaker"], top["price"], top["n_books"]) == (
        "totals", "under", "Winamax", 2.05, 4)
    assert top["game"]["id"] == data["nba"]
    assert top["label"] == "Menos de 220.5"
    assert top["ev"] == pytest.approx(2.05 / top["fair_price"] - 1)

    everything = client.get("/api/value-bets", params={"min_ev": -1}).json()
    assert len(everything) > len(bets)
    assert {b["game"]["id"] for b in everything} == {data["nba"], data["football"]}
    assert {b["bookmaker"] for b in everything} <= set(SPANISH_BOOKS)
    football = client.get("/api/value-bets", params={"min_ev": -1, "sport": "football"}).json()
    assert football and {b["game"]["id"] for b in football} == {data["football"]}


def test_arbitrage_endpoint(client, data):
    arbs = client.get("/api/arbitrage").json()
    assert len(arbs) == 1
    arb = arbs[0]
    assert (arb["game"]["id"], arb["market"], arb["player"], arb["line"]) == (data["nba"], "totals", None, 220.5)
    assert arb["profit"] == pytest.approx(0.037, abs=5e-4)
    assert client.get("/api/arbitrage", params={"sport": "football"}).json() == []


def test_stale_books_are_not_compared(client, data, session):
    # Kirolbet descargado 30 min antes con la línea en otro sitio: mezclado con Winamax daría una surebet falsa
    for book, (over, under), at in (("Kirolbet", (2.30, 1.60), NEW - timedelta(minutes=30)),
                                    ("Winamax", (1.60, 2.30), NEW)):
        session.add_all(Odds(game_id=data["football"], market="totals", line=2.5, side=side, bookmaker=book,
                             price=price, fetched_at=at) for side, price in (("over", over), ("under", under)))
    session.commit()
    assert client.get("/api/arbitrage", params={"sport": "football"}).json() == []
    bets = client.get("/api/value-bets", params={"min_ev": -1, "sport": "football"}).json()
    assert not [b for b in bets if b["market"] == "totals" and b["bookmaker"] == "Kirolbet"]


def test_player_props(client, data):
    body = client.get(f"/api/players/{data['maxey']}/props").json()
    assert body["game_id"] == data["nba"]
    pairs = [{"over": 1.85, "under": 1.95}, {"over": 1.80, "under": 2.00}, {"over": 1.90, "under": 1.90},
             {"over": 2.10, "under": 1.75}]
    assert body["props"] == [{
        "stat": "fg3m", "market": "player_threes", "line": 2.5, "n_books": 4,
        "fair_prob_over": pytest.approx(_mean_devig(pairs, "over")),
        "best_over": {"bookmaker": "Paf", "price": 1.90},  # no Pinnacle a 2.10
        "best_under": {"bookmaker": "Winamax", "price": 2.00},
    }]
    assert client.get(f"/api/players/{data['free_agent']}/props").json() == {"game_id": None, "props": []}
    assert client.get("/api/players/9999/props").status_code == 404


def test_games_list(client, data):
    games = client.get("/api/games").json()
    assert [g["id"] for g in games] == [data["live"], data["nba"], data["football"]]
    nba = games[1]
    assert nba["odds_count"] == 31  # 8 h2h + 5 spreads + 8 totals + 10 props, sin la foto vieja
    assert nba["best_h2h"] == {"home": {"bookmaker": "Paf", "price": 1.62},  # no Pinnacle a 1.70
                               "away": {"bookmaker": "Winamax", "price": 2.50}}
    assert games[0]["best_h2h"] is None and games[0]["odds_count"] == 2  # solo Pinnacle
    assert games[2]["best_h2h"]["draw"] == {"bookmaker": "Kirolbet", "price": 3.50}

    week = client.get("/api/games", params={"sport": "nba", "days": 7}).json()
    assert [g["id"] for g in week] == [data["live"], data["nba"], data["far"]]
    assert client.get("/api/games", params={"sport": "tennis"}).status_code == 422


def test_football_player_props_use_football_stats(client, session):
    rma = Team(sport="football", league="laliga", name="Real Madrid", short_name="RMA")
    bar = Team(sport="football", league="laliga", name="FC Barcelona", short_name="BAR")
    session.add_all([rma, bar])
    session.flush()
    vini = Player(name="Vinícius Júnior", position="F", team_id=rma.id)
    g = Game(sport="football", league="laliga", start_time=NOW + timedelta(days=1), home_team_id=rma.id,
             away_team_id=bar.id, status="scheduled")
    session.add_all([vini, g])
    session.flush()
    session.add_all(Odds(game_id=g.id, market=m, player_id=vini.id, line=0.5, side=side, bookmaker="Kirolbet",
                         price=2.0, fetched_at=NEW)
                    for m in ("player_assists", "player_cards", "player_threes") for side in ("over", "under"))
    session.commit()
    props = client.get(f"/api/players/{vini.id}/props").json()["props"]
    # "player_assists" de fútbol es "assists", no "ast"; los mercados NBA no salen
    assert [(p["market"], p["stat"]) for p in props] == [("player_assists", "assists"), ("player_cards", "cards")]


def test_player_props_tie_picks_the_main_line(client, session):
    # una sola casa con 1.5 goles @2.75 y hat-trick 2.5 @7.0: sale la línea principal, no la alternativa
    rma = Team(sport="football", league="laliga", name="Real Madrid", short_name="RMA")
    bar = Team(sport="football", league="laliga", name="FC Barcelona", short_name="BAR")
    session.add_all([rma, bar])
    session.flush()
    p = Player(name="Kylian Mbappé", position="F", team_id=rma.id)
    g = Game(sport="football", league="laliga", start_time=NOW + timedelta(days=1), home_team_id=rma.id,
             away_team_id=bar.id, status="scheduled")
    session.add_all([p, g])
    session.flush()
    session.add_all(Odds(game_id=g.id, market="player_goals", player_id=p.id, line=line, side="over",
                         bookmaker="Paf", price=price, fetched_at=NEW) for line, price in ((2.5, 7.0), (1.5, 2.75)))
    session.commit()
    assert [x["line"] for x in client.get(f"/api/players/{p.id}/props").json()["props"]] == [1.5]


def test_2up_uses_the_1x2_fair_price_and_never_arbitrage(client, data, session):
    # 2Up de bwin: sin consenso propio; la cuota justa sale del 1X2 del mismo partido (Kirolbet, Winamax, Pinnacle)
    session.add_all(Odds(game_id=data["football"], market="h2h_2up", line=None, side=side, bookmaker="LeoVegas",
                         price=price, fetched_at=NEW) for side, price in (("home", 2.60), ("draw", 3.30), ("away", 9.0)))
    session.commit()
    markets = client.get(f"/api/games/{data['football']}/odds").json()["markets"]
    assert [m["market"] for m in markets] == ["h2h", "h2h_2up"]
    two_up = markets[1]
    h2h_fair = {s["side"]: s["fair_prob"] for s in markets[0]["sides"]}
    assert two_up["n_books"] == 3 and two_up["arbitrage"] is None  # 2.60 + 9.0 en el 2Up no es una surebet
    assert {s["side"]: s["fair_prob"] for s in two_up["sides"]} == h2h_fair
    bets = client.get("/api/value-bets", params={"min_ev": 0, "sport": "football"}).json()
    home = next(b for b in bets if b["market"] == "h2h_2up" and b["side"] == "home")
    assert home["bookmaker"] == "LeoVegas" and home["ev"] == pytest.approx(h2h_fair["home"] * 2.60 - 1)
    assert not [a for a in client.get("/api/arbitrage").json() if a["market"] == "h2h_2up"]


def test_2up_without_a_fresh_1x2_has_no_fair_price(client, data, session):
    session.add_all(Odds(game_id=data["football"], market="h2h_2up", line=None, side=side, bookmaker="LeoVegas",
                         price=2.6, fetched_at=NEW + timedelta(minutes=30)) for side in ("home", "draw", "away"))
    session.commit()
    two_up = client.get(f"/api/games/{data['football']}/odds").json()["markets"][1]
    assert two_up["n_books"] == 0 and all(s["fair_prob"] is None for s in two_up["sides"])

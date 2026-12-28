from datetime import UTC, datetime, timedelta

from bet321 import board_api
from tests.test_card import _pick

SOON = (datetime.now(UTC) + timedelta(hours=5)).isoformat()


def _analysis(i, line=8.5, side="over", price=1.92, is_pick=True):
    a = _pick()
    a["game"] = {**a["game"], "id": 1, "sport": "nba", "start_time": SOON}
    a["player"] = {"id": i, "name": f"Jugador {i}"}
    a |= {"line": line, "side": side, "price": price, "sharp_prob": 0.6,
          "rates": [["L5", 4, 5], ["L10", 9, 10], ["L20", 17, 20], ["H2H", 1, 2], ["Temporada", 15, 18]], "strip": [True] * 10, "alternatives": [],
          "cards": [{"split": "L10", "text": "10 partidos seguidos", "hits": 10, "n": 10, "strip": [True] * 10},
                    {"split": "H2H", "text": "1 de 2", "hits": 1, "n": 2, "strip": [True, False]}]}
    return a, 20 if is_pick else 3


def test_props_main_line_detail_and_insights(client, monkeypatch):
    board_api._cache.clear()
    rows = [_analysis(1, 8.5, price=1.95), _analysis(1, 12.5, price=3.4), _analysis(1, 8.5, "under", 1.85)]
    monkeypatch.setattr(board_api, "prop_rows", lambda s, sport, within: iter(rows))
    monkeypatch.setattr(board_api, "find_team_picks", lambda s, **kw: [])
    main = client.get("/api/props?sport=nba").json()
    assert {(r["line"], r["side"]) for r in main} == {(8.5, "over"), (8.5, "under")}  # la línea más equilibrada
    assert len(client.get("/api/props?sport=nba&alt_lines=true").json()) == 3
    detail = client.get(f"/api/props/{main[0]['key']}?sport=nba").json()
    assert len(detail["lines"]) == 3 and detail["insights"][0]["split"] == "L10"
    assert client.get("/api/props/nope?sport=nba").status_code == 404
    insights = client.get("/api/insights?sport=nba").json()
    assert {c["split"] for c in insights} == {"L10"}  # el H2H de 2 partidos no llega al mínimo de 5
    assert client.get("/api/picks").json() == []  # sin picks enviados no hay nada: la web enseña los de Discord
    assert client.get("/api/bankroll").json()["summary"]["bank"] == 100.0


def test_pick_badge_is_only_for_published_picks_and_never_for_the_vip(session, monkeypatch):
    from bet321.models import Game, PickLog, Player, Team

    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"), Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=datetime.now(UTC), home_team_id=1, away_team_id=2, status="scheduled"))
    session.add_all([Player(id=i, team_id=1, name=f"P{i}") for i in (1, 2, 3)])
    session.flush()
    rows = [_analysis(i) for i in (1, 2, 3)]
    session.add_all([PickLog(key=f"pick:1:{i}", sent_at=datetime.now(UTC), game_id=1, sport="nba", market=rows[0][0]["market"], player_id=i, side="over",
                             line=8.5, title="x", bookmaker="Paf", price=1.9, prob=0.55, units=1.0, stake=0.0, vip=i == 2) for i in (1, 2)])  # fmt: skip
    session.commit()
    monkeypatch.setattr(board_api, "prop_rows", lambda s, sport, within: iter(rows))
    assert [r["is_pick"] for r in board_api._compute(session, "nba")] == [True, False, False]  # publicado, VIP y sin publicar
    board_api._cache.clear()


def test_media_logos_and_nba_photos(client, session):
    from bet321.models import Player, Team

    nba = Team(sport="nba", league="nba", name="San Antonio Spurs", short_name="SAS", external_ids={})
    fc = Team(sport="football", league="laliga", name="Villarreal", short_name="VIL", external_ids={"espn": "102"})
    session.add_all([nba, fc])
    session.flush()
    session.add_all([Player(name="Wemby", team_id=nba.id, external_ids={"espn": "5104157"}),
                     Player(name="Gerard", team_id=fc.id, external_ids={"espn": "1"})])  # fmt: skip
    session.commit()
    m = client.get("/api/media").json()
    assert m["teams"][str(nba.id)].endswith("/teamlogos/nba/500/sa.png")
    assert m["teams"][str(fc.id)].endswith("/teamlogos/soccer/500/102.png")
    assert list(m["players"].values()) == ["https://a.espncdn.com/i/headshots/nba/players/full/5104157.png"]


def test_espn_ids_for_live_bar(session):
    from bet321.models import Player, Team

    fc = Team(sport="football", league="ucl", name="Arsenal", short_name="ARS", external_ids={})
    session.add(fc)
    session.flush()
    gk = Player(name="Gyökeres", team_id=fc.id, external_ids={"espn": "258906"})
    session.add(gk)
    session.commit()
    game = {"sport": "football", "league": "ucl", "external_ids": {"espn": "401915367"}}
    assert board_api._espn(session, {"game": game, "player": {"id": gk.id}}) == {"event": "401915367", "player": "258906", "league": "ucl"}
    nba = {"sport": "nba", "league": "nba", "external_ids": {"espn": "9"}}
    assert board_api._espn(session, {"game": nba, "player": {"id": gk.id}}) == {"event": "9", "player": "258906"}
    team = {"game": game, "player": None, "market": "totals", "bet_side": "over", "bet_line": 2.5}
    assert board_api._espn(session, team) == {"event": "401915367", "player": None, "league": "ucl",
                                              "bet": {"market": "totals", "side": "over", "line": 2.5}}  # fmt: skip
    assert board_api._espn(session, {"game": {**game, "external_ids": {}}, "player": None}) is None


def test_picks_are_the_sent_ones_with_sent_and_current_prices(client, session, monkeypatch):
    from bet321.models import Game, Odds, PickLog, Player, Team

    board_api._cache.clear()
    monkeypatch.setattr(board_api, "prop_rows", lambda s, sport, within: iter([_analysis(1, 8.5, price=1.95)]))
    monkeypatch.setattr(board_api, "find_team_picks", lambda s, **kw: [])
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    start, sent, seen = datetime.now(UTC) + timedelta(hours=5), datetime(2026, 12, 10, 13, 2), datetime(2026, 12, 10, 16)
    session.add_all([Game(id=1, sport="nba", league="nba", home_team_id=1, away_team_id=2, start_time=start,
                          status="scheduled", external_ids={"espn": "401"}),
                     Player(id=1, name="Jugador 1", team_id=1, external_ids={}),
                     Player(id=2, name="Jugador 2", team_id=1, external_ids={})])  # fmt: skip
    session.flush()
    log = {"sent_at": sent, "game_id": 1, "sport": "nba", "side": "over", "line": 8.5, "bookmaker": "Winamax", "price": 1.92,
               "prob": 0.6, "units": 1.0, "stake": 1.0}
    session.add_all([PickLog(key="pick:1:1", market="player_points", player_id=1, title="t", bet="+8,5 puntos", **log),
                     PickLog(key="pick:1:2", market="player_rebounds", player_id=2, title="t", bet="+8,5 rebotes", **log),
                     PickLog(key="pick:1:3", market="player_assists", player_id=2, title="t", withdrawn_at=sent, **log),
                     PickLog(key="pick:1:4", market="player_threes", player_id=2, title="Jugador 2 · Más de 8.5", bet="+8,5 triples Jugador 2",
                             withdrawn_at=sent, **log),
                     PickLog(key="team:1", market="team_totals", player_id=None, title="Thunder +110,5", **log),
                     Odds(game_id=1, market="player_points", side="over", player_id=1, line=8.5, bookmaker="Winamax",
                          price=1.8, fetched_at=seen),
                     Odds(game_id=1, market="player_assists", side="over", player_id=2, line=8.5, bookmaker="Winamax",
                          price=1.6, fetched_at=seen),
                     Odds(game_id=1, market="player_threes", side="over", player_id=2, line=8.5, bookmaker="Winamax",
                          price=1.9, fetched_at=seen - timedelta(hours=1)),  # ya no sale en la última descarga
                     Odds(game_id=1, market="player_threes", side="over", player_id=2, line=8.5, bookmaker="Paf",
                          price=1.7, fetched_at=seen)])  # fmt: skip
    session.commit()
    picks = {p["market"]: p for p in client.get("/api/picks").json()}
    full, bare, low, gone, team = (picks[m] for m in ("player_points", "player_rebounds", "player_assists", "player_threes", "team_totals"))
    assert len({p["id"] for p in picks.values()}) == 5  # el de PickLog: la web lo cruza con las apuestas de cada uno
    assert len(picks) == 5 and full["withdrawn"] is None  # 18/12: los retirados también salen, con su cuota de salida
    assert low["withdrawn"] == {"price": 1.6, "star": None} and low["price"] == 1.92 and low["books"][0]["price"] == 1.6
    assert gone["withdrawn"] == {"price": None, "star": None} and gone["price"] == 1.92 and gone["url"] is None
    assert gone["label"] == "Más de 8.5"  # sin repetir el nombre del jugador
    assert [b["bookmaker"] for b in gone["books"]] == ["Paf"]  # la cuota vieja de la casa que la quitó, fuera
    assert team["espn"]["bet"] == {"market": "team_totals", "side": "over", "line": 8.5}  # sin fila en caché (13/12)
    assert full["sent"] == {"bookmaker": "Winamax", "price": 1.92, "at": "2026-12-10T13:02:00+00:00"}
    assert full["price"] == 1.92 and full["key"] and full["rates"]["L10"] == [9, 10]  # análisis de la caché
    assert full["books"][0] | {"url": None} == {"bookmaker": "Winamax", "price": 1.8, "url": None,
                                                 "at": "2026-12-10T16:00:00+00:00"}  # fmt: skip
    assert bare["label"] == "+8,5 rebotes" and bare["rates"] == {} and bare["books"] == []  # sin fila: lo de PickLog



def test_a_pick_whose_line_is_gone_keeps_its_rates_and_reasons(client, session, monkeypatch):
    from bet321.injuries_api import list_injuries
    from bet321.models import Game, Injury, PickLog, Player, PlayerGameStats, Team

    board_api._cache.clear()
    monkeypatch.setattr(board_api, "prop_rows", lambda s, sport, within: iter([]))  # ya no la da ninguna casa
    monkeypatch.setattr(board_api, "find_team_picks", lambda s, **kw: [])
    now = datetime.now(UTC).replace(tzinfo=None)
    session.add_all([Team(id=i, sport="nba", league="nba", name=n, short_name=n, external_ids={}) for i, n in ((1, "A"), (2, "B"))])
    session.flush()
    session.add_all([Player(id=1, name="Jugador 1", team_id=1, external_ids={}), Player(id=2, name="La estrella", team_id=1, external_ids={})])
    session.add(Game(id=99, sport="nba", league="nba", home_team_id=1, away_team_id=2, start_time=now + timedelta(hours=5), status="scheduled", external_ids={}))
    for n in range(1, 13):
        session.add(Game(id=n, sport="nba", league="nba", home_team_id=1, away_team_id=2, start_time=now - timedelta(days=2 * n),
                         status="final", home_score=100, away_score=90, external_ids={}))  # fmt: skip
        session.flush()
        for pid, pts in ((1, 10), (2, 30)):
            session.add(PlayerGameStats(game_id=n, player_id=pid, team_id=1, minutes=30, stats={"pts": pts, "reb": 1, "ast": 1}))
    session.add(Injury(sport="nba", player_id=2, team_id=1, status="Out", comment="Rodilla", reported_at=now, source="espn"))
    session.add(PickLog(key="pick:99:1", game_id=99, sport="nba", market="player_points", player_id=1, title="Jugador 1 · Menos de 15.5", side="under",
                        line=15.5, bookmaker="Winamax", price=1.8, prob=0.6, units=1.0, stake=1.0, sent_at=now))  # fmt: skip
    session.commit()
    [p] = client.get("/api/picks").json()
    assert p["rates"]["L10"] == [10, 10] and p["label"] == "Menos de 15.5" and p["price"] == 1.8
    assert p["cons"][0] == "Hoy falta La estrella: le toca hacer más."
    assert p["key"] is None  # sin enlace a una prop que ya no está
    [inj] = list_injuries(session)
    assert (inj["minutes"], inj["points"]) == (30.0, 30.0)


def test_live_keeps_the_picks_of_started_games(client, session):
    from bet321.models import Game, PickLog, Player, Team

    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    now = datetime.now(UTC)

    def game(i, hours, espn="401"):
        return Game(id=i, sport="nba", league="nba", home_team_id=1, away_team_id=2, start_time=now + timedelta(hours=hours),
                    status="scheduled", external_ids={"espn": espn} if espn else {})

    session.add_all([game(1, -1), game(2, -1, None), game(3, -13), game(4, 13), game(5, 3),
                     Player(id=1, name="Luka", team_id=1, external_ids={"espn": "77"})])  # fmt: skip
    session.flush()
    log = {"sent_at": now, "game_id": 1, "sport": "nba", "side": "over", "line": 29.5, "bookmaker": "Winamax", "price": 1.9,
           "prob": 0.6, "units": 1.0, "stake": 1.0}  # fmt: skip
    session.add_all([PickLog(key="a", market="player_points", stat="pts", player_id=1, title="Luka · Más de 29.5", **log),
                     PickLog(key="b", market="totals", player_id=None, title="Más de 29.5", result="win", vip=True, **log)])
    session.commit()
    assert client.get("/api/picks").json() == []  # ya ha empezado
    live = client.get("/api/live").json()
    assert [g["id"] for g in live["games"]] == [1, 5]  # con id de ESPN y a menos de 12 h
    luka, total = live["picks"]
    assert luka["espn"] == {"event": "401", "player": "77"} and luka["stat"] == "pts" and luka["label"] == "Más de 29.5"
    assert luka["result"] is None and total["result"] == "win"
    assert total["espn"]["bet"] == {"market": "totals", "side": "over", "line": 29.5}


def test_bankroll_brings_every_pick_so_the_chart_ends_at_the_total(client, session):
    from bet321.models import Game, PickLog, Team

    now = datetime.now(UTC).replace(tzinfo=None)
    session.add_all([Team(id=i, sport="nba", league="nba", name=f"T{i}", short_name=f"T{i}") for i in (1, 2)])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=now, home_team_id=1, away_team_id=2, status="final"))
    session.flush()
    session.add_all([PickLog(key=f"k{i}", game_id=1, side="over", sport="nba", title=f"P{i}", market="x", bookmaker="Paf", price=2.0, prob=0.5, units=1.0, stake=0.0,
                             result="win", sent_at=now, settled_at=now) for i in range(201)])  # fmt: skip
    session.commit()
    body = client.get("/api/bankroll").json()
    assert len(body["picks"]) == body["system"]["picks"] == 201


def test_bankroll_says_the_nba_day_the_game_and_the_team_of_each_pick(client, session):
    from bet321.models import Game, PickLog, Player, PlayerGameStats, Team

    session.add_all([Team(id=i, sport="nba", league="nba", name=f"T{i}", short_name=f"T{i}") for i in (1, 2, 3)])
    session.flush()
    session.add(Player(id=5, team_id=3, name="Traspasado"))  # ahora está en otro equipo
    session.add(Game(id=1, sport="nba", league="nba", start_time=datetime(2026, 12, 27, 1), home_team_id=1, away_team_id=2, status="final",
                     home_score=110, away_score=100, external_ids={"espn": "401"}))  # 2:00 del 27 en Madrid: jornada del 26
    session.flush()
    session.add(PlayerGameStats(player_id=5, game_id=1, team_id=2, stats={"pts": 12}))
    pick = {"game_id": 1, "sport": "nba", "bookmaker": "Paf", "price": 2.0, "prob": 0.5, "units": 1.0, "stake": 0.0, "sent_at": datetime(2026, 12, 26, 18)}
    session.add_all([PickLog(key="a", player_id=5, market="player_points", side="over", line=8.5, title="Traspasado · Más de 8.5", **pick),
                     PickLog(key="b", market="spreads", side="home", line=-3.5, title="T1 – T2 · T1 -3.5", **pick),
                     PickLog(key="c", market="totals", side="over", line=200.5, title="T1 – T2 · Más de 200.5", **pick)])  # fmt: skip
    session.commit()
    a, b, c = sorted(client.get("/api/bankroll").json()["picks"], key=lambda p: p["id"])
    assert a["day"] == "2026-12-26" and a["player"] == {"id": 5, "name": "Traspasado"} and a["label"] == "Más de 8.5"
    assert (a["team"], b["team"], c["team"]) == (2, 1, None)  # el del partido, el de la apuesta y los dos
    assert a["game"]["score"] == [110, 100] and a["game"]["espn"] == "401" and b["player"] is None

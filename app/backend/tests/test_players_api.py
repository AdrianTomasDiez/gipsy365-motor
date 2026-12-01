from datetime import UTC, datetime, timedelta

import pytest

from bet321.models import Game, Player, PlayerGameStats, Team


@pytest.fixture
def data(session):
    phi = Team(sport="nba", league="nba", name="Philadelphia 76ers", short_name="PHI")
    bos = Team(sport="nba", league="nba", name="Boston Celtics", short_name="BOS")
    session.add_all([phi, bos])
    session.flush()
    maxey = Player(name="Tyrese Maxey", position="G", team_id=phi.id)
    free_agent = Player(name="Max Strus", position="F", team_id=None)
    doncic = Player(name="Luka Dončić", position="G", team_id=None)
    session.add_all([maxey, free_agent, doncic])
    session.flush()
    home_game = Game(
        sport="nba", league="nba", start_time=datetime(2026, 11, 1, 23, tzinfo=UTC),
        home_team_id=phi.id, away_team_id=bos.id, status="final", home_score=110, away_score=100,
    )
    away_game = Game(
        sport="nba", league="nba", start_time=datetime(2026, 11, 5, 0, 30, tzinfo=UTC),
        home_team_id=bos.id, away_team_id=phi.id, status="final", home_score=120, away_score=115,
    )
    scheduled = Game(
        sport="nba", league="nba", start_time=(datetime.now(UTC) + timedelta(days=3)).replace(microsecond=0),
        home_team_id=bos.id, away_team_id=phi.id, status="scheduled", home_score=None, away_score=None,
    )
    session.add_all([home_game, away_game, scheduled])
    session.flush()
    session.add_all([
        PlayerGameStats(player_id=maxey.id, game_id=g.id, team_id=phi.id, minutes=36.5, stats={"pts": pts})
        for g, pts in [(home_game, 30), (away_game, 25)]
    ])
    session.commit()
    return {"phi": phi.id, "bos": bos.id, "maxey": maxey.id, "free_agent": free_agent.id,
            "home_game": home_game.id, "away_game": away_game.id, "scheduled": scheduled.id}


def test_search_ignores_accents(client, data):
    for term in ["doncic", "DONČIĆ"]:
        r = client.get("/api/players", params={"search": term})
        assert [p["name"] for p in r.json()] == ["Luka Dončić"]


def test_search_case_insensitive(client, data):
    r = client.get("/api/players", params={"search": "MAX"})
    assert r.status_code == 200
    body = r.json()
    assert [p["name"] for p in body] == ["Max Strus", "Tyrese Maxey"]
    assert body[0]["team"] is None
    assert body[1]["team"] == {"id": data["phi"], "name": "Philadelphia 76ers", "short_name": "PHI"}
    assert [p["sport"] for p in body] == ["nba", "nba"]

    assert [p["name"] for p in client.get("/api/players", params={"search": "maxey"}).json()] == ["Tyrese Maxey"]
    assert len(client.get("/api/players", params={"limit": 1}).json()) == 1
    assert client.get("/api/players", params={"limit": 101}).status_code == 422


def test_get_player(client, data):
    r = client.get(f"/api/players/{data['maxey']}")
    assert r.status_code == 200
    assert r.json()["name"] == "Tyrese Maxey"


def test_404s(client, data):
    assert client.get("/api/players/9999").status_code == 404
    assert client.get("/api/players/9999/games").status_code == 404


def test_player_games(client, data):
    r = client.get(f"/api/players/{data['maxey']}/games")
    assert r.status_code == 200
    body = r.json()
    assert body["player"]["id"] == data["maxey"]
    away, home = body["games"]  # el más reciente primero; el programado no tiene stats
    assert away["game_id"] == data["away_game"]
    assert away["home"] is False
    assert away["opponent"] == {"id": data["bos"], "short_name": "BOS"}
    assert (away["team_score"], away["opponent_score"]) == (115, 120)
    assert away["date"] == "2026-11-05T00:30:00+00:00"
    assert away["season"] == "2026-27"
    next_game = body["next_game"]
    assert next_game["game_id"] == data["scheduled"]
    assert next_game["home"] is False
    assert next_game["opponent"] == {"id": data["bos"], "short_name": "BOS"}
    assert home["game_id"] == data["home_game"]
    assert home["home"] is True
    assert home["opponent"] == {"id": data["bos"], "short_name": "BOS"}
    assert (home["team_score"], home["opponent_score"]) == (110, 100)
    assert home["minutes"] == 36.5
    assert home["stats"] == {"pts": 30}

    limited = client.get(f"/api/players/{data['maxey']}/games", params={"limit": 1}).json()
    assert [g["game_id"] for g in limited["games"]] == [data["away_game"]]


def test_player_without_games(client, data):
    r = client.get(f"/api/players/{data['free_agent']}/games")
    assert r.json() == {"player": {"id": data["free_agent"], "name": "Max Strus", "position": "F", "team": None,
                                   "sport": "nba"},
                        "games": [], "next_game": None}


@pytest.fixture
def football(session):
    rma = Team(sport="football", league="laliga", name="Real Madrid", short_name="RMA")
    bar = Team(sport="football", league="laliga", name="FC Barcelona", short_name="BAR")
    session.add_all([rma, bar])
    session.flush()
    mbappe = Player(name="Kylian Mbappé", position="F", team_id=rma.id)
    session.add(mbappe)
    session.flush()
    # agosto abre la 2026-27; julio aún es la 2025-26 (en NBA ambos serían 2025-26)
    aug = Game(sport="football", league="laliga", start_time=datetime(2026, 8, 20, 19, tzinfo=UTC),
               home_team_id=rma.id, away_team_id=bar.id, status="final", home_score=2, away_score=1)
    may = Game(sport="football", league="ucl", start_time=datetime(2026, 5, 30, 19, tzinfo=UTC),
               home_team_id=bar.id, away_team_id=rma.id, status="final", home_score=0, away_score=0)
    session.add_all([aug, may])
    session.flush()
    session.add_all([
        PlayerGameStats(player_id=mbappe.id, game_id=aug.id, team_id=rma.id, minutes=None,
                        stats={"goals": 2, "assists": 0, "starter": True}),
        PlayerGameStats(player_id=mbappe.id, game_id=may.id, team_id=rma.id, minutes=90.0,
                        stats={"goals": 0, "assists": 1, "starter": True}),
    ])
    session.commit()
    return {"mbappe": mbappe.id, "aug": aug.id, "may": may.id}


def test_search_filters_by_sport(client, data, football):
    assert [p["name"] for p in client.get("/api/players", params={"search": "m"}).json()] == [
        "Kylian Mbappé", "Max Strus", "Tyrese Maxey"]
    body = client.get("/api/players", params={"search": "m", "sport": "football"}).json()
    assert [(p["name"], p["sport"]) for p in body] == [("Kylian Mbappé", "football")]
    nba = client.get("/api/players", params={"search": "m", "sport": "nba"}).json()
    assert [p["name"] for p in nba] == ["Max Strus", "Tyrese Maxey"]  # sin equipo cuenta como NBA


def test_football_player_games(client, football):
    body = client.get(f"/api/players/{football['mbappe']}/games").json()
    assert body["player"]["sport"] == "football"
    aug, may = body["games"]
    assert (aug["game_id"], aug["season"], aug["minutes"]) == (football["aug"], "2026-27", None)
    assert aug["stats"] == {"goals": 2, "assists": 0, "starter": True}
    assert (may["season"], may["home"], may["opponent"]["short_name"]) == ("2025-26", False, "BAR")
    limited = client.get(f"/api/players/{football['mbappe']}/games", params={"limit": 1}).json()
    assert [g["game_id"] for g in limited["games"]] == [football["aug"]]

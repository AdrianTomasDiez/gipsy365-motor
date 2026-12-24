from datetime import UTC, datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient

from bet321 import odds_sync_api
from bet321.collectors.odds import (
    _name_key,
    event_rows,
    link_football,
    link_nba,
    pace_ok,
    prop_rows,
)
from bet321.models import Game, Team


def _event(markets, home="Real Madrid", away="Atlético Madrid"):
    return {
        "id": "ev1", "sport_key": "soccer_spain_la_liga", "commence_time": "2026-11-29T20:00:00Z",
        "home_team": home, "away_team": away,
        "bookmakers": [{"key": "betfair_ex_eu", "title": "Betfair", "last_update": "2026-11-28T10:00:00Z", "markets": markets}],
    }  # fmt: skip


def test_h2h_with_draw_and_totals():
    rows = event_rows(_event([
        {"key": "h2h", "outcomes": [
            {"name": "Atlético Madrid", "price": 3.4}, {"name": "Real Madrid", "price": 2.1}, {"name": "Draw", "price": 3.5},
        ]},
        {"key": "totals", "outcomes": [{"name": "Over", "price": 1.9, "point": 2.5}, {"name": "Under", "price": 1.95, "point": 2.5}]},
        {"key": "h2h_lay", "outcomes": [{"name": "Real Madrid", "price": 2.2}]},  # exchange: se descarta
    ]))  # fmt: skip
    got = {(r["market"], r["side"], r["line"], r["price"]) for r in rows}
    assert got == {
        ("h2h", "away", None, 3.4), ("h2h", "home", None, 2.1), ("h2h", "draw", None, 3.5),
        ("totals", "over", 2.5, 1.9), ("totals", "under", 2.5, 1.95),
    }  # fmt: skip
    assert {r["bookmaker"] for r in rows} == {"Betfair Exchange"} and all(r["player"] is None for r in rows)


def test_spreads_store_home_line_on_both_sides():
    rows = event_rows(_event([{"key": "spreads", "outcomes": [
        {"name": "Boston Celtics", "price": 1.91, "point": 4.5},
        {"name": "Philadelphia 76ers", "price": 1.91, "point": -4.5},
    ]}], home="Philadelphia 76ers", away="Boston Celtics"))  # fmt: skip
    assert {(r["side"], r["line"]) for r in rows} == {("home", -4.5), ("away", -4.5)}


def test_props_skip_unmatched_players():
    event = _event([{"key": "player_threes", "outcomes": [
        {"name": "Over", "description": "Luka Dončić", "price": 1.8, "point": 3.5},
        {"name": "Under", "description": "Luka Dončić", "price": 2.0, "point": 3.5},
        {"name": "Over", "description": "Nobody Known", "price": 1.9, "point": 0.5},
    ]}], home="Los Angeles Lakers", away="Boston Celtics")  # fmt: skip
    rows, unmatched = prop_rows(event, {_name_key("Luka Dončić"): 7})
    assert unmatched == {"Nobody Known"}
    assert [(r["player_id"], r["side"], r["line"]) for r in rows] == [(7, "over", 3.5), (7, "under", 3.5)]
    assert "player" not in rows[0]


def test_player_names_match_however_the_book_writes_them():
    for book, ours in (("Trey Murphy", "Trey Murphy III"), ("Day Ron Sharpe", "Day'Ron Sharpe"), ("P.J. Washington Jr.", "P.J. Washington"),
                       ("Kevin Porter", "Kevin Porter Jr."), ("Nicolas Claxton", "Nic Claxton"), ("Egor Denim", "Egor Dëmin")):  # fmt: skip
        assert _name_key(book) == _name_key(ours)
    assert _name_key("Jalen Williams") != _name_key("Jaylin Williams")


def test_link_nba_by_folded_names_and_time_window(session):
    home = Team(sport="nba", league="nba", name="Los Angeles Clippers", short_name="LAC", external_ids={})
    away = Team(sport="nba", league="nba", name="Boston Celtics", short_name="BOS", external_ids={})
    session.add_all([home, away])
    session.flush()
    game = Game(sport="nba", league="nba", status="scheduled", start_time=datetime(2026, 11, 29, 3, 30, tzinfo=UTC),
                home_team_id=home.id, away_team_id=away.id, external_ids={"nba": "0022600001"})  # fmt: skip
    session.add(game)
    session.commit()
    ev = {"id": "abc", "home_team": "Los Angeles Clippers", "away_team": "Boston Celtics", "commence_time": "2026-11-29T03:40:00Z"}
    far = ev | {"id": "far", "commence_time": "2026-11-30T03:40:00Z"}
    assert link_nba(session, [ev, far]) == {"abc": game}
    session.commit()
    session.refresh(game)
    assert game.external_ids == {"nba": "0022600001", "oddsapi": "abc"}


def test_link_football_is_idempotent(session):
    ev = _event([])
    first = link_football(session, [ev], "laliga")["ev1"]
    session.commit()
    assert link_football(session, [ev | {"commence_time": "2026-11-29T21:00:00Z"}], "ucl")["ev1"].id == first.id
    teams = session.query(Team).filter_by(sport="football").all()
    assert sorted(t.name for t in teams) == ["Atlético Madrid", "Real Madrid"] and {t.league for t in teams} == {"laliga"}
    assert first.start_time.hour == 21


def test_refresh_props_errors(session, monkeypatch):
    client = TestClient(FastAPI(routes=odds_sync_api.router.routes))
    t = Team(sport="football", league="laliga", name="X", short_name="X", external_ids={})
    session.add(t)
    session.flush()
    game = Game(sport="football", league="laliga", status="scheduled", start_time=datetime.now(UTC),
                home_team_id=t.id, away_team_id=t.id, external_ids={"oddsapi": "e"})  # fmt: skip
    session.add(game)
    session.commit()
    assert client.post("/api/games/999/props/refresh").status_code == 403
    monkeypatch.setenv("ADMIN_TOKEN", "test-secret")
    assert client.post("/api/games/999/props/refresh").status_code == 401
    hdrs = {"X-Admin-Token": "test-secret"}
    assert client.post("/api/games/999/props/refresh", headers=hdrs).status_code == 404
    assert client.post(f"/api/games/{game.id}/props/refresh", headers=hdrs).status_code == 400
    game.sport = "nba"
    session.commit()
    monkeypatch.delenv("ODDS_API_KEY", raising=False)
    assert client.post(f"/api/games/{game.id}/props/refresh", headers=hdrs).status_code == 503


def test_pace_guard():
    day10 = datetime(2026, 11, 10, 9, tzinfo=UTC)  # ritmo: 500 × 10/30 ≈ 167 (+15)
    assert pace_ok(180, 320, day10)
    assert not pace_ok(185, 315, day10)
    assert not pace_ok(300, 29, datetime(2026, 11, 30, tzinfo=UTC))  # menos de MIN_CREDITS
    assert pace_ok(0, 500, datetime(2026, 11, 1, tzinfo=UTC))


def test_link_football_reuses_espn_team_and_game(session):
    # ESPN creó el equipo con su nombre ("Athletic Club") y el partido sin id de The Odds API
    ath = Team(sport="football", league="laliga", name="Athletic Club", short_name="ATH", external_ids={"espn": "93"})
    rma = Team(sport="football", league="laliga", name="Real Madrid", short_name="RMA", external_ids={"espn": "86"})
    session.add_all([ath, rma])
    session.flush()
    game = Game(sport="football", league="laliga", status="scheduled", home_team_id=rma.id, away_team_id=ath.id,
                start_time=datetime(2026, 12, 6, 20, tzinfo=UTC), external_ids={"espn": "1"})
    session.add(game)
    session.flush()
    ev = {"id": "abc", "home_team": "Real Madrid", "away_team": "Athletic Bilbao", "commence_time": "2026-12-06T20:00:00Z"}
    assert link_football(session, [ev], "laliga")["abc"].id == game.id
    assert game.external_ids == {"espn": "1", "oddsapi": "abc"}
    assert session.query(Team).count() == 2

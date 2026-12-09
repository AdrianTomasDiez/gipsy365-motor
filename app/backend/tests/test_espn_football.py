import json
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy import func, select

from bet321.collectors import espn_football as ef
from bet321.models import Game, Player, PlayerGameStats, Team

HERE = Path(__file__).parent
SCOREBOARD = json.loads((HERE / "espn_football_scoreboard.json").read_text(encoding="utf-8"))
SUMMARY = json.loads((HERE / "espn_football_summary.json").read_text(encoding="utf-8"))


def _fake_get(monkeypatch):
    calls = []

    def get(league, path, **params):
        calls.append(path)
        return SCOREBOARD if path == "scoreboard" else SUMMARY

    monkeypatch.setattr(ef, "_get", get)
    return calls


def test_parse_scoreboard():
    final, scheduled = ef.parse_scoreboard(SCOREBOARD)
    assert final["espn_id"] == "401882804" and final["final"]
    assert final["start"] == datetime(2026, 11, 22, 13, tzinfo=UTC)
    assert (final["home"]["name"], final["home_score"], final["away_score"]) == ("Barcelona", 3, 2)
    assert not scheduled["final"] and scheduled["home_score"] is None  # ESPN pone "0" en programados


def test_player_stat_rows():
    rows = {r["name"]: r for r in ef.player_stat_rows(SUMMARY)}
    assert "Pau Cubarsí" not in rows  # suplente sin jugar
    assert rows["Joan García"]["minutes"] == 90 and rows["Joan García"]["position"] == "Goalkeeper"
    # cambiado en el 68' y roja después en el banquillo: cuenta el cambio
    fermin = rows["Fermín López"]
    assert fermin["minutes"] == 68 and fermin["stats"]["goals"] == 1 and fermin["stats"]["starter"]
    olmo = rows["Dani Olmo"]
    assert olmo["minutes"] == 22 and olmo["position"] is None and olmo["stats"]["starter"] is False
    assert set(olmo["stats"]) == {"goals", "assists", "shots", "sot", "fouls", "fouls_drawn", "yellow", "red", "saves", "offsides", "starter"}


def test_minutes_red_card_on_pitch_and_missing_sub():
    red = {"starter": True, "plays": [{"clock": {"displayValue": "45'+2'"}, "redCard": True}]}
    assert ef._minutes(red, 90) == 47
    assert ef._minutes({"subbedIn": True, "plays": []}, 90) is None


def test_team_key_aliases():
    assert ef.team_key("Athletic Club") == ef.team_key("Athletic Bilbao")
    assert ef.team_key("Osasuna") == ef.team_key("CA Osasuna")
    assert ef.team_key("Elche") == ef.team_key("Elche CF")
    assert ef.team_key("Paris Saint-Germain") == ef.team_key("Paris Saint Germain")
    assert ef.team_key("Slovan Bratislava") == ef.team_key("ŠK Slovan Bratislava")
    assert ef.team_key("Bodo/Glimt") == ef.team_key("Bodø/Glimt")
    assert ef.team_key("Real Madrid") != ef.team_key("Real Sociedad")


def test_sync_day_links_existing_game_and_is_idempotent(session, monkeypatch):
    barca = Team(sport="football", league="laliga", name="Barcelona", short_name="Barcelona", external_ids={"oddsapi": "Barcelona"})
    villa = Team(sport="football", league="laliga", name="Villarreal", short_name="Villarreal", external_ids={"oddsapi": "Villarreal"})
    session.add_all([barca, villa])
    session.flush()
    game = Game(sport="football", league="laliga", start_time=datetime(2026, 11, 22, 13, 5, tzinfo=UTC), status="scheduled",
                home_team_id=barca.id, away_team_id=villa.id, external_ids={"oddsapi": "ev1"})
    session.add(game)
    session.commit()

    calls = _fake_get(monkeypatch)
    out = ef.sync_day("laliga", date(2026, 11, 22))
    assert out == {"games": 2, "final": 1, "stats_games": 1, "stats_rows": 4}
    ef.sync_day("laliga", date(2026, 11, 22))
    assert calls.count("summary") == 1  # ya tiene stats: no se vuelve a pedir

    session.expire_all()
    assert session.scalar(select(func.count(Game.id))) == 2  # el de odds + el programado del 5-dic
    g = session.get(Game, game.id)
    assert (g.status, g.home_score, g.away_score) == ("final", 3, 2)
    assert g.external_ids == {"oddsapi": "ev1", "espn": "401882804"}
    assert session.get(Team, barca.id).external_ids == {"oddsapi": "Barcelona", "espn": "83"}
    assert session.scalar(select(func.count(Team.id))) == 3  # + Celta, creado
    assert session.scalar(select(func.count(Player.id))) == 4
    assert session.scalar(select(func.count(PlayerGameStats.id))) == 4

    # upsert: si se fuerza otra pasada con stats distintas se actualizan, sin duplicar
    rows = ef.player_stat_rows(SUMMARY)
    rows[0]["stats"] = rows[0]["stats"] | {"saves": 9}
    ef.save_stats(session, g, rows, {"83": session.get(Team, barca.id)})
    session.commit()
    assert session.scalar(select(func.count(PlayerGameStats.id))) == 4
    gk = session.scalar(select(Player).where(Player.name == "Joan García"))
    assert gk.team_id == barca.id
    assert session.scalar(select(PlayerGameStats).where(PlayerGameStats.player_id == gk.id)).stats["saves"] == 9


def test_lineup_before_kickoff():
    rosters = {"rosters": [{"roster": [{"athlete": {"id": "1"}, "starter": True}, {"athlete": {"id": "2"}, "starter": False}]}]}
    assert ef.lineup(rosters) == {"1": "starter", "2": "bench"}
    assert ef.lineup({"rosters": [{"roster": [{"athlete": {"id": "1"}}]}]}) is None  # aún sin titulares
    assert ef.lineup({}) is None

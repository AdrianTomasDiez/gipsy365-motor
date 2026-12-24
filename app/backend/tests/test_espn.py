import json
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from bet321 import injuries_api
from bet321.collectors import espn
from bet321.models import AlertSent, Injury, Player, Team

SAMPLE = json.loads((Path(__file__).parent / "espn_injuries_sample.json").read_text(encoding="utf-8"))


def _seed(session) -> dict:
    atl = Team(sport="nba", league="nba", name="Atlanta Hawks", short_name="ATL")
    cha = Team(sport="nba", league="nba", name="Charlotte Hornets", short_name="CHA")
    session.add_all([atl, cha])
    session.flush()
    # acentos y puntos distintos a ESPN ("Dennis Schroder", "CJ McCollum")
    players = [Player(name="Jock Landale", team_id=atl.id), Player(name="C.J. McCollum", team_id=atl.id),
               Player(name="Dennis Schröder", team_id=cha.id), Player(name="Moussa Diabaté", team_id=cha.id)]
    session.add_all(players)
    session.commit()
    return {"atl": atl.id, "cha": cha.id, **{p.name: p.id for p in players}}


def test_injury_rows():
    rows, unmatched = espn.injury_rows(SAMPLE, {"jocklandale": 1, "cjmccollum": 2}, {"Atlanta Hawks": 10})
    assert sorted(unmatched) == ["Asa Newell", "Dennis Schroder", "Michael Ajayi", "Moussa Diabate"]
    assert rows[0] == {"sport": "nba", "player_id": 1, "team_id": 10, "status": "Out",
                       "comment": None,  # el ejemplo no trae "details"
                       "reported_at": datetime(2026, 11, 29, 2, 13, tzinfo=UTC), "source": "espn"}
    assert rows[1]["player_id"] == 2


def test_comment_es():
    d = {"type": "Knee", "detail": "Sprain", "side": "Right", "returnDate": "2027-01-07"}
    assert espn.comment_es(d) == "Rodilla (esguince, derecha) · vuelta prevista 07/01"
    assert espn.comment_es({"type": "Illness"}) == "Enfermedad"
    assert espn.comment_es({"type": "Ankle", "detail": "Weird", "side": "Left"}) == "Tobillo (izquierda)"
    assert espn.comment_es({"type": "Unknown"}) is None
    assert espn.comment_es({}) is None


def test_gtd_out_is_questionable():
    gtd = {"status": "Out", "details": {"fantasyStatus": {"abbreviation": "GTD"}}}
    assert espn._status(gtd) == "Questionable"
    assert espn._status({"status": "Out", "details": {"fantasyStatus": {"abbreviation": "OUT"}}}) == "Out"
    assert espn._status({"status": "Day-To-Day", "details": {"fantasyStatus": {"abbreviation": "GTD"}}}) == "Day-To-Day"
    assert espn._status({"status": "Out"}) == "Out"


def test_status_es():
    assert espn.status_es("Out") == "Baja"
    assert espn.status_es("Day-To-Day") == "Duda (día a día)"
    assert espn.status_es("Something New") == "Something New"


def test_injury_report_gives_the_espn_id(session):
    ids = _seed(session)
    link = {"href": "https://www.espn.com/nba/player/_/id/4277847/x"}
    data = {"injuries": [{"injuries": [{"athlete": {"displayName": n, "links": [link]}} for n in ("Jock Landale", "Nadie")]}]}
    espn._save_espn_ids(session, data, {"jocklandale": ids["Jock Landale"]})
    assert session.get(Player, ids["Jock Landale"]).external_ids == {"espn": "4277847"}
    data["injuries"][0]["injuries"][0]["athlete"]["links"] = [{"href": link["href"].replace("4277847", "1")}]
    espn._save_espn_ids(session, data, {"jocklandale": ids["Jock Landale"]})
    assert session.get(Player, ids["Jock Landale"]).external_ids["espn"] == "4277847"  # el que ya tiene no se toca


def test_sync_and_endpoint(session, monkeypatch):
    ids = _seed(session)
    session.add(Injury(sport="nba", player_id=ids["Jock Landale"], team_id=None, status="Out", comment="old",
                       reported_at=datetime(2026, 1, 1, tzinfo=UTC), source="espn"))
    session.commit()
    monkeypatch.setattr(espn.httpx, "get", lambda *a, **k: httpx.Response(200, json=SAMPLE, request=httpx.Request("GET", espn.URL)))

    assert espn.sync_injuries() == {"injuries": 4, "unmatched": 2}
    assert "old" not in session.scalars(select(Injury.comment)).all()  # la fila vieja se sustituye
    changes = session.scalars(select(AlertSent.key).where(AlertSent.key.like("parte:%"))).all()
    assert len(changes) == 3 and not any(k.startswith(f"parte:{ids['Jock Landale']}:") for k in changes)  # él ya estaba de baja
    espn.sync_injuries()
    assert len(session.scalars(select(AlertSent.key)).all()) == 3  # sin cambios no se apunta nada
    monkeypatch.setattr(espn.httpx, "get", lambda *a, **k: httpx.Response(200, json={"injuries": []}, request=httpx.Request("GET", espn.URL)))
    espn.sync_injuries()
    assert sum(":-:" in k for k in session.scalars(select(AlertSent.key))) == 4  # ya no están en el parte
    monkeypatch.setattr(espn.httpx, "get", lambda *a, **k: httpx.Response(200, json=SAMPLE, request=httpx.Request("GET", espn.URL)))
    espn.sync_injuries()

    app = FastAPI()
    app.include_router(injuries_api.router)
    body = TestClient(app).get("/api/injuries").json()
    assert [i["player"]["name"] for i in body] == ["C.J. McCollum", "Jock Landale", "Dennis Schröder", "Moussa Diabaté"]
    assert body[1]["team"] == {"id": ids["atl"], "name": "Atlanta Hawks", "short_name": "ATL"}
    assert body[1]["reported_at"] == "2026-11-29T02:13:00+00:00"
    assert body[3]["status_es"] == "Duda (día a día)"
    assert TestClient(app).get("/api/injuries?sport=football").json() == []

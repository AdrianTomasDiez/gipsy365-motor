from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from bet321 import news_api
from bet321.collectors import rss
from bet321.models import News, Player, Team

SAMPLE = (Path(__file__).parent / "rss_sample.xml").read_bytes()


def test_parse_rss():
    items = rss.parse_rss(SAMPLE)
    assert [i["url"] for i in items] == [
        "https://example.com/tatum-out", "https://example.com/alineacion", "https://example.com/lakers-ganan"
    ]  # el que no tiene fecha se descarta
    assert items[0]["published_at"] == datetime(2026, 11, 29, 5, 56, 3, tzinfo=UTC)  # EST = UTC-5
    assert items[1]["published_at"] == datetime(2026, 11, 29, 9, 14, 39, tzinfo=UTC)
    assert items[0]["summary"] == "Boston will be without its star on Friday ."
    assert items[1]["summary"] == "Mazzulla repite quinteto."


@pytest.mark.parametrize("title,kind", [
    ("Tatum ruled out vs. Lakers", "injury"),
    ("LeBron questionable for Friday", "injury"),
    ("Pedri, baja por LESIÓN muscular", "injury"),
    ("Así está la enfermería", "injury"),
    ("La ALINEACIÓN del Barça ante el Madrid", "lineup"),
    ("Flick da la convocatoria", "lineup"),
    ("Posible once del Atlético", "lineup"),
    ("Los Lakers ganan en Portland", None),
    ("Thunder lose in knockout round", None),
    ("Once again, Curry hits 10 threes", None),
    ("Al Betis se le baja la persiana", None),
    ("Mercado de fichajes: altas y bajas de LaLiga", None),
])  # fmt: skip
def test_classify(title, kind):
    assert rss.classify(title) == kind


@pytest.mark.parametrize("sport,title,entities,kind", [
    ("nba", "Los Lakers ganan en Portland", {"players": [], "teams": [1]}, "news"),
    ("nba", "Tatum, baja por lesión", {"players": [], "teams": []}, "injury"),
    ("nba", "El Unicaja gana en Murcia", {"players": [], "teams": []}, None),  # ni equipo ni jugador de la NBA
    ("nba", "Hawks vs Magic: previa, pronósticos y estadísticas", {"players": [], "teams": [1, 2]}, None),
    ("football", "El Barça gana al Betis", {"players": [], "teams": [1]}, None),  # en fútbol, solo bajas y onces
])  # fmt: skip
def test_keep(sport, title, entities, kind):
    assert rss.keep(sport, title, entities) == kind


@pytest.fixture
def nba_data(session):
    celtics = Team(sport="nba", league="nba", name="Boston Celtics", short_name="BOS")
    blazers = Team(sport="nba", league="nba", name="Portland Trail Blazers", short_name="POR")
    session.add_all([celtics, blazers])
    session.flush()
    tatum = Player(name="Jayson Tatum", team_id=celtics.id)
    session.add(tatum)
    session.commit()
    return celtics, blazers, tatum


def test_entities(session, nba_data):
    celtics, blazers, tatum = nba_data
    index = rss.entity_index(session, "nba")
    assert rss.find_entities(index, "Celtics' Jayson Tatum ruled out") == {"players": [tatum.id], "teams": [celtics.id]}
    # "por" es palabra normal, no la sigla de Portland; los nombres sueltos no casan dentro de otras palabras
    assert rss.find_entities(index, "Baja por lesión de Tatumx") == {"players": [], "teams": []}
    assert rss.find_entities(index, "Los Blazers", "") == {"players": [], "teams": [blazers.id]}


def test_entities_football(session):
    barca = Team(sport="football", league="laliga", name="Barcelona", short_name="Barcelona")
    session.add_all([barca, Team(sport="football", league="ucl", name="Como", short_name="Como")])
    session.commit()
    index = rss.entity_index(session, "football")
    assert rss.find_entities(index, "Así es como juega el Barça") == {"players": [], "teams": [barca.id]}


@pytest.fixture
def fake_feeds(monkeypatch):
    monkeypatch.setattr(rss, "MAX_AGE", timedelta(days=36500))  # la muestra tiene fechas fijas
    monkeypatch.setattr(rss, "FEEDS", [("espndeportes", "nba", "https://ok.test/rss"), ("bad", "nba", "https://bad.test/rss")])

    def get(self, url):
        status = 200 if "ok.test" in url else 500
        return httpx.Response(status, content=SAMPLE, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.Client, "get", get)


def test_sync_news_no_duplicates(session, nba_data, fake_feeds):
    first = rss.sync_news()
    assert first == {"fetched": 3, "new": 2, "by_feed": {"espndeportes/nba": 2, "bad/nba": "error"}}
    assert rss.sync_news()["new"] == 0
    rows = {n.url: n for n in session.query(News)}
    assert set(rows) == {"https://example.com/tatum-out", "https://example.com/alineacion"}
    assert rows["https://example.com/tatum-out"].kind == "injury"
    assert rows["https://example.com/alineacion"].kind == "lineup"


def test_sync_news_waits_for_future_items(session, nba_data, monkeypatch):
    soon = format_datetime(datetime.now(UTC) + timedelta(hours=5))
    feed = f"<rss><item><title>Tatum, baja</title><link>https://example.com/luego</link><pubDate>{soon}</pubDate></item></rss>"
    monkeypatch.setattr(rss, "FEEDS", [("marca", "nba", "https://ok.test/rss")])
    monkeypatch.setattr(httpx.Client, "get", lambda self, url: httpx.Response(200, text=feed, request=httpx.Request("GET", url)))
    assert rss.sync_news() == {"fetched": 1, "new": 0, "by_feed": {"marca/nba": 0}}


def test_news_endpoint(session, nba_data):
    celtics, _, tatum = nba_data
    session.add_all([
        News(source="espndeportes", title="Tatum ruled out", url="https://example.com/tatum-out", kind="injury", sport="nba",
             published_at=datetime(2026, 11, 29, 5, 56, 3), entities={"players": [tatum.id], "teams": [celtics.id]}),
        News(source="as", title="Alineación de los Celtics", url="https://example.com/alineacion", kind="lineup",
             sport="nba", published_at=datetime(2026, 11, 29, 9, 14, 39), entities={"players": [], "teams": []}),
        News(source="as", title="Alineación del Barça", url="https://example.com/barca", kind="lineup",
             sport="football", published_at=datetime(2026, 1, 1), entities={}),
    ])  # fmt: skip
    session.commit()
    app = FastAPI()
    app.include_router(news_api.router)
    with TestClient(app) as client:
        body = client.get("/api/news", params={"sport": "nba"}).json()
        assert [n["url"] for n in body] == ["https://example.com/alineacion", "https://example.com/tatum-out"]
        assert body[1]["published_at"] == "2026-11-29T05:56:03+00:00"
        assert body[1]["players"] == [{"id": tatum.id, "name": "Jayson Tatum"}]
        assert body[1]["teams"] == [{"id": celtics.id, "name": "Boston Celtics", "short_name": "BOS"}]
        assert len(client.get("/api/news").json()) == 3
        assert len(client.get("/api/news", params={"limit": 1}).json()) == 1
        assert client.get("/api/news", params={"limit": 0}).status_code == 422
        assert client.get("/api/news", params={"sport": "tennis"}).status_code == 422

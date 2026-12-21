from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest
from sqlalchemy import select

from bet321.models import AlertSent, Player, Team
from bet321.notify import discord, writer, x_radar, x_replies

SEVEN = datetime(2026, 12, 22, 18, 5, tzinfo=UTC)  # 19:05 en Madrid
FACTS = "Goga Bitadze, de Orlando Magic. Partido de anoche, contra Miami Heat: 6 puntos en 22 minutos."


def tweet(i, text, **more):
    return {"id": f"90{i}", "text": text, "created_at": "2026-12-22T17:40:00.000Z", "public_metrics": {"like_count": 4, "reply_count": 1}, **more}


@pytest.fixture
def radar(session, monkeypatch):
    monkeypatch.setenv("X_BEARER_TOKEN", "x")
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("DISCORD_WEBHOOK_X_REPLIES", "https://discord.test/x")
    session.add_all([Team(id=1, sport="nba", league="nba", name="Orlando Magic", short_name="ORL"), Team(id=2, sport="nba", league="nba", name="Miami Heat", short_name="MIA")])
    session.flush()
    session.add(Player(id=10, team_id=1, name="Goga Bitadze"))
    session.commit()
    out = SimpleNamespace(sent=[], asked=[], deleted=[], tweets=[tweet(1, "Bitadze está muy perdido últimamente @everyone https://t.co/x"), tweet(2, "Vendo picks")], picks=1)
    monkeypatch.setattr(x_replies, "best_picks", lambda s, now: [(SimpleNamespace(player_id=10, stat="pts"), SimpleNamespace(home_team_id=1, away_team_id=2), [], 9)][: out.picks])
    monkeypatch.setattr(x_radar.buffer, "pick_facts", lambda *a: [FACTS])

    def get(url, **kw):
        out.asked.append(kw["params"])
        return out.tweets if isinstance(out.tweets, httpx.Response) else httpx.Response(200, json={"data": out.tweets})

    monkeypatch.setattr(x_radar.httpx, "get", get)
    said = [{"tuit": 0, "jugador": "Goga Bitadze", "respuesta": "Normal, anoche se quedó en 6 puntos y jugó 22 minutos"}, {"tuit": 1, "jugador": "Goga Bitadze", "respuesta": "Pues anoche metió 30 contra los Heat, ojo con él"}]
    monkeypatch.setattr(writer, "_ask", lambda model, prompt, heat, item: said if "tuit" in item else [{"numero": 0, "cierta": True, "pega": 8}, {"numero": 1, "cierta": True, "pega": 9}])
    monkeypatch.setattr(discord, "send_tweet", lambda url, text, images, searches=(), links=(): out.sent.append((text, links)) or "555")
    monkeypatch.setattr(discord, "delete_tweet", lambda url, mid: out.deleted.append(mid) or True)
    return out


def test_shows_the_tweet_with_its_answer_once_and_cleans_it_up(session, radar):
    assert x_radar.send(SEVEN - timedelta(minutes=10)) == 0 and not radar.asked
    assert x_radar.send(SEVEN) == 1 and x_radar.send(SEVEN + timedelta(minutes=2)) == 0 and len(radar.asked) == 1  # cada búsqueda se paga
    text, links = radar.sent[0]
    assert "hace 25 min · 4 me gusta" in text and "💬 Normal, anoche se quedó en 6 puntos" in text and "@everyone" not in text and "t.co" not in text
    assert "metió 30" not in text  # el 30 no está en los datos
    assert links == [("Responder 1", "https://x.com/intent/post?in_reply_to=901&text=Normal%2C%20anoche%20se%20qued%C3%B3%20en%206%20puntos%20y%20jug%C3%B3%2022%20minutos")]
    q = radar.asked[0]
    assert q["max_results"] == 10 and '"Goga Bitadze"' in q["query"] and '(Magic Heat)' in q["query"] and q["start_time"] == "2026-12-22T15:05:00Z"
    x_radar.send(SEVEN + timedelta(hours=6))
    assert radar.deleted == ["555"] and not session.scalar(select(AlertSent.id).where(AlertSent.key.like("xradar:msg:%")))


def test_spends_nothing_without_key_or_picks_and_waits_for_them(radar, monkeypatch):
    radar.picks = 0
    assert x_radar.send(SEVEN) == 0 and not radar.asked
    radar.picks = 1
    assert x_radar.send(SEVEN + timedelta(minutes=30)) == 1
    monkeypatch.delenv("X_BEARER_TOKEN")
    assert x_radar.send(SEVEN + timedelta(hours=3)) == 0 and len(radar.asked) == 1


def test_no_credit_is_told_once(radar):
    radar.tweets = httpx.Response(402, json={"title": "CreditsDepleted"})
    assert x_radar.send(SEVEN) == 0 and x_radar.send(SEVEN + timedelta(minutes=2)) == 0
    assert len(radar.sent) == len(radar.asked) == 1 and "CreditsDepleted" in radar.sent[0][0]


def test_query_fits_and_long_links_lose_the_text():
    q = x_radar.query(["Shai Gilgeous-Alexander", "Nickeil Alexander-Walker"], [("Oklahoma City Thunder", "Minnesota Timberwolves")])
    assert len(q) <= 512 and q.count("(") == q.count(")") and q.endswith("lang:es -is:retweet -is:reply -from:Gipsy365") and "from:Makarrismo" in q
    _, links = x_radar.message([(tweet(1, "hola"), "ñ" * 170)], SEVEN)
    assert links[0][1] == "https://x.com/intent/post?in_reply_to=901"

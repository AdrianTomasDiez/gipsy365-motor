from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from bet321 import tracking
from bet321.models import Player, Team
from bet321.notify import discord, writer, x_answers, x_replies

SEVEN = datetime(2026, 12, 22, 18, 5, tzinfo=UTC)  # 19:05 en Madrid
FACTS = "Goga Bitadze, de Orlando Magic. Partido de anoche, contra Miami Heat: 6 puntos en 22 minutos."
OEMBED = '<blockquote><p lang="es" dir="ltr">Bitadze está <b>muy</b> perdido<br><br>&quot;ojo&quot; @everyone <a href="https://t.co/x">https://t.co/x</a> <a href="https://t.co/y">pic.twitter.com/y</a></p>&mdash; Ana (@ana)</blockquote>'


def dm(i, text, who=None, ago=5):
    return {"id": str(i), "content": text, "author": {"id": who or tracking.OWNER}, "timestamp": (SEVEN - timedelta(minutes=ago)).isoformat()}


@pytest.fixture
def chat(session, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    session.add(Team(id=1, sport="nba", league="nba", name="Orlando Magic", short_name="ORL"))
    session.flush()
    session.add(Player(id=10, team_id=1, name="Goga Bitadze"))
    session.commit()
    out = SimpleNamespace(inbox=[], sent=[], read=[], picks=1, down=False, answer="Normal, anoche se quedó en 6 puntos y jugó 22 minutos")

    def bot(method, path, body=None, files=None):
        if path == "/users/@me/channels":
            assert body == {"recipient_id": tracking.OWNER}
            return httpx.Response(200, json={"id": "77"})
        assert path.startswith("/channels/77/messages")
        if method == "POST":
            out.sent.append(body)
            return httpx.Response(200, json={"id": "1"})
        return httpx.Response(200, json=out.inbox[::-1])  # Discord: lo último primero

    def get(url, **kw):
        out.read.append(kw["params"]["url"])
        return httpx.Response(404, json={}) if kw["params"]["url"].endswith("99999") else httpx.Response(200, json={"html": OEMBED})

    def ask(model, prompt, heat, item):
        if out.down:
            raise httpx.ConnectError("x")
        return [{"tuit": 0, "jugador": "Goga Bitadze", "respuesta": out.answer}] if "tuit" in item else [{"numero": 0, "cierta": True, "pega": 8}]

    monkeypatch.setattr(discord, "_bot", bot)
    monkeypatch.setattr(x_answers.httpx, "get", get)
    monkeypatch.setattr(writer, "_ask", ask)
    monkeypatch.setattr(x_replies, "best_picks", lambda s, now: [(SimpleNamespace(player_id=10, stat="pts"), None, [], 9)][: out.picks])
    monkeypatch.setattr(x_answers.buffer, "pick_facts", lambda *a: [FACTS])
    return out


def test_answers_a_shared_tweet_once(chat):
    chat.inbox = [dm(1, "hola"), dm(2, "https://x.com/i/status/90001", who="555"), dm(3, "https://x.com/i/status/90002", ago=300)]
    assert x_answers.send(SEVEN) == 0 and not chat.read  # ni charla, ni otra gente, ni lo de hace horas
    assert len(chat.sent) == 1 and "Compartir" in chat.sent[0]["content"]  # la bienvenida, una vez
    chat.inbox.append(dm(4, "mira https://twitter.com/ana/status/90003?s=46&t=ab"))
    assert x_answers.send(SEVEN) == 1 and x_answers.send(SEVEN) == 0
    assert chat.read == ["https://x.com/ana/status/90003"] and len(chat.sent) == 2
    sent = chat.sent[1]
    assert sent["content"] == '> Bitadze está muy perdido "ojo" @everyone\n💬 Normal, anoche se quedó en 6 puntos y jugó 22 minutos'
    assert sent["allowed_mentions"] == {"parse": []}  # un «@everyone» ajeno no avisa a nadie
    (button,) = sent["components"][0]["components"]
    assert button["label"] == "Responder" and button["url"].startswith("https://x.com/intent/post?in_reply_to=90003&text=Normal%2C%20anoche")


def test_says_why_there_is_no_answer(chat):
    def reply(i, link):
        chat.inbox = [dm(i, link)]
        assert x_answers.send(SEVEN) == 0
        return chat.sent[-1]["content"]

    assert "no lo puedo leer" in reply(1, "https://x.com/ana/status/99999")
    chat.answer = "Pues anoche metió 30 contra los Heat, ojo con él"  # el 30 no está en los datos
    assert "no pega con ningún pick de hoy. Tengo datos de: Goga Bitadze" in reply(2, "https://x.com/ana/status/90001")
    chat.down = True
    assert "saturada" in reply(3, "https://x.com/ana/status/90001")
    chat.picks = 0
    assert "no hay picks" in reply(4, "https://x.com/ana/status/90001")
    assert all("components" not in m for m in chat.sent)


def test_off_without_ai_and_long_links_lose_the_text(chat, monkeypatch):
    _, buttons = x_answers.message([({"id": "901", "text": "hola"}, "ñ" * 170)])
    assert buttons[0]["url"] == "https://x.com/intent/post?in_reply_to=901"
    monkeypatch.delenv("GEMINI_API_KEY")
    assert x_answers.send(SEVEN) == 0 and not chat.sent

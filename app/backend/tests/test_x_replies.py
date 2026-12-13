from datetime import UTC, datetime

from bet321.db import SessionLocal
from bet321.models import Player
from bet321.notify import discord, x_replies


def test_best_split_picks_the_biggest_jump():
    played = {1, 2, 3}  # la baja jugó 1-3; faltó en 4-6
    rows = [(10, g, 14) for g in (1, 2, 3)] + [(10, g, 22) for g in (4, 5, 6)]  # +8: vale
    rows += [(11, g, 20) for g in (1, 2, 3)] + [(11, g, 25) for g in (4, 5, 6)]  # +5: menos salto
    rows += [(12, g, 2) for g in (1, 2, 3)] + [(12, g, 30) for g in (4, 5)]  # solo 2 partidos sin él
    assert x_replies.best_split(rows, played) == (10, 22.0, 14.0, 3)
    assert x_replies.best_split([(10, g, 9) for g in range(1, 7)], played) is None


def test_text_fits_in_a_tweet():
    t = x_replies.text("Jonathan Kuminga", "Stephen Curry", 21.4, 14.1, 8)
    assert t.startswith("Ojo: sin Stephen Curry, Jonathan Kuminga promedia 21,4 pts (vs 14,1 con él) en 8 partidos")
    assert "Gipsy365" in t and "#" not in t and discord.tweet_len(t) <= discord.TWEET_MAX
    long = x_replies.text("X" * 150, "Y" * 100, 21.4, 14.1, 8)
    assert discord.tweet_len(long) <= discord.TWEET_MAX and "Gipsy365" not in long


def test_send_once_per_absence_and_day(monkeypatch):
    with SessionLocal() as s:
        s.add(Player(id=10, name="Jonathan Kuminga"))
        s.commit()
    mates = [{"id": 100 + i, "name": f"Baja {i}", "played": {1, 2, 3}, "first": datetime(2026, 10, 1, tzinfo=UTC)}
             for i in range(5)]  # fmt: skip
    monkeypatch.setattr(x_replies.bajas, "upcoming", lambda s, now: [(None, 7, m) for m in mates])
    monkeypatch.setattr(x_replies, "_rows", lambda s, t, m, now: [(10, g, 14) for g in (1, 2, 3)] + [(10, g, 22) for g in (4, 5, 6)])
    monkeypatch.setattr(x_replies, "_card", lambda *a: b"png")
    monkeypatch.setenv("DISCORD_WEBHOOK_TWEETS_NBA", "https://example.invalid/hook")
    sent = []
    monkeypatch.setattr(discord, "send_tweet", lambda url, content, images: sent.append((content, images)) or "m1")
    now = datetime(2026, 12, 13, 18, tzinfo=UTC)
    assert x_replies.send(now) == 3  # tope diario
    assert x_replies.send(now) == 0  # no repite
    content, imgs = sent[0]
    assert content.startswith("💬 Para responder a cuentas de NBA (p. ej. cuando anuncien la baja de Baja 0)\n```\n")
    assert imgs == [("baja.png", b"png")]

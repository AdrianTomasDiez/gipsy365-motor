from datetime import UTC, datetime, timedelta

import pytest

from bet321.models import AlertSent, Game, PickLog, Team
from bet321.notify import alerts, buffer, discord

DAY = datetime(2026, 12, 18, tzinfo=UTC)
AFTERNOON = DAY + timedelta(hours=14)  # 15:00 en Madrid


@pytest.fixture
def out(session, monkeypatch):
    """Lo que saldría: hilos publicados, mensajes de Discord borrados y avisos. Nada llega a Buffer ni a Discord."""
    out = {"threads": [], "deleted": [], "notices": []}
    monkeypatch.setenv("BUFFER_API_KEY", "clave")
    monkeypatch.setenv("DISCORD_WEBHOOK_TWEETS_NBA", "https://discord.test/tweets-nba")
    monkeypatch.setattr(buffer, "_send", out["threads"].append)
    monkeypatch.setattr(discord, "delete_tweet", lambda url, mid: out["deleted"].append(mid) or True)
    monkeypatch.setattr(discord, "send_one", lambda url, embed, image=None: out["notices"].append(embed["content"]))
    return out


def _picks(session, monkeypatch, lines=3, start=DAY + timedelta(hours=15), **changes):
    """Un mensaje sin tuitear con 3 picks: uno normal, uno con `changes` y uno de un partido ya empezado. `lines`: de más,
    para llenarlo (picks repetidos del primero)."""
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    for gid, at in ((1, start), (2, DAY + timedelta(hours=13))):
        session.add(Game(id=gid, sport="nba", league="nba", start_time=at, home_team_id=1, away_team_id=2, status="scheduled"))
    base = {"sent_at": DAY, "game_id": 1, "sport": "nba", "market": "player_points", "side": "over", "title": "t",
            "bookmaker": "Winamax", "price": 1.9, "prob": 0.6, "units": 1.0, "stake": 0.0}
    logs = [PickLog(key="a", **base), PickLog(key="b", **{**base, **changes}), PickLog(key="c", **{**base, "game_id": 2})]
    logs += [PickLog(key=f"d{i}", **base) for i in range(lines - 3)]
    session.add_all(logs)
    session.flush()
    ids = [lg.id for lg in logs]
    session.add(AlertSent(key=f"tweet:nba:m1:{','.join(map(str, ids))}", channel="TWEETS_NBA", sent_at=DAY))
    session.commit()
    text = discord.pick_tweet("PICKS NBA (18/12)", [f"🎯 pick {lg.key} {'x' * 18} @ 1.90 (1U)" for lg in logs])
    msg = {"content": f"```\n{text}\n```", "attachments": [{"filename": f"pick{i}.png", "url": str(i)} for i in ids]}
    monkeypatch.setattr(discord, "get_tweet", lambda url, mid: msg if mid == "m1" else None)
    monkeypatch.setattr(discord, "download", lambda url: b"CARD")
    monkeypatch.setattr(alerts.images, "for_pick", lambda s, p: {"photo": None, "home_logo": None, "away_logo": None})
    monkeypatch.setattr(alerts.card, "render_pick_list", lambda title, rows: b"LIST")


TOMORROW = DAY + timedelta(hours=25)  # 02:00 del 19 en Madrid


def test_a_full_tweet_goes_out_once_and_clears_discord(session, monkeypatch, out):
    _picks(session, monkeypatch, lines=6, start=TOMORROW)
    assert buffer.publish(AFTERNOON) == 1
    (first, link), = out["threads"]
    assert first[0].startswith("🚨 PICKS NBA (19/12) 🚨 👇\n\n🎯 pick a") and first[0].endswith("\n\n#NBA #apuestas")
    assert first[0].count("🎯") == 5 and "pick c" not in first[0]  # sin el del partido empezado
    assert first[1][0][0] == "resumen.png" and len(first[1]) == 6
    assert "Los picks del 19/12" in link[0] and "t.me/Gipsy365" in link[0] and out["deleted"] == ["m1"]
    assert buffer.publish(AFTERNOON) == 0 and buffer.publish(TOMORROW - timedelta(hours=1)) == 0  # ya salió


def test_a_tweet_with_room_waits_until_three_hours_before(session, monkeypatch, out):
    _picks(session, monkeypatch, start=TOMORROW)
    assert buffer.publish(AFTERNOON) == 0 and buffer.publish(TOMORROW - timedelta(hours=3, minutes=5)) == 0
    assert buffer.publish(TOMORROW - timedelta(hours=3)) == 1 and out["threads"][0][0][0].count("🎯") == 2


def test_a_message_that_is_not_the_last_is_closed(session, monkeypatch, out):
    _picks(session, monkeypatch, start=TOMORROW)  # con sitio, pero los picks nuevos ya van a otro mensaje
    session.add(AlertSent(key="tweet:nba:m2:999", channel="TWEETS_NBA", sent_at=DAY))
    session.add(AlertSent(key="buffer:enlace:2026-12-19", channel="BUFFER", sent_at=DAY))
    session.commit()
    assert buffer.publish(AFTERNOON) == 1 and len(out["threads"][0]) == 1  # el enlace, solo en el primero del día


@pytest.mark.parametrize("change", [{"vip": True}, {"withdrawn_at": DAY}, {"result": "win"}])
def test_never_a_vip_a_withdrawn_or_a_settled_pick(session, monkeypatch, out, change):
    _picks(session, monkeypatch, **change)
    buffer.publish(AFTERNOON)
    assert "pick a" in out["threads"][0][0][0] and "pick b" not in out["threads"][0][0][0]


def test_silent_without_key_or_already_tweeted(session, monkeypatch, out):
    _picks(session, monkeypatch, lines=6)
    monkeypatch.delenv("BUFFER_API_KEY")
    assert buffer.publish(AFTERNOON) == 0
    monkeypatch.setenv("BUFFER_API_KEY", "clave")
    monkeypatch.setattr(discord, "get_tweet", lambda url, mid: None)  # "Ya tuiteado"
    assert buffer.publish(AFTERNOON) == 0 and not out["threads"]


def test_a_failure_is_told_and_not_repeated(session, monkeypatch, out):
    _picks(session, monkeypatch)

    def boom(thread):
        raise RuntimeError("X caído")

    monkeypatch.setattr(buffer, "_send", boom)
    assert buffer.publish(AFTERNOON) == 0 and "X caído" in out["notices"][0] and "🎯 pick a" in out["notices"][0]
    assert not out["deleted"]  # sigue en Discord
    assert buffer.publish(AFTERNOON) == 0 and len(out["notices"]) == 1


def test_summary_waits_for_the_night_to_end(session, monkeypatch, out):
    monkeypatch.setattr(alerts, "_period_logs", lambda s, a, b: ["pick"])
    monkeypatch.setattr(alerts, "history_tweet", lambda s, done, now: ("18/12", "📊 Resumen", [("resumen.png", b"P")]))
    ten = DAY + timedelta(hours=9, minutes=5)
    assert buffer.publish(ten) == 0  # aún no hay resumen en #historial
    session.add(AlertSent(key="history:18/12:99", channel="HISTORY", sent_at=DAY))
    session.commit()
    assert buffer.publish(ten) == 1 and out["threads"][0][0] == ("📊 Resumen", [("resumen.png", b"P")])


def test_streak_of_the_day_does_not_repeat_the_player(session, monkeypatch, out):
    from types import SimpleNamespace

    from bet321.models import Player

    session.add_all([Team(id=1, sport="nba", league="nba", name="Memphis Grizzlies", short_name="MEM"),
                     Team(id=2, sport="nba", league="nba", name="Houston Rockets", short_name="HOU")])  # fmt: skip
    session.flush()
    session.add(Player(id=10, team_id=1, name="Cedric Coward"))
    session.commit()
    seen = []

    def today(s, now, recent):
        seen.append(recent)
        pick = SimpleNamespace(player_id=10, stat="reb", side="over", line=6.5, price=1.9, bookmaker="Paf")
        game = SimpleNamespace(home_team_id=2, away_team_id=1, start_time=datetime(2026, 12, 19, 1))
        games = [{"opponent": {"id": 2}, "stats": {"reb": 9}}, {"opponent": {"id": 3}, "stats": {"reb": 8}}]
        return None if 10 in recent else (pick, game, games, 8)

    monkeypatch.setattr(buffer.x_replies, "pick_streak", today)
    monkeypatch.setattr(buffer.x_replies, "_pick_card", lambda *a, **k: b"P")
    monkeypatch.setattr(buffer.x_replies.tracking, "price_now", lambda *a: 1.85)
    at = DAY + timedelta(hours=18, minutes=40)  # 19:40: los picks salieron tarde y aún vale
    assert buffer.publish(at - timedelta(hours=8)) == 0  # antes de las 13:30, no
    assert buffer.publish(at) == 1 and out["threads"][0][0] == (
        "🔥 Cedric Coward ha llegado a 7 rebotes en 8 de sus últimos 10 partidos.\n\n🎯 Pick: más de 6,5 rebotes\n💰 Cuota 1,85 en Paf\n\nEsta noche, contra Houston Rockets 👀\n\n#NBA #Grizzlies",
        [("racha.png", b"P")])
    assert out["threads"][0][1][0].startswith("Coward promedia 8,5 rebotes esta temporada y la última vez contra Houston Rockets hizo 9.\n\nTodos los picks")
    assert buffer.publish(at + timedelta(days=1)) == 0 and seen[-1] == {10}


def test_create_sends_one_thread_with_its_images(monkeypatch):
    calls = []
    monkeypatch.setattr(buffer, "_upload", lambda name, png: name)
    monkeypatch.setattr(buffer, "_gql", lambda q, i: calls.append(i) or {"post": {"id": "p1"}})
    assert buffer.create([("uno", [(f"{n}.png", b"") for n in range(6)]), ("dos", [])]) == "p1"
    i = calls[0]
    assert i["text"] == "uno" and i["mode"] == "shareNow" and len(i["assets"]) == 4  # X deja 4 imágenes
    assert [t["text"] for t in i["metadata"]["twitter"]["thread"]] == ["uno", "dos"]


def test_links_fit_in_a_tweet():
    texts = buffer.TELEGRAM.format(what="Los picks de esta noche (18/12)"), buffer.WEB.format(
        why="Gilgeous-Alexander promedia 44,5 entre puntos, rebotes y asistencias esta temporada y la última vez contra Minnesota Timberwolves hizo 50.\n\n",
        more="Los otros 12 picks gratis de hoy")
    assert all(discord.tweet_len(t) <= discord.TWEET_MAX for t in texts)

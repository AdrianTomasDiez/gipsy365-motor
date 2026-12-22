from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from bet321.models import AlertSent, Player, Team
from bet321.notify import alerts, buffer, discord, writer

DAY = datetime(2026, 12, 18, tzinfo=UTC)
TEN, HALF_PAST_ONE, SEVEN, LATE = (DAY + timedelta(hours=h, minutes=m) for h, m in ((9, 5), (12, 30), (18, 0), (21, 0)))  # 10:05, 13:30, 19:00 y 22:00


@pytest.fixture
def out(session, monkeypatch):
    """Lo que saldría: hilos publicados y avisos. Nada llega a Buffer ni a Discord."""
    out = {"threads": [], "notices": []}
    monkeypatch.setenv("BUFFER_API_KEY", "clave")
    monkeypatch.setenv("DISCORD_WEBHOOK_TWEETS_NBA", "https://discord.test/tweets-nba")
    monkeypatch.setattr(buffer, "_send", out["threads"].append)
    monkeypatch.setattr(discord, "send_one", lambda url, embed, image=None: out["notices"].append(embed["content"]))
    return out


@pytest.fixture
def picks(session, monkeypatch):
    """Dos jugadores con pick, del que más viene cumpliendo al que menos. Devuelve los que no puede repetir cada vez."""
    session.add_all([Team(id=1, sport="nba", league="nba", name="Memphis Grizzlies", short_name="MEM"),
                     Team(id=2, sport="nba", league="nba", name="Houston Rockets", short_name="HOU")])  # fmt: skip
    session.flush()
    session.add_all([Player(id=10, team_id=1, name="Cedric Coward"), Player(id=11, team_id=1, name="Ja Morant")])
    session.commit()
    seen = []

    def best(s, now, recent):
        seen.append(recent)
        game = SimpleNamespace(home_team_id=2, away_team_id=1, start_time=datetime(2026, 12, 19, 1))
        games = [{"opponent": {"id": 2}, "stats": {"reb": 9}}, {"opponent": {"id": 3}, "stats": {"reb": 8}}]
        return next(((SimpleNamespace(id=pid + 90, player_id=pid, stat="reb", side="over", line=6.5, price=1.9, bookmaker="Paf"), game, games, 8)
                     for pid in (10, 11) if pid not in recent), None)  # fmt: skip

    monkeypatch.setattr(buffer.x_replies, "pick_streak", best)
    monkeypatch.setattr(buffer.x_replies, "live_picks", lambda s, now: [None] * 12)
    monkeypatch.setattr(buffer.x_replies, "_pick_card", lambda *a, **k: b"P")
    monkeypatch.setattr(buffer.x_replies.tracking, "price_now", lambda *a: 1.85)
    return seen


def test_one_pick_at_each_hour_without_repeating_the_player(session, out, picks):
    assert buffer.publish(HALF_PAST_ONE - timedelta(minutes=5)) == 0
    assert buffer.publish(HALF_PAST_ONE) == 1 and buffer.publish(HALF_PAST_ONE + timedelta(minutes=2)) == 0
    (tweet,) = out["threads"][0]  # los enlaces, solo debajo del de las 19:00
    assert tweet == (
        "🔥 Cedric Coward ha llegado a 7 rebotes en 8 de sus últimos 10 partidos.\n\n🎯 Pick: más de 6,5 rebotes\n💰 Cuota 1,85 en Paf\n\nEsta noche, contra Houston Rockets · +18\n\n#NBA #Grizzlies",
        [("racha.png", b"P")])
    assert buffer.publish(HALF_PAST_ONE + timedelta(hours=3)) == 0  # entre horas, nada
    assert buffer.publish(SEVEN + timedelta(minutes=40)) == 1 and "Ja Morant" in out["threads"][1][0][0]  # los picks salieron tarde y aún vale
    assert out["threads"][1][1][0] == ("Morant promedia 8,5 rebotes esta temporada y la última vez contra Houston Rockets hizo 9.\n\n"
                                       "Aparte de Morant, hoy hay 11 picks gratis más (18/12):\n🌐 https://gipsy365.com\n📲 https://t.me/Gipsy365\n\n"
                                       "+18 · Juega con responsabilidad")  # fmt: skip
    assert buffer.publish(LATE) == 0 and picks[-1] == {10, 11}  # ya no queda otro jugador


def test_the_ai_opens_the_tweet_and_the_code_writes_the_pick(session, monkeypatch, out, picks):
    monkeypatch.setattr(buffer, "pick_facts", lambda *a: ["datos"])
    monkeypatch.setattr(buffer, "_gql", lambda q, **k: {"edges": [{"node": {"text": "El de ayer\n\nresto"}}]})
    asked = []
    monkeypatch.setattr(writer, "opening", lambda *a: asked.append(a) or "Contra estos mismos cogió 9.")
    assert buffer.publish(HALF_PAST_ONE) == 1 and asked == [(["datos"], ["El de ayer"], False)]
    assert out["threads"][0][0][0] == ("Contra estos mismos cogió 9.\n\n🎯 Cedric Coward, más de 6,5 rebotes\n💰 Cuota 1,85 en Paf\n\n"
                                       "Esta noche, contra Houston Rockets · +18\n\n#NBA #Grizzlies")  # fmt: skip


def test_writer_only_lets_true_and_clean_lines_through(monkeypatch):
    facts = "Santi Aldama, de Dallas Mavericks. Hace 2 días, contra Philadelphia 76ers: 37 entre puntos, rebotes y asistencias (20 puntos, 9 rebotes, 8 asistencias). Media 11,8."
    assert not writer.wrong("Contra Philadelphia metió 20 puntos, y eso no pasa cada noche.", facts, True)
    assert writer.wrong("Contra Philadelphia metió 37 puntos, y eso no pasa cada noche.", facts, True)
    fine = "Contra Philadelphia se fue a 37 entre todo, y eso no pasa cada noche."
    assert not writer.wrong(fine, facts, True)
    for bad in ("Contra Philadelphia metió 37, y eso no pasa cada noche.", "Contra Philadelphia se fue a 38 entre todo, y no repite.", "El otro día contra Boston se fue a 37 entre todo.",
                "Esta es segura: contra Philadelphia se fue a 37.", "Lleva cuatro partidos seguidos quedándose muy corto.", "Corto."):  # fmt: skip
        assert writer.wrong(bad, facts, True), bad
    assert writer.opening([facts]) == ""  # sin clave
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    said = {"frase": [{"frase": "Contra Philadelphia se fue a 99 entre todo, menuda noche."}, {"frase": fine}, {"frase": "Viene de una noche rara contra Philadelphia, ojo."}],
            "numero": [{"numero": 0, "cierta": False, "gancho": 9}, {"numero": 1, "cierta": True, "gancho": 5}]}  # fmt: skip
    monkeypatch.setattr(writer, "_ask", lambda model, prompt, heat, item: said[next(iter(item))])
    assert writer.opening([facts]) == "Viene de una noche rara contra Philadelphia, ojo."


def test_silent_without_key(session, monkeypatch, out, picks):
    monkeypatch.delenv("BUFFER_API_KEY")
    assert buffer.publish(SEVEN) == 0 and not out["threads"]


def test_a_failure_is_told_and_not_repeated(session, monkeypatch, out, picks):
    def boom(thread):
        raise RuntimeError("X caído")

    monkeypatch.setattr(buffer, "_send", boom)
    assert buffer.publish(SEVEN) == 0 and "X caído" in out["notices"][0] and "Cedric Coward" in out["notices"][0]
    assert buffer.publish(SEVEN) == 0 and len(out["notices"]) == 1


def test_summary_waits_for_the_night_to_end_and_says_what_was_not_tweeted(session, monkeypatch, out):
    night = [SimpleNamespace(id=i, vip=i == 9) for i in range(1, 10)]  # 8 gratis y uno del VIP
    monkeypatch.setattr(alerts, "_period_logs", lambda s, a, b: night)
    monkeypatch.setattr(alerts, "history_tweet", lambda s, done, now: ("18/12", "📊 Resumen\n\n#NBA #apuestas", [("resumen.png", b"P")]))
    assert buffer.publish(TEN) == 0  # aún no hay resumen en #historial
    session.add_all([AlertSent(key=k, channel="x", sent_at=DAY) for k in
                     ("history:18/12:99", "buffer:racha:10:2026-12-17", "buffer:racha:10:2026-12-17:2", "buffer:racha:11:2026-12-17:5")])  # fmt: skip
    session.commit()
    assert buffer.publish(TEN) == 1
    tweet, link = out["threads"][0]
    assert tweet == ("📊 Resumen\n\n👀 Aquí viste 2. Había 6 gratis más en la web y en Telegram 👇\n\n#NBA #apuestas", [("resumen.png", b"P")])
    assert "gipsy365.com" in link[0] and "t.me/Gipsy365" in link[0] and discord.tweet_len(link[0]) <= discord.TWEET_MAX


def test_create_sends_one_thread_with_its_images(monkeypatch):
    calls = []
    monkeypatch.setattr(buffer, "_upload", lambda name, png: name)
    monkeypatch.setattr(buffer, "_gql", lambda q, i: calls.append(i) or {"post": {"id": "p1"}})
    assert buffer.create([("uno", [(f"{n}.png", b"") for n in range(6)]), ("dos", [])]) == "p1"
    i = calls[0]
    assert i["text"] == "uno" and i["mode"] == "shareNow" and len(i["assets"]) == 4  # X deja 4 imágenes
    assert [t["text"] for t in i["metadata"]["twitter"]["thread"]] == ["uno", "dos"]


def test_void_quotes_our_tweet_only_if_it_is_still_there(monkeypatch):
    assert not buffer.void("Jabari Smith Jr.", "no juega")  # sin clave
    monkeypatch.setenv("BUFFER_API_KEY", "clave")
    x = "https://x.com/1/status/"
    monkeypatch.setattr(buffer, "_last", lambda: [{"text": "📊 Resumen: Jabari Smith Jr. ✅", "externalLink": x + "3"},
                                                  {"text": "Lo de Smith esta semana", "externalLink": x + "2"}, {"text": "Vučević, otra vez", "externalLink": x + "1"},
                                                  {"text": "Dru Smith vuelve a casa", "externalLink": x + "0"}])  # fmt: skip
    sent, status = [], [200]
    monkeypatch.setattr(buffer.httpx, "get", lambda url, params, **k: SimpleNamespace(status_code=status[0]))
    monkeypatch.setattr(buffer, "_send", lambda thread, metadata: sent.append((thread[0][0], metadata["twitter"]["retweet"]["id"])))
    assert buffer.void("Jabari Smith Jr.", "no juega") and buffer.void("Nikola Vučević", "tampoco")
    assert sent == [("no juega", "2"), ("tampoco", "1")]
    assert buffer.void("Dru Smith", "este sí") and sent.pop() == ("este sí", "0")  # hay otro Smith más nuevo
    assert not buffer.void("Otro", "nada")  # no lo encuentra: que se entere el dueño
    status[0] = 404  # borrado: no hay nada que corregir
    assert buffer.void("Jabari Smith Jr.", "no juega") and len(sent) == 2
    status[0] = 200
    monkeypatch.setattr(buffer, "_send", lambda *a, **k: 1 / 0)
    assert not buffer.void("Jabari Smith Jr.", "no juega")

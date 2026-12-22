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
    monkeypatch.setattr(buffer, "story_facts", lambda *a: ["datos"])
    monkeypatch.setattr(buffer, "_gql", lambda q, **k: {"edges": [{"node": {"text": "El de ayer\n\nresto"}}]})
    monkeypatch.setattr(writer, "opening", lambda *a: "Contra estos mismos cogió 9.")
    return seen


def test_one_pick_at_each_hour_without_repeating_the_player(session, out, picks):
    assert buffer.publish(HALF_PAST_ONE - timedelta(minutes=5)) == 0
    assert buffer.publish(HALF_PAST_ONE) == 1 and buffer.publish(HALF_PAST_ONE + timedelta(minutes=2)) == 0
    (tweet,) = out["threads"][0]  # uno solo: sin respuesta con enlaces
    assert tweet == ("Contra estos mismos cogió 9.\n\n🎯 Cedric Coward, más de 6,5 rebotes\n💰 1,85 en Paf\n\nEsta noche, contra Houston Rockets · +18", [("racha.png", b"P")])
    assert buffer.publish(HALF_PAST_ONE + timedelta(hours=3)) == 0  # entre horas, nada
    assert buffer.publish(SEVEN + timedelta(minutes=31)) == 1 and "Ja Morant" in out["threads"][1][0][0]  # los picks salieron tarde y aún vale
    assert buffer.publish(LATE) == 0 and picks[-1] == {10, 11}  # ya no queda otro jugador


def test_no_story_no_tweet_and_the_ai_is_asked_twice_an_hour(session, monkeypatch, out, picks):
    asked = []
    monkeypatch.setattr(writer, "opening", lambda *a: asked.append(a) or "")
    assert [buffer.publish(HALF_PAST_ONE + timedelta(minutes=m)) for m in (0, 5, 29, 30)] == [0] * 4 and not out["threads"]
    assert [(facts, before, task) for facts, before, _, _, task in asked] == [(["datos"], ["El de ayer"], writer.PICK)] * 2
    assert all(room + 2 + 93 <= discord.TWEET_MAX for *_, room, _ in asked)  # debajo van 93 letras de pick
    monkeypatch.setattr(buffer, "story_facts", lambda *a: 1 / 0)
    assert buffer.publish(HALF_PAST_ONE + timedelta(hours=1)) == 0  # sin datos, tampoco; y no se cae


def test_writer_only_lets_true_and_clean_lines_through(monkeypatch):
    facts = "Santi Aldama, de Dallas Mavericks. Hace 2 días, contra Philadelphia 76ers: 37 entre puntos, rebotes y asistencias (20 puntos, 9 rebotes, 8 asistencias). Media 11,8."
    assert not writer.wrong("Contra Philadelphia metió 20 puntos, y eso no pasa cada noche.", facts, True)
    assert writer.wrong("Contra Philadelphia metió 37 puntos, y eso no pasa cada noche.", facts, True)
    fine = "Contra Philadelphia se fue a 37 entre todo, y eso no pasa cada noche."
    assert not writer.wrong(fine, facts, True)
    for bad in ("Contra Philadelphia metió 37, y eso no pasa cada noche.", "Contra Philadelphia se fue a 38 entre todo, y no repite.", "El otro día contra Boston se fue a 37 entre todo.",
                "Esta es segura: contra Philadelphia se fue a 37.", "Lleva cuatro partidos seguidos quedándose muy corto.", "Corto.",
                "Contra Philadelphia la lió. Pronóstico: menos de lo que crees."):  # fmt: skip
        assert writer.wrong(bad, facts, True), bad
    assert writer.opening([facts]) == ""  # sin clave
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    said = {"frase": [{"frase": "Contra Philadelphia se fue a 99 entre todo, menuda noche."}, {"frase": fine}, {"frase": "Viene de una noche rara contra Philadelphia, ojo."}],
            "numero": [{"numero": 0, "cierta": False, "gancho": 9}, {"numero": 1, "cierta": True, "gancho": 7}]}  # fmt: skip
    monkeypatch.setattr(writer, "_ask", lambda model, prompt, heat, item: said[next(iter(item))])
    assert writer.opening([facts]) == "Viene de una noche rara contra Philadelphia, ojo."
    said["numero"][1]["gancho"] = 6
    assert writer.opening([facts]) == ""  # cierta, pero sosa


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
    monkeypatch.setattr(buffer, "night_facts", lambda s, done: ["datos"])
    monkeypatch.setattr(buffer, "_gql", lambda q, **k: {"edges": []})
    monkeypatch.setattr(writer, "opening", lambda *a: "Un rebote. Nos faltó un rebote." if a[-1] == writer.NIGHT else "")
    night = [SimpleNamespace(id=i, vip=i == 9) for i in range(1, 10)]  # 8 gratis y uno del VIP
    monkeypatch.setattr(alerts, "_period_logs", lambda s, a, b: night)
    monkeypatch.setattr(alerts, "history_tweet", lambda s, done, now: ("18/12", "📊 Resumen\n\n✅ 5\n\n#NBA #apuestas", [("resumen.png", b"P")]))
    assert buffer.publish(TEN) == 0  # aún no hay resumen en #historial
    session.add_all([AlertSent(key=k, channel="x", sent_at=DAY) for k in
                     ("history:18/12:99", "buffer:racha:10:2026-12-17", "buffer:racha:10:2026-12-17:2", "buffer:racha:11:2026-12-17:5")])  # fmt: skip
    session.commit()
    assert buffer.publish(TEN) == 1
    rest = "\n\n✅ 5\n\n👀 Aquí viste 2. Había 6 gratis más en la web y en Telegram"
    assert out["threads"][0] == [("Un rebote. Nos faltó un rebote." + rest, [("resumen.png", b"P")])]
    monkeypatch.setattr(writer, "opening", lambda *a: "")
    with buffer.SessionLocal() as s:
        assert buffer.summary(s, TEN)[0][0][0] == "📊 Resumen" + rest  # el balance sale siempre, gane o pierda


def test_night_facts_say_by_how_much(session):
    session.add(Player(id=10, name="Goga Bitadze"))
    session.commit()
    log = lambda **k: SimpleNamespace(**({"sport": "nba", "player_id": 10, "stat": "pts", "side": "under", "line": 10.5, "value": 11.0, "result": "loss"} | k))
    assert buffer.night_facts(session, [log(), log(side="over", value=9.0), log(value=8.0, result="win"), log(result="void"), log(player_id=None)]) == [
        "Goga Bitadze: dijimos menos de 10,5 puntos e hizo 11. Fallado por 1.", "Goga Bitadze: dijimos más de 10,5 puntos e hizo 9. Fallado por 2.",
        "Goga Bitadze: dijimos menos de 10,5 puntos e hizo 8. Acertado."]  # fmt: skip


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
    monkeypatch.setattr(buffer, "_last", lambda: [{"text": "Lo de Jabari Smith fue feo.\n\n✅ 6 aciertos · ❌ 7 fallos", "externalLink": x + "3"},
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

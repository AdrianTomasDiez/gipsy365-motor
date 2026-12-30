from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from bet321.models import AlertSent, Game, PickLog, Player, Team
from bet321.notify import alerts, buffer, discord, writer

DAY = datetime(2026, 12, 18, tzinfo=UTC)
TEN, SEVEN, HALF_PAST_EIGHT, LATE = (DAY + timedelta(hours=h, minutes=m) for h, m in ((9, 5), (18, 0), (19, 30), (21, 0)))  # 10:05, 19:00, 20:30 y 22:00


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
    monkeypatch.setattr(buffer.x_replies, "live_picks", lambda s, now: [(SimpleNamespace(player_id=i), None) for i in (10, 11, 11)])
    monkeypatch.setattr(buffer.x_replies, "_pick_card", lambda *a, **k: b"P")
    monkeypatch.setattr(buffer.x_replies.tracking, "price_now", lambda *a: 1.85)
    monkeypatch.setattr(buffer, "story_facts", lambda *a: ["datos"])
    monkeypatch.setattr(buffer, "_gql", lambda q, **k: {"edges": [{"node": {"text": "El de ayer\n\nresto"}}]})
    monkeypatch.setattr(writer, "opening", lambda *a: "Contra estos mismos cogió 9.")
    return seen


def test_one_pick_at_each_hour_without_repeating_the_player(session, out, picks):
    assert buffer.publish(SEVEN - timedelta(minutes=5)) == 0
    assert buffer.publish(SEVEN) == 1 and buffer.publish(SEVEN + timedelta(minutes=2)) == 0
    tweet, (more, no_images) = out["threads"][0]  # debajo, los enlaces y quién más tiene pick
    assert more == "¿No te convence Cedric Coward? Hoy también hay pick de Ja Morant, gratis\n\n👉 t.me/Gipsy365\n🌐 gipsy365.com" and not no_images
    assert tweet == ("Contra estos mismos cogió 9.\n\n🎯 Cedric Coward, más de 6,5 rebotes\n💰 1,85 en Paf\n\nEsta noche, contra Houston Rockets · +18\n\n#NBA #Grizzlies", [("racha.png", b"P")])
    assert buffer.publish(SEVEN + timedelta(hours=1)) == 0  # entre horas, nada
    assert buffer.publish(HALF_PAST_EIGHT + timedelta(minutes=31)) == 1 and "Ja Morant" in out["threads"][1][0][0]  # los picks salieron tarde y aún vale
    assert out["threads"][1][1][0].startswith("Hoy también hay pick de Cedric Coward. ")  # la frase no se repite de un tuit al siguiente
    assert buffer.publish(LATE) == 0 and picks[-1] == {10, 11}  # ya no queda otro jugador


def test_with_premium_the_pick_goes_after_the_cut_with_the_reasons(session, monkeypatch, out, picks):
    story = "Falló los 5 primeros.\n\n" + "Y volvió a tirar. " * 16
    asked = []
    monkeypatch.setattr(buffer, "_premium", lambda: True)
    monkeypatch.setattr(writer, "opening", lambda *a: asked.append(a) or story.strip())
    monkeypatch.setattr(buffer.tracking, "price_now", lambda s, lg, now: {"Paf": 1.85, "Winamax": 1.7, "Kirolbet": 1.75}.get(lg.bookmaker))
    lg = SimpleNamespace(id=100, player_id=10, stat="reb", side="over", line=6.5, price=1.9, bookmaker="Paf", market="player_rebounds", game_id=1)
    game = SimpleNamespace(home_team_id=2, away_team_id=1, start_time=datetime(2026, 12, 19, 1))
    monkeypatch.setattr(buffer.x_replies, "pick_streak", lambda *a: (lg, game, [{"stats": {"reb": n}} for n in range(12)], 8))
    assert buffer.publish(SEVEN) == 1 and asked[0][-1] is True
    text = out["threads"][0][0][0]
    assert discord.tweet_len(text.split("🎯")[0]) > 280 and "\n\n\n" not in text  # párrafos, no huecos
    assert "💰 1,85 en Paf\nEn Winamax, la misma apuesta paga 1,70\n\n📊 Sus 10 últimos, del más nuevo al más viejo: 0, 1, 2, 3, 4, 5, 6, 7, 8, 9\n\nEsta noche" in text


def test_the_list_of_the_day(session, monkeypatch, out, picks):
    log = lambda i, hits: (SimpleNamespace(id=i, player_id=10 + i % 7, stat="reb", side="under", line=6.5, price=1.9, bookmaker="Paf", prob=0.6), None, [], hits)
    session.add_all([Player(id=i, team_id=1, name=f"Jugador {i}") for i in range(12, 17)])
    session.commit()
    best = [log(i, 10 - i % 3) for i in range(8)]  # el 0 y el 7 son del mismo jugador
    monkeypatch.setattr(buffer.x_replies, "best_picks", lambda s, now: best)
    monkeypatch.setattr(buffer.x_replies, "live_picks", lambda s, now: [p[:2] for p in best])
    assert buffer.publish(HALF_PAST_EIGHT) == 1 and "Los picks de hoy" not in out["threads"][0][0][0]  # sin Premium no cabe: un pick, como siempre
    monkeypatch.setattr(buffer, "_premium", lambda: True)
    monkeypatch.setattr(writer, "opening", lambda *a: "")
    with buffer.SessionLocal() as s:
        assert buffer.day_picks(s, HALF_PAST_EIGHT + timedelta(minutes=30)) is None  # aún puede salir la historia
        ((text, _),), keys = buffer.day_picks(s, HALF_PAST_EIGHT + timedelta(minutes=60))
        assert text.startswith("Los picks de hoy:") and text.count("🎯") == len(keys) == 5 and "Y 3 más, gratis, en gipsy365.com · +18" in text
        assert "menos de 6,5 rebotes\n💰 1,85 en Paf\n📊 Lo cumple en 10 de sus 10 últimos" in text and "✅" not in text
        monkeypatch.setattr(buffer.x_replies, "best_picks", lambda s, now: best[:2])
        monkeypatch.setattr(buffer, "_cheaper", lambda *a: "")
        assert "Los picks de hoy" not in str(buffer.day_picks(s, HALF_PAST_EIGHT + timedelta(minutes=90)))  # con dos no hay lista


@pytest.mark.parametrize(("plan", "long"), [("None", False), (None, False), ("Premium", True)])
def test_long_tweets_wait_for_buffer_to_know_we_pay(monkeypatch, plan, long):
    monkeypatch.setattr(buffer, "_gql", lambda q, **k: {"metadata": {"subscriptionType": plan}})
    assert buffer._premium() is long


def test_no_story_no_tweet_and_the_ai_is_asked_twice_an_hour(session, monkeypatch, out, picks):
    asked = []
    monkeypatch.setattr(writer, "opening", lambda *a: asked.append(a) or "")
    assert [buffer.publish(HALF_PAST_EIGHT + timedelta(minutes=m)) for m in (9, 16, 29, 30)] == [0] * 4 and not out["threads"]
    assert [(facts, before, task) for facts, before, _, _, task in asked] == [(["datos"], ["El de ayer"], writer.PICK)] * 2
    assert all(room + 2 + 93 <= discord.TWEET_MAX for *_, room, _ in asked)  # debajo van 93 letras de pick
    monkeypatch.setattr(buffer, "story_facts", lambda *a: 1 / 0)
    assert buffer.publish(HALF_PAST_EIGHT + timedelta(hours=1)) == 0  # sin datos, tampoco; y no se cae


def test_the_videos_leave_the_first_model_to_the_tweets():
    script = (Path(__file__).parents[2] / "video/guionista.py").read_text(encoding="utf-8")
    writers = next(x for x in script.splitlines() if x.startswith("WRITERS")).split("#")[0]
    assert "gemini-3-flash-preview" in writers and f'"{writer.MODELS[0]}"' not in writers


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
    assert writer.wrong("Hoy se queda por debajo de 21,5, ya veréis.", facts + " Nuestro pronóstico: menos de 21,5 puntos.") == "21,5"
    assert writer.opening([facts]) == ""  # sin clave
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    said = {"frase": [{"frase": "Contra Philadelphia se fue a 99 entre todo, menuda noche."}, {"frase": fine}, {"frase": "Viene de una noche rara contra Philadelphia, ojo."}],
            "numero": [{"numero": 0, "cierta": False, "gancho": 9}, {"numero": 1, "cierta": True, "gancho": 7}]}  # fmt: skip
    monkeypatch.setattr(writer, "_ask", lambda model, prompt, heat, item, wait=40: said[next(iter(item))])
    assert writer.opening([facts]) == "Viene de una noche rara contra Philadelphia, ojo."
    said["numero"][1]["gancho"] = 6
    assert writer.opening([facts]) == ""  # cierta, pero sosa
    said["numero"] = [{"numero": 0, "cierta": True, "gancho": 9}]
    said["frase"] = [{"frase": fine, "cuerpo": [], "remate": "Y a casa a dormir, que mañana más."}, {"frase": fine, "remate": "Y ahí está lo bueno de la historia, ya veis.",
                      "cuerpo": [f"Contra Philadelphia le salió casi todo, y esa es la parte que me gusta {w}." for w in ("mucho", "poco", "algo", "nunca")]}]
    text = writer.opening([facts], [], False, 170, writer.PICK, True)
    assert text.index("Y ahí está lo bueno") >= 280 and text.count("\n\n") == 5  # con el remate a la vista no vale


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
    monkeypatch.setattr(alerts, "history_tweet", lambda s, done, day: ("📊 Resumen\n\n✅ 5\n\n#NBA #apuestas", [("resumen.png", b"P"), ("calendario.png", b"C")]))
    over = []
    monkeypatch.setattr(alerts, "jornada_over", lambda s, day, now: over.append(day) or len(over) > 1)
    assert buffer.publish(TEN) == 0  # la jornada no ha acabado
    assert str(over[0]) == "2026-12-17"  # a las 10:00 del 18, la de ayer
    session.add_all([AlertSent(key=k, channel="x", sent_at=DAY) for k in
                     ("buffer:racha:10:2026-12-17", "buffer:racha:10:2026-12-17:2", "buffer:racha:11:2026-12-17:5")])  # fmt: skip
    session.commit()
    assert buffer.publish(TEN) == 1
    rest = "\n\n✅ 5\n\n👀 Aquí viste 2. Había 6 gratis más en gipsy365.com y en Telegram\n\n#NBA #apuestas"
    assert out["threads"][0] == [("Un rebote. Nos faltó un rebote." + rest, [("resumen.png", b"P")])]
    monkeypatch.setattr(writer, "opening", lambda *a: "")
    with buffer.SessionLocal() as s:
        assert buffer.summary(s, TEN)[0][0][0] == "📊 Resumen" + rest  # el balance sale siempre, gane o pierda


def test_long_summary_tells_every_pick(session, monkeypatch):
    session.add(Player(id=10, name="Goga Bitadze"))
    session.commit()
    log = lambda **k: SimpleNamespace(**({"player_id": 10, "stat": "pts", "side": "under", "line": 10.5, "value": 11.0, "result": "loss", "bet": "Celtics", "title": "t"} | k))
    assert [buffer._ended(session, x) for x in (log(), log(player_id=None, result="win"))] == ["❌ Goga Bitadze, menos de 10,5 puntos. Hizo 11", "✅ Celtics"]


@pytest.mark.parametrize(("day", "title", "span"), [
    (22, "Semana del 15/12 al 21/12", (15, 21)), (15, "Semana del 08/12 al 14/12", (8, 14)), (21, None, None), (29, None, None), (32, "Diciembre 2026", (1, 31))])  # fmt: skip
def test_the_calendar_goes_alone_when_a_week_or_a_month_ends(session, monkeypatch, out, day, title, span):
    asked = []
    monkeypatch.setattr(buffer, "_gql", lambda q, **k: {"edges": []})
    monkeypatch.setattr(writer, "opening", lambda *a: asked.append(a[-1]) or "Un rebote.")
    monkeypatch.setattr(alerts, "period_calendar", lambda s, logs, start, title: [("calendario.png", b"C")])
    log = SimpleNamespace(sport="fútbol", result="win", units=1, price=1.9)
    monkeypatch.setattr(alerts, "_period_logs", lambda s, a, b: [log] * 2 if (a.day, b.day) == span else [])
    monkeypatch.setattr(buffer, "night_facts", lambda s, logs: ["datos"])
    noon = datetime(2026, 12, 1, 11, 5, tzinfo=UTC) + timedelta(days=day - 1)
    assert buffer.publish(noon) == (title is not None) and buffer.publish(noon + timedelta(minutes=2)) == 0
    if title:
        ((text, images),) = out["threads"][0]
        assert text.startswith(f"Un rebote.\n\n📊 {title}\n\n✅ 2 aciertos · ❌ 0 fallos\n💰 ") and text.endswith("#NBA #apuestas")
        assert images == [("calendario.png", b"C")] and asked == [writer.MONTH if day == 32 else writer.WEEK]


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


def test_quote_is_for_our_tweet_only_if_it_is_still_there(monkeypatch):
    assert not buffer.quote("Jabari Smith Jr.", "no juega")  # sin clave
    monkeypatch.setenv("BUFFER_API_KEY", "clave")
    x = "https://x.com/1/status/"
    monkeypatch.setattr(buffer, "_last", lambda: [{"text": "Lo de Jabari Smith fue feo.\n\n✅ 6 aciertos · ❌ 7 fallos", "externalLink": x + "3"},
                                                  {"text": "Lo de Smith esta semana", "externalLink": x + "2"}, {"text": "Vučević, otra vez", "externalLink": x + "1"},
                                                  {"text": "Dru Smith vuelve a casa", "externalLink": x + "0"}])  # fmt: skip
    sent, status = [], [200]
    monkeypatch.setattr(buffer.httpx, "get", lambda url, params, **k: SimpleNamespace(status_code=status[0]))
    monkeypatch.setattr(buffer, "_send", lambda thread, metadata: sent.append((thread[0][0], metadata["twitter"]["retweet"]["id"])))
    assert buffer.quote("Jabari Smith Jr.", "no juega") and buffer.quote("Nikola Vučević", "tampoco")
    assert sent == [("no juega", "2"), ("tampoco", "1")]
    assert buffer.quote("Dru Smith", "este sí") and sent.pop() == ("este sí", "0")  # hay otro Smith más nuevo
    assert not buffer.quote("Otro", "nada")  # no lo encuentra: que se entere el dueño
    status[0] = 404  # borrado: no hay nada que corregir
    assert buffer.quote("Jabari Smith Jr.", "no juega") and len(sent) == 2
    status[0] = 200
    monkeypatch.setattr(buffer, "_send", lambda *a, **k: 1 / 0)
    assert not buffer.quote("Jabari Smith Jr.", "no juega")


XMAS = datetime(2026, 12, 25, tzinfo=UTC)


def _christmas(session):
    """Knicks - Spurs a las 18:00, Celtics - Heat a las 20:30 y otro a las 2:00, con un jugador en cada uno."""
    names = ("New York Knicks", "San Antonio Spurs", "Boston Celtics", "Miami Heat")
    session.add_all([Team(id=i, sport="nba", league="nba", name=n, short_name=n[:3]) for i, n in enumerate(names, 1)])
    session.flush()
    session.add_all([Player(id=10, team_id=2, name="Victor Wembanyama"), Player(id=11, team_id=1, name="Jalen Brunson"), Player(id=12, team_id=3, name="Jaylen Brown")])
    for gid, home, away, hour in ((1, 1, 2, 17), (2, 3, 4, 19.5), (3, 1, 3, 25)):
        session.add(Game(id=gid, sport="nba", league="nba", start_time=(XMAS + timedelta(hours=hour)).replace(tzinfo=None), home_team_id=home, away_team_id=away, status="scheduled"))
    session.commit()


def _log(i, pid, game, **kw):
    base = {"key": f"k{i}", "sent_at": XMAS.replace(tzinfo=None), "sport": "nba", "market": "player_points", "stat": "pts", "side": "over", "line": 25.5,
            "title": "t", "bet": "b", "bookmaker": "Paf", "price": 1.9, "prob": 0.6, "units": 1, "stake": 1}  # fmt: skip
    return PickLog(id=i, player_id=pid, game_id=game, **base | kw)


def test_picks_go_out_before_each_early_game(session):
    _christmas(session)
    hours = lambda day: [f"{at:%H:%M}" for at, job in buffer.slots(session, day) if job is buffer.streak]
    assert hours(XMAS.date()) == ["16:30", "19:00", "22:00"]  # a las 20:30, la lista
    assert hours(DAY.date()) == ["19:00", "22:00"]  # un día normal, como siempre
    session.add(Game(id=4, sport="nba", league="nba", start_time=datetime(2026, 12, 25, 20), home_team_id=1, away_team_id=3, status="scheduled"))
    session.commit()
    assert hours(XMAS.date()) == ["16:30", "19:00", "22:00"]  # a las 21:00: va con el de las 20:30


def test_a_late_tweet_never_meets_the_next_one(session, monkeypatch, out):
    _christmas(session)
    asked = []
    monkeypatch.setattr(buffer, "streak", lambda s, now: asked.append(now) or None)
    monkeypatch.setattr(buffer, "SLOTS", tuple((at, buffer.streak if job is buffer.streak else job) for at, job in buffer.SLOTS))
    for minutes in range(0, 12 * 60, 30):
        before = len(asked)
        buffer.publish(XMAS + timedelta(hours=11, minutes=minutes))
        assert len(asked) - before <= 1


def test_how_a_tweeted_pick_ended_is_told_once_quoting_it(session, monkeypatch, out):
    _christmas(session)
    told, asked = [], []
    monkeypatch.setattr(buffer, "quote", lambda name, text: told.append((name, text)) or len(told) < 3)
    monkeypatch.setattr(buffer, "_opening", lambda gather, room, total, task: asked.append(task) or "")
    session.add_all([_log(1, 10, 1, result="loss", value=22), _log(2, 11, 1), _log(3, 11, 1, vip=True), _log(4, 12, 2, result="win", value=31), _log(5, 12, 3, result="win", value=30)])
    session.add_all([AlertSent(key=f"buffer:racha:{p}:2026-12-25:{i}", channel="BUFFER", sent_at=XMAS) for p, i in ((10, 1), (12, 5))])
    session.commit()
    monkeypatch.setattr(buffer, "slots", lambda s, day: [(XMAS, None)])
    at = XMAS + timedelta(hours=20)  # 21:00 en Madrid
    assert buffer.publish(at) == 0 and not told  # falta un pick de ese partido; el otro es de madrugada
    session.get(PickLog, 2).result = "win"
    session.commit()
    assert buffer.publish(at) == 1 and buffer.publish(at) == 0
    assert told == [("Victor Wembanyama", "Victor Wembanyama ha acabado con 22 puntos.\n\nEn el Knicks - Spurs: ✅ 1 · ❌ 1")] and asked == [buffer.RESULT]
    session.add(AlertSent(key="buffer:racha:12:2026-12-25:4", channel="BUFFER", sent_at=XMAS))
    session.commit()
    monkeypatch.setattr(buffer, "_opening", lambda *a: "Iba con 12 al descanso.")
    assert buffer.publish(XMAS + timedelta(hours=24)) == 1 and told[1] == ("Jaylen Brown", "Iba con 12 al descanso.\n\n✅ Acertado")  # a la 1:00 aún es hoy
    session.query(AlertSent).filter(AlertSent.key.like("buffer:acaba:%")).delete()
    session.commit()
    assert buffer.publish(XMAS + timedelta(hours=33)) == 0 and len(told) == 2  # por la mañana lo cuenta el resumen
    assert buffer.publish(at) == 0 and "Hay que ponerlo a mano" in out["notices"][0] and len(told) == 4


def test_week_report_compares_with_the_week_before_once_each_monday(session, out, monkeypatch):
    tweet = lambda sent, views, text: {"node": {"sentAt": f"{sent}T12:00:00.000Z", "text": text, "metrics": [
        {"type": "impressions", "value": views}, {"type": "reactions", "value": 2}]}}
    monkeypatch.setattr(buffer, "_gql", lambda q, **k: {"edges": [
        tweet("2026-12-28", 5, "de hoy"), tweet("2026-12-27", 300, "el bueno"), tweet("2026-12-21", 100, "el malo"),
        tweet("2026-12-22", 0, "borrado"), tweet("2026-12-20", 160, "de la otra"), tweet("2026-12-10", 999, "vieja")]})  # fmt: skip
    said = []
    monkeypatch.setattr(discord, "send_files", lambda url, text, images: said.append(text) or "1")
    monday = datetime(2026, 12, 28, 17, 5, tzinfo=UTC)  # lunes, 18:05 en Madrid
    assert not buffer.week_report(monday - timedelta(hours=1)) and not buffer.week_report(monday - timedelta(days=1))
    assert buffer.week_report(monday) and not buffer.week_report(monday + timedelta(minutes=2))
    (text,) = said
    assert "del 21/12 al 27/12" in text and "**200 visitas por tuit** (la anterior, 160: +25%)" in text
    assert "2 tuits · 400 visitas · ❤️ 4" in text and "El mejor, 300: «el bueno…»" in text and "El peor, 100: «el malo…»" in text


def test_the_links_name_other_players_or_say_how_often_he_did_it(session, picks, monkeypatch):
    session.add_all([Player(id=i, team_id=1, name=n) for i, n in ((12, "Luka Dončić"), (13, "Cade Cunningham"), (14, "Stephen Curry"))])
    session.commit()
    ja, live = session.get(Player, 11), lambda *ids: monkeypatch.setattr(buffer.x_replies, "live_picks", lambda s, now: [(SimpleNamespace(player_id=i), None) for i in ids])
    live(10, 11, 12, 13, 14)
    assert "pick de Cedric Coward, Luka y Cade Cunningham, gratis" in buffer._more(session, ja, 8, SEVEN, 0)
    assert "pick de Stephen Curry, Cedric Coward y Luka. " in buffer._more(session, ja, 8, SEVEN, 1)
    live(11)
    assert buffer._more(session, ja, 8, SEVEN, 0).startswith("Ja Morant lo ha cumplido en 8 de sus últimos 10 partidos. ")


def test_a_saturated_ai_does_not_hold_the_run(monkeypatch):
    clock, asked = [0], []

    def slow(model, *_):
        asked.append(model)
        clock[0] += 75
        raise writer.httpx.ReadTimeout("tarda")

    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setattr(writer, "_ask", slow)
    monkeypatch.setattr(writer.time, "monotonic", lambda: clock[0])
    assert writer.opening(["datos"], long=True) == "" and len(asked) == 1  # las demás, a la media hora

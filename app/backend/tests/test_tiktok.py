import json
import re
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from bet321.models import AlertSent, Game, Injury, PickLog, Player, Team
from bet321.notify import clips, tiktok, x_replies

NOW = datetime(2026, 12, 19, 13, tzinfo=UTC)


def _play(kind, text, who, period, clock, points=0):
    return {"type": {"text": kind}, "text": text, "scoringPlay": bool(points), "scoreValue": points, "homeScore": 90, "awayScore": 92,
            "period": {"number": period}, "clock": {"displayValue": clock}, "participants": [{"athlete": {"id": i}} for i in who]}


PLAYS = {"plays": [
    _play("Jumpball", "Goga vs. Sharpe", ["7", "8"], 1, "12:00"),
    _play("Defensive Rebound", "Goga defensive rebound", ["7"], 1, "11:00"),
    _play("Jump Shot", "Suggs makes 20-foot jumper (Goga assists)", ["9", "7"], 2, "3:00", 2),
    _play("Dunk Shot", "Goga makes dunk (Suggs assists)", ["7", "9"], 3, "5:00", 2),
    _play("Layup Shot", "Goga blocks Randle's layup", ["5", "7"], 3, "4:00"),
    _play("Free Throw - 1 of 2", "Goga makes free throw 1 of 2", ["7"], 4, "7:26", 1),
    _play("Jump Shot", "Goga makes 25-foot three", ["7"], 4, "41.3", 3),
]}  # fmt: skip


@pytest.fixture
def s(session):
    session.add_all([Team(id=1, sport="nba", league="nba", name="Brooklyn Nets", short_name="BKN"), Team(id=2, sport="nba", league="nba", name="Orlando Magic", short_name="ORL")])
    session.flush()
    session.add_all([Player(id=10, team_id=2, name="Goga Bitadze", external_ids={"espn": "7"}), Player(id=11, team_id=1, name="Trey Murphy III"),
                     Game(id=1, sport="nba", league="nba", start_time=datetime(2026, 12, 19, 0, 30), home_team_id=1, away_team_id=2, status="final",
                          home_score=97, away_score=101, external_ids={"espn": "401"}),
                     Game(id=2, sport="nba", league="nba", start_time=datetime(2026, 12, 20, 0), home_team_id=1, away_team_id=2, status="scheduled")])  # fmt: skip
    session.commit()
    return session


def _pick(s, game=1, player=10, **kw):
    base = {"sport": "nba", "market": "player_points", "stat": "pts", "side": "under", "line": 5.5, "price": 1.8, "prob": 0.6, "bookmaker": "Winamax",
            "game_id": game, "player_id": player, "key": f"{player} {kw}", "title": "t", "bet": "b", "units": 1, "stake": 1, "sent_at": datetime(2026, 12, 18, 12)}  # fmt: skip
    s.add(lg := PickLog(**base | kw))
    s.commit()
    return lg


def _texts(beats):
    return [b["text"] or b["options"][0][0] for b in beats]


def test_moments_count_what_espn_says():
    assert [(m["total"], m["how"]) for m in tiktok.moments(PLAYS, "7", "pts")] == [(2, "mate"), (3, "tiro libre"), (6, "triple")]
    assert [m["how"] for m in tiktok.moments(PLAYS, "7", "pra")] == ["rebote", "asistencia", "mate", "tiro libre", "triple"]
    assert tiktok.moments(PLAYS, "7", "pra")[-1]["parts"] == {"pts": 6, "reb": 1, "ast": 1}
    assert tiktok.moments({}, "7", "pts") == []


def test_a_miss_is_told_with_the_play_that_broke_it(s):
    beats, caption = tiktok.last_night(s, _pick(s, result="loss", value=6), s.get(Game, 1), PLAYS)
    assert _texts(beats) == ["¡Bitadze! ¡Me has jodido la noche!", "Que yo dije que Goga Bitadze no pasaba de 5 puntos, ¿vale?",
                             "Y a falta de 41 segundos llevaba 3.", "¡Pues no!", "Va, triple... ¡y 6!", "¡Por 1! ¡Por 1!",
                             "Y encima su equipo ganó.", "<exhales> Bueno. Vale. Respiro."]  # fmt: skip
    assert caption == "¡BITADZE, POR 1! 😤 Dije que no pasaba de 5 puntos… y acabó con 6."
    assert beats[4]["viz"] | {"parts": ""} == {"kind": "meter", "from": 3, "value": 6, "limit": 5, "goal": False, "clock": "4º 41.3", "score": "BKN 90 · ORL 92", "parts": ""}


def test_plays_that_do_not_add_up_are_not_told(s):
    beats, _ = tiktok.last_night(s, _pick(s, result="loss", value=8), s.get(Game, 1), PLAYS)
    assert not [b for b in beats if b["viz"]["kind"] == "meter"]


def test_hits_and_short_misses_of_an_over(s):
    won, caption = tiktok.last_night(s, _pick(s, side="over", line=2.5, result="win", value=6), s.get(Game, 1), PLAYS)
    assert "Y en el tercer cuarto llevaba 2." not in _texts(won) and "Va, tiro libre... ¡y 3!" in _texts(won) and caption.startswith("¡TE LO DIJE!")
    short, caption = tiktok.last_night(s, _pick(s, side="over", line=7.5, result="loss", value=6), s.get(Game, 1), PLAYS)
    assert "Y a falta de 41 segundos llevaba 6. ¡Le faltaban 2!" in _texts(short) and caption.startswith("¡BITADZE, POR 2! 😤 Dije que llegaba a 8")


def _games(values):
    return [{"stats": {"pts": v}, "home": i % 2 == 0} for i, v in enumerate(values)]


def test_tonight_says_the_real_streak_and_the_last_miss(s):
    lg = _pick(s, game=2, player=11, side="over", line=9.5)
    beats, caption = tiktok.tonight(s, lg, s.get(Game, 2), _games([12, 8, 11, 14, 15, 10, 13, 12, 18, 11, 3]), True)
    assert _texts(beats)[:5] == ["Hoy voy con Trey Murphy, de los Nets.", "Y digo que llega a 10 puntos.", "¿Por qué? Pues porque ha llegado en 9 de sus últimos 10.",
                                 "Y en casa, como hoy, en 5 de 6.", "Eso sí, ojo: hace 2 partidos metió 8 puntos."]  # fmt: skip
    assert beats[2]["viz"]["values"] == [11, 18, 12, 13, 10, 15, 14, 11, 8, 12] and beats[2]["viz"]["goal"] is True
    assert caption == "Hoy voy con Trey Murphy: 10 puntos o más. ¿Llega o no llega? 🏀 #NBA #TreyMurphy #Nets #nbaespaña #baloncesto"
    assert clips.tags("Cooper Flagg", "Mavericks", "Los Angeles Lakers", "Nets") == "#NBA #CooperFlagg #Mavericks #LosAngelesLakers #nbaespaña"  # TikTok deja cinco
    both = json.dumps(beats, ensure_ascii=False) + caption
    assert not re.search(r"apuest|cuota|pick\b(?!\")|winamax|vip|telegram", both, re.IGNORECASE)


def test_the_story_is_the_last_video_or_the_closest_free_miss(s):
    far = _pick(s, result="loss", value=20)
    vip = _pick(s, result="loss", value=6, vip=True)
    gone = _pick(s, result="loss", value=6, withdrawn_at=datetime(2026, 12, 18, 20), player_id=11)
    assert tiktok.pick_yesterday(s, NOW, "") is None  # por mucho, del VIP o retirado: no se cuenta
    won = _pick(s, side="over", result="win", value=6)
    assert tiktok.pick_yesterday(s, NOW, "")[0].id == won.id
    near = _pick(s, result="loss", value=7)
    assert tiktok.pick_yesterday(s, NOW, "")[0].id == near.id
    assert tiktok.pick_yesterday(s, NOW, "Hoy voy con Trey Murphy: 10")[0].id == gone.id  # salió en el vídeo: se cuenta pase lo que pase
    assert vip.id and far.id


def _guion_of(n, name, players=()):
    return {"slug": name, "title": name, "about": name, "caption": "x", "players": list(players), "names": [], "beats": [{"text": "¿Y tú?", "viz": {"kind": "shout"}}]}


@pytest.fixture
def cloud(s, monkeypatch):
    """La nube, con formatos de mentira: cada uno apunta que le han preguntado."""
    asked, calls = [], []

    class Ok:
        raise_for_status = staticmethod(lambda: None)

    def fake(name, result=True, players=()):
        def f(n):
            asked.append(name)
            if result == "boom":
                raise RuntimeError("roto")
            return _guion_of(n, name, players) if result is True else result
        f.__name__ = name
        return f

    monkeypatch.setattr(tiktok.httpx, "post", lambda url, **kw: calls.append((url, kw["json"])) or Ok)
    for k, v in (("BUFFER_API_KEY", "k"), ("GH_TOKEN", "t"), ("GITHUB_REPOSITORY", "a/b")):
        monkeypatch.setenv(k, v)
    slots = {k: (a, b, {fake(f"{k}1"): 7, fake(f"{k}2", players=[10]): 7}) for k, (a, b, _) in tiktok.SLOTS.items()}
    monkeypatch.setattr(tiktok, "SLOTS", slots)
    return s, slots, fake, asked, calls


def _at(hour, minute=0, day=19):
    return datetime(2026, 12, day, hour - 1, minute, tzinfo=UTC)  # hora de Madrid


def test_one_video_per_slot_and_only_in_the_cloud(cloud, monkeypatch):
    s, _, _, _, calls = cloud
    monkeypatch.delenv("GITHUB_REPOSITORY")
    assert tiktok.send(_at(10)) == 0  # en el PC, nunca
    monkeypatch.setenv("GITHUB_REPOSITORY", "a/b")
    assert tiktok.send(_at(9)) == 0  # antes de las 9:30, nada
    assert [tiktok.send(_at(h, 31)) for h in (9, 10, 14, 18, 21, 22)] == [1, 0, 1, 1, 1, 0]
    assert [json.loads(b["inputs"]["guion"])["format"] for _, b in calls] == ["noche1", "jugador1", "dato1", "previa1"]
    assert calls[0][0].endswith("/a/b/actions/workflows/tiktok.yml/dispatches") and calls[0][1]["inputs"]["action"] == "make"
    assert "tiktok:2026-12-19:noche:noche1:" in s.scalars(select(AlertSent.key)).all()


def test_the_night_waits_for_every_result(cloud):
    s = cloud[0]
    s.get(Game, 1).home_score = None
    s.commit()
    assert tiktok.send(_at(10)) == 0
    assert tiktok.send(_at(13, 30)) == 1  # a la una y media ya no se espera más


def test_formats_take_turns_and_rest(cloud):
    s, slots, fake, asked, calls = cloud
    slots["dato"][2].update({fake("dato3"): 7})
    for day in (19, 20, 21, 22, 23):
        assert tiktok.send(_at(19, day=day)) == 1
    # a la cuarta, todos han salido hace menos de 7 días: se acorta el descanso a la mitad y vuelve el que más lleva sin salir
    assert [json.loads(b["inputs"]["guion"])["format"] for _, b in calls] == ["dato1", "dato2", "dato3", "dato1", "dato2"]


def test_a_broken_or_forbidden_format_gives_way_to_the_next(cloud, monkeypatch):
    s, slots, fake, asked, calls = cloud
    bad = _guion_of(None, "malo") | {"caption": "mi pick de hoy"}
    slots["jugador"] = (*slots["jugador"][:2], {fake("roto", "boom"): 7, fake("malo", bad): 7, fake("nada", None): 7, fake("bueno"): 7})
    assert tiktok.send(_at(15)) == 1
    assert asked == ["roto", "malo", "nada", "bueno"] and json.loads(calls[0][1]["inputs"]["guion"])["format"] == "bueno"


def test_an_empty_slot_is_not_tried_again_except_predictions(cloud):
    s, slots, fake, asked, _ = cloud
    for k in ("dato", "previa"):
        slots[k] = (*slots[k][:2], {fake(k, None): 1})
    assert [tiktok.send(_at(h)) for h in (19, 20, 22, 23)] == [0, 0, 0, 0]
    assert asked.count("dato") == 2 and asked.count("previa") == 4  # una vez con cada descanso; la previa, en cada pasada


def test_the_web_shows_up_every_other_day_before_the_last_question(cloud):
    calls = cloud[4]
    assert [tiktok.send(_at(15, day=d)) for d in (19, 20)] == [1, 1]
    kinds = [[b["viz"]["kind"] for b in json.loads(c["inputs"]["guion"])["beats"]] for _, c in calls]
    assert sorted(kinds) == [["shout"], ["web", "shout"]]
    assert tiktok.with_web(_guion_of(None, "x") | {"caption": "¿Lo tienes? 🏀 #NBA"})["caption"] == "¿Lo tienes? Más datos en gipsy365.com 🏀 #NBA"


def test_recent_players_are_skipped_old_keys_too(cloud, monkeypatch):
    s, *_ = cloud
    seen = []
    monkeypatch.setattr(tiktok, "choose", lambda n, slot, used: seen.append((n.skip, used)))
    s.add_all([AlertSent(key=k, channel="TIKTOK", sent_at=NOW) for k in ("tiktok:2026-12-18:11:900", "tiktok:2026-12-10:jugador:burst:10-12", "tiktok:2026-12-17:noche:recap:")])
    s.commit()
    tiktok.send(_at(15))
    tiktok.send(_at(22))
    assert seen[0] == ({10, 11, 12}, {"burst": "2026-12-10", "recap": "2026-12-17", "rage": "2026-12-18"})
    assert seen[1][0] == {11}  # en las predicciones descansan menos


def test_channel_keeps_only_what_can_still_be_published(monkeypatch):
    now = datetime(2026, 12, 20, 12, tzinfo=UTC)
    ago = lambda **kw: (now - timedelta(**kw)).isoformat()
    video = lambda mid, ends: {"id": mid, "content": "🎬 x", "timestamp": ago(days=2), "author": {"bot": True},
                               "components": [{"components": [{"custom_id": f"tt:ok:{int((now + timedelta(hours=ends)).timestamp())}:{'a' * 24}"}]}]}  # fmt: skip
    text = lambda mid, content, **kw: {"id": mid, "content": content, "timestamp": ago(days=3), "edited_timestamp": ago(**kw), "author": {"bot": True}}
    messages = [video("vale", 5), video("caducado", -1), text("recien", "✅ **Publicado", minutes=20), text("publicado", "✅ **Publicado", hours=2),
                text("en marcha", "🎬 x\n\n⏳ Publicando", hours=3), text("aviso", "⚠️ Este TikTok ha fallado", days=2),
                text("persona", "hola", days=9) | {"author": {}}]  # fmt: skip
    gone = []
    monkeypatch.setenv("DISCORD_TIKTOK_CHANNEL", "7")
    monkeypatch.setattr(tiktok.discord, "_bot", lambda method, path: gone.append(path.split("/")[-1]) or httpx.Response(204) if method == "DELETE"
                        else httpx.Response(200, json=messages))  # fmt: skip
    assert tiktok.clean(now) == 3 and gone == ["caducado", "publicado", "aviso"]


def test_a_video_about_someone_who_is_out_is_warned_once(s, monkeypatch):
    now, ends = datetime(2026, 12, 19, 20, tzinfo=UTC), int(datetime(2026, 12, 20, 0, tzinfo=UTC).timestamp())
    video = lambda mid, text, end=ends: {"id": mid, "content": text, "components": [{"components": [{"custom_id": f"tt:ok:{end}:{'a' * 24}"}, {"custom_id": f"tt:new:{end}"}]}]}
    messages = [video("suyo", "🎄 Magic en Nets, con Goga Bitadze"), video("otro", "🎬 Trey Murphy"), video("de ayer", "Goga Bitadze", ends - 86400),
                {"id": "ya publicado", "content": "Goga Bitadze", "components": []}]  # fmt: skip
    said = []
    monkeypatch.setenv("DISCORD_TIKTOK_CHANNEL", "7")
    monkeypatch.setattr(tiktok.discord, "_bot", lambda method, path, body=None: said.append(body) or httpx.Response(200, json={}) if method == "POST"
                        else httpx.Response(200, json=messages))  # fmt: skip
    assert tiktok.warn_out(now) == 0
    s.add(Injury(sport="nba", player_id=10, team_id=2, status="Out", comment="Rodilla", reported_at=now, source="espn"))
    s.add(before := Game(id=3, sport="nba", league="nba", start_time=datetime(2026, 12, 19, 21), home_team_id=2, away_team_id=1, status="scheduled"))
    s.commit()
    assert tiktok.warn_out(now) == 0  # su equipo juega otro antes: la baja puede ser de ese
    s.delete(before)
    s.commit()
    assert tiktok.warn_out(now) == 1 and tiktok.warn_out(now) == 0
    assert "**Goga Bitadze es baja** en este partido (Rodilla)" in said[0]["content"] and said[0]["message_reference"]["message_id"] == "suyo"


def test_a_timed_video_goes_out_once_at_its_hour_unless_someone_is_out(cloud, monkeypatch):
    s, _, _, _, calls = cloud
    at, ends = datetime(2026, 12, 19, 16, 30, tzinfo=UTC), int(datetime(2026, 12, 20, 22, tzinfo=UTC).timestamp())
    video = lambda mid, text: {"id": mid, "content": text, "components": [{"components": [{"custom_id": f"tt:ok:{ends}:{'a' * 24}"}]}]}
    timed = f"\n⏰ Sale solo <t:{int(at.timestamp())}:f>"
    messages, said = [video("1", "Trey Murphy" + timed), video("2", "Goga Bitadze" + timed), video("3", "Se puede publicar hasta <t:1:f>")], []
    monkeypatch.setenv("DISCORD_TIKTOK_CHANNEL", "7")
    monkeypatch.setattr(tiktok.discord, "_bot", lambda method, path, body=None: said.append((method, path, body)) or httpx.Response(200, json=messages))
    s.add(Injury(sport="nba", player_id=10, team_id=2, status="Out", reported_at=at, source="espn"))
    s.commit()
    assert tiktok.publish_timed(at - timedelta(minutes=2)) == 0 and not calls
    assert tiktok.publish_timed(at) == 1 and tiktok.publish_timed(at + timedelta(minutes=2)) == 0
    assert [c[1]["inputs"] for c in calls] == [{"action": "publish", "post": "a" * 24, "message": "1"}]
    (patch, path, body), (post, _, warning) = [x for x in said if x[0] != "GET"]
    assert patch == "PATCH" and path.endswith("/1") and body["components"] == [] and "⏳ Publicando" in body["content"]
    assert post == "POST" and "Goga Bitadze está de baja" in warning["content"] and warning["message_reference"]["message_id"] == "2"


def test_real_formats_never_say_what_tiktok_forbids():
    for _, _, formats in tiktok.SLOTS.values():
        assert all(f.__doc__ and rest >= 1 for f, rest in formats.items() if f is not clips.recap and f not in (clips.awards, clips.top_five))
    for line in [*tiktok.WEB_LINES, tiktok.WEB_TEXT, *tiktok.WEB["rows"], *(w for a in clips.AWARDS for w in a[2:5])]:
        assert not tiktok.BANNED.search(line)


def test_with_early_games_the_prediction_comes_before_them(cloud):
    s, calls = cloud[0], cloud[4]
    s.add(Game(id=3, sport="nba", league="nba", start_time=datetime(2026, 12, 25, 17), home_team_id=1, away_team_id=2, status="scheduled"))
    s.commit()
    assert [tiktok.send(_at(h, 31, day=25)) for h in (14, 18, 21)] == [1, 1, 1]
    assert [json.loads(b["inputs"]["guion"])["format"] for _, b in calls] == ["previa1", "dato1", "jugador1"]

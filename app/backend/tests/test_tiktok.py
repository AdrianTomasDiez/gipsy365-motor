import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from bet321.models import AlertSent, Game, PickLog, Player, Team
from bet321.notify import tiktok, x_replies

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
    assert caption == "Hoy voy con Trey Murphy: 10 puntos o más. ¿Llega o no llega? 🏀 #NBA #TreyMurphy #Nets #baloncesto"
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


def test_sent_once_a_day_and_only_in_the_cloud(s, monkeypatch):
    lg, calls = _pick(s, game=2, player=11, side="over", line=9.5), []
    monkeypatch.setattr(x_replies, "best_picks", lambda s, now: [(s.get(PickLog, lg.id), s.get(Game, 2), _games([12] * 10), 10)])
    monkeypatch.setattr(tiktok, "told", lambda now: "")

    class Ok:
        raise_for_status = staticmethod(lambda: None)

    monkeypatch.setattr(tiktok.httpx, "post", lambda url, **kw: calls.append((url, kw["json"])) or Ok)
    monkeypatch.setenv("BUFFER_API_KEY", "k")
    monkeypatch.setenv("GH_TOKEN", "t")
    monkeypatch.delenv("GITHUB_REPOSITORY", raising=False)
    assert tiktok.send(NOW) == 0  # en el PC, nunca
    monkeypatch.setenv("GITHUB_REPOSITORY", "a/b")
    assert tiktok.send(NOW - timedelta(hours=4)) == 0  # a las 10 todavía no
    assert (tiktok.send(NOW), tiktok.send(NOW + timedelta(hours=1))) == (1, 0)
    (url, body), = calls
    guion = json.loads(body["inputs"]["guion"])
    assert url.endswith("/a/b/actions/workflows/tiktok.yml/dispatches") and body["inputs"]["action"] == "make"
    assert guion["slug"] == "2026-12-19-murphy" and guion["start"] == 1797724800 and guion["names"] == ["Trey Murphy"]
    assert s.scalars(select(AlertSent.key)).all() == [f"tiktok:2026-12-19:11:{lg.id}"]
    assert tiktok.send(NOW + timedelta(days=1)) == 0  # el mismo jugador no se repite

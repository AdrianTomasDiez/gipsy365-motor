from datetime import UTC, datetime, timedelta

from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, PickLog, Player, PlayerGameStats, Team
from bet321.notify import discord, x_replies

NOW = datetime(2026, 12, 13, 18, tzinfo=UTC)


def test_replies_sound_like_a_person():
    out = x_replies.replies("Austin Reaves", "Luka Dončić", "pts", "over", 21.5, [30, 28, 26, 20], [21] * 8, "esta noche")
    assert out == ["Austin Reaves sin Luka está en 26 puntos por partido, con los dos en pista en 21",
                   "Pues ojo con Austin Reaves, 22 puntos o más en 3 de los 4 partidos sin Luka",
                   "Sin Luka yo esta noche veo a Austin Reaves con 22 puntos o más"]  # fmt: skip
    # con los dos hace más: no se compara
    assert x_replies.replies("Pascal Siakam", "Tyrese Haliburton", "pts", "over", 17.5, [22] * 4, [25] * 8, "hoy")[0] == (
        "Pascal Siakam sin Haliburton está en 22 puntos por partido")
    under = x_replies.replies("Cam Spencer Jr.", "Ty Jerome", "pra", "under", 28.5, [27] * 5, [20] * 5, "esta noche")
    assert under[1] == "Pues Cam Spencer no ha pasado de 28 entre puntos, rebotes y asistencias en los 5 partidos sin Jerome"
    for r in out + under:
        assert discord.tweet_len(r) <= 180 and not any(w in r.lower() for w in ("gipsy", "#", "http", "pick", "cuota"))


def test_score_needs_games_without_him_that_back_the_pick():
    with_ = [20] * 5
    assert x_replies.score([25, 24, 10], with_, "over", 17.5) == (True, 2 / 3, 3)
    assert x_replies.score([25, 24], with_, "over", 17.5) is None  # 2 partidos sin él: azar
    assert x_replies.score([40, 10, 10], with_, "over", 17.5) is None  # la media sí, pero solo 1 de 3
    assert x_replies.score([25, 24, 23], with_, "under", 17.5) is None  # va en contra del pick
    assert x_replies.score([1, 1, 1], with_, "under", 1.5) is None  # números tan bajos no interesan


def test_names_and_goals():
    assert [x_replies.short_name(n) for n in ("Kevin Porter Jr.", "Trey Murphy III", "Giannis Antetokounmpo", "Nikola Đurišić")] == [
        "Porter", "Murphy", "Giannis", "Durisic"]  # fmt: skip
    assert [x_replies.goal(*a) for a in (("over", 7.5), ("over", 8), ("under", 10.5), ("under", 8))] == [8, 9, 10, 7]


def _db():
    with SessionLocal() as s:
        s.add_all([Team(id=1, sport="nba", league="nba", name="Warriors", short_name="GSW"),
                   Team(id=2, sport="nba", league="nba", name="Lakers", short_name="LAL")])
        s.flush()
        s.add_all([Player(id=10, team_id=1, name="Hot"), Player(id=11, team_id=1, name="Cold"),
                   Player(id=12, team_id=2, name="Mild"), Player(id=13, team_id=2, name="Warm")])
        s.add_all(Game(id=90 + d, sport="nba", league="nba", start_time=datetime(2026, 12, d, 1), home_team_id=1,
                       away_team_id=2, status="scheduled") for d in (14, 15, 17))  # el partido de cada pasada del test
        for g in range(15):
            s.add(Game(id=g + 1, sport="nba", league="nba", start_time=datetime(2026, 11, 1 + g, 1), home_team_id=1,
                       away_team_id=2, status="final", home_score=100, away_score=90))
        s.flush()
        for g in range(15):
            last = g >= 10
            for pid, team, pts in ((10, 1, 36 if last else 14), (11, 1, 10 if last else 28), (12, 2, 20),
                                   (13, 2, 26 if last else 16)):
                s.add(PlayerGameStats(player_id=pid, game_id=g + 1, team_id=team, minutes=30, stats={"pts": pts}))
        s.commit()


def _log(i, pid, **kw):
    base = {"key": f"k{i}", "sent_at": datetime(2026, 12, 13, 10), "game_id": 104, "sport": "nba", "market": "player_points", "stat": "pts",
            "side": "over", "line": 20.5, "title": "t", "bet": "+20,5 puntos X", "bookmaker": "b", "price": 1.9, "prob": 0.6, "units": 1, "stake": 1}  # fmt: skip
    return PickLog(id=i, player_id=pid, **base | kw)


def _setup(monkeypatch, *logs, out=("Baja",)):
    """Las bajas de los Warriors: jugaron los partidos 1-10 y faltaron en los 11-15 (Hot pasa de 14 a 36 puntos)."""
    _db()
    with SessionLocal() as s:
        s.add_all(logs)
        s.commit()
    mates = [{"id": 100 + i, "name": n, "played": set(range(1, 11)), "first": datetime(2026, 10, 20, tzinfo=UTC)} for i, n in enumerate(out)]
    monkeypatch.setattr(x_replies.picks, "absent_teammates", lambda s: {1: mates})
    monkeypatch.setattr(x_replies.bajas, "_starter", lambda s, pid: True)
    monkeypatch.setenv("DISCORD_WEBHOOK_X_REPLIES", "https://example.invalid/hook")
    facts, real = [], x_replies.card.render_fact
    monkeypatch.setattr(x_replies.images, "for_pick", lambda s, p: {"photo": None, "home_logo": None, "away_logo": None})
    monkeypatch.setattr(x_replies.card, "render_fact", lambda fact, **pics: facts.append(fact) or real(fact, **pics))
    sent, gone = [], []
    monkeypatch.setattr(discord, "send_tweet", lambda url, content, images, search: sent.append((content, images, search)) or f"m{len(sent)}")
    monkeypatch.setattr(discord, "delete_tweet", lambda url, mid: gone.append(mid) or True)
    return mates, facts, sent, gone


def test_one_reply_per_absence_and_only_with_a_live_free_pick(monkeypatch):
    mates, facts, sent, gone = _setup(
        monkeypatch, _log(1, 10), _log(2, 11, side="under"), _log(3, 12), _log(4, 10, vip=True), _log(5, 10, withdrawn_at=datetime(2026, 12, 13)),
        _log(6, 10, result="win"), _log(7, None, market="totals", stat=None), _log(8, 10, game_id=105))  # fmt: skip
    assert x_replies.send(NOW) == 1 and x_replies.send(NOW) == 0  # el 1 (más de) gana al 2 (menos de); el 3 es del otro equipo
    content, images, search = sent[0]
    assert content.startswith("🚑 **Baja es baja** (GSW–LAL, 02:00) y tenemos pick: +20,5 puntos X") and content.count("```") == 6
    assert "Hot sin Baja está en 36 puntos por partido, con los dos en pista en 14" in content
    assert search.startswith('"Baja" (baja OR out') and images[0][1][1:4] == b"PNG" and gone == []
    assert facts[0]["chart"][1] == "5/5 CON 21 O MÁS" and facts[0]["tiles"][0] == ("Con Baja", "14,0", "en 10 partidos", False)
    mates.clear()  # al final juega: fuera
    assert x_replies.send(NOW) == 0 and gone == ["m1"]


def test_two_absences_do_not_repeat_the_pick_and_it_goes_at_tip_off(monkeypatch):
    *_, gone = _setup(monkeypatch, _log(1, 10), out=("Uno", "Dos"))
    assert x_replies.send(NOW) == 1
    assert x_replies.send(NOW + timedelta(hours=8)) == 0 and gone == ["m1"]  # ya ha empezado
    with SessionLocal() as s:
        assert not s.query(AlertSent).filter(AlertSent.key.like("xbaja:%")).count()


def test_no_absence_no_reply(monkeypatch):
    *_, sent, _ = _setup(monkeypatch, _log(1, 10), out=())
    assert x_replies.send(NOW) == 0 and sent == []


def test_streak_of_the_day_is_the_pick_that_hits_the_most(monkeypatch):
    # Warm: 26 y 26... en los 5 últimos y 16 antes; Mild: 20 siempre
    _, facts, *_ = _setup(monkeypatch, _log(1, 12, line=19.5), _log(2, 13, line=15.5, prob=0.5), _log(3, 11, line=20.5), _log(4, 10, line=5.5, vip=True))
    with SessionLocal() as s:
        lg, game, games, hits = x_replies.pick_streak(s, NOW, set())
        assert (lg.id, hits) == (1, 10)  # los dos cumplen 10 de 10: el de más probabilidad
        assert x_replies._pick_card(s, lg, game, games)[1:4] == b"PNG" and facts[0]["big"] == "+19,5"
        assert x_replies.pick_streak(s, NOW, {12})[0].id == 2
        assert x_replies.pick_streak(s, NOW, {12, 13}) is None  # Cold cumple 5 de 10 y el VIP no cuenta
    assert x_replies.streak_text("Goga Bitadze", "pts", "under", 10.5, 9, "Nets", "esta noche") == (
        "🔥 Goga Bitadze no ha pasado de 10 puntos en 9 de sus últimos 10 partidos.\n\nEsta noche, contra Nets 👀")
    assert "ha llegado a 8 rebotes en sus últimos 10 partidos" in x_replies.streak_text("X", "reb", "over", 7.5, 10, "Y", "hoy")

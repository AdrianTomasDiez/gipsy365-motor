from datetime import UTC, datetime, timedelta

from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, Injury, PickLog, Player, PlayerGameStats, Team
from bet321.notify import buffer, discord, x_replies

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
    monkeypatch.setattr(discord, "send_tweet", lambda url, content, images, searches: sent.append((content, images, searches)) or f"m{len(sent)}")
    monkeypatch.setattr(discord, "delete_tweet", lambda url, mid: gone.append(mid) or True)
    return mates, facts, sent, gone


def test_one_reply_per_absence_and_only_with_a_live_free_pick(monkeypatch):
    mates, facts, sent, gone = _setup(
        monkeypatch, _log(1, 10), _log(2, 11, side="under"), _log(3, 12), _log(4, 10, vip=True), _log(5, 10, withdrawn_at=datetime(2026, 12, 13)),
        _log(6, 10, result="win"), _log(7, None, market="totals", stat=None), _log(8, 10, game_id=105))  # fmt: skip
    assert x_replies.send(NOW) == 1 and x_replies.send(NOW) == 0  # el 1 (más de) gana al 2 (menos de); el 3 es del otro equipo
    content, images, [(_, search)] = sent[0]
    assert content.startswith("🚑 **Baja es baja** (GSW–LAL, 02:00) y tenemos pick: +20,5 puntos X") and content.count("```") == 6
    assert "Hot sin Baja está en 36 puntos por partido, con los dos en pista en 14" in content
    assert search.startswith('("Baja" OR (Baja Warriors)) lang:es') and "-pick" in search and images[0][1][1:4] == b"PNG" and gone == []
    assert facts[0]["chart"][1] == "5/5 con 21 o más" and facts[0]["tiles"][0] == ("Con Baja", "14,0", False)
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


def test_streak_detail_only_says_what_backs_the_pick():
    bet = "Goga Bitadze", "pts", "under", 10.5
    assert x_replies.streak_detail(*bet, [9, 2], [4, 20], "Nets") == "Bitadze promedia 5,5 puntos esta temporada y la última vez contra Nets hizo 4."
    assert x_replies.streak_detail(*bet, [20, 2], [4], "Nets") == "Bitadze la última vez contra Nets hizo 4."
    assert x_replies.streak_detail(*bet, [20, 2], [], "Nets") == ""


def test_guide_once_a_night_and_again_if_a_pick_is_withdrawn(monkeypatch):
    *_, sent, gone = _setup(monkeypatch, _log(1, 12, line=19.5), _log(2, 13, line=15.5, prob=0.5), _log(3, 13, line=14.5, prob=0.4))
    monkeypatch.setattr(discord, "get_tweet", lambda url, mid: {"id": mid})
    assert x_replies.send_guide(NOW - timedelta(hours=1)) == 0  # 18:00: aún no
    assert x_replies.send_guide(NOW) == 1 and x_replies.send_guide(NOW + timedelta(minutes=2)) == 0  # 19:00, una vez
    body, images, searches = sent[0]
    assert body.count("```") == 8 and images == [] and len(body) < 2000  # Warm sale una vez aunque tenga dos picks
    assert "Ahí coincidimos, Mild ha llegado a 20 puntos en los últimos 10" in body and "Yo también voy con Warm, ha llegado a 16 puntos" in body
    assert "2. **Mild, Warm:**" in body and "3. **Medios NBA:**" in body
    assert "Ojo esta noche con Mild, ha llegado a 20 puntos en los últimos 10" in body
    assert [label for label, _ in searches] == ["Aficionados", "Mild", "Warm", "Medios NBA"]
    assert searches[1][1] == '("Mild" OR (Mild Lakers)) lang:es -filter:replies -from:Gipsy365'
    assert not any("?" in q for _, q in searches)  # con «?» X no enseña nada
    assert searches[-1][1].startswith("(from:NBAspain OR from:") and all(len(discord.x_search(q)) <= 512 for _, q in searches)  # tope de Discord
    with SessionLocal() as s:
        s.get(PickLog, 1).withdrawn_at = datetime(2026, 12, 13, 19)
        s.commit()
    assert x_replies.send_guide(NOW + timedelta(hours=1)) == 1 and gone == ["m1"] and "Mild" not in sent[1][0]
    with SessionLocal() as s:
        s.get(PickLog, 2).withdrawn_at = datetime(2026, 12, 13, 20)
        s.commit()
    monkeypatch.setattr(discord, "get_tweet", lambda url, mid: None)  # el dueño ya la quitó: no vuelve
    assert x_replies.send_guide(NOW + timedelta(hours=2)) == 0 and gone == ["m1"]
    assert x_replies.send_guide(NOW + timedelta(hours=18)) == 0 and gone == ["m1", "m2"]  # al día siguiente se borra


def test_guide_waits_for_picks_until_nine(monkeypatch):
    *_, sent, _ = _setup(monkeypatch)
    assert x_replies.send_guide(NOW) == 0
    assert x_replies.send_guide(NOW + timedelta(hours=2)) == 1 and "```" not in sent[0][0] and "2. **Medios NBA:**" in sent[0][0]
    with SessionLocal() as s:
        s.query(Game).filter(Game.status == "scheduled").delete()
        s.query(AlertSent).delete()
        s.commit()
    assert x_replies.send_guide(NOW + timedelta(hours=2)) == 0  # sin partidos no hay guía


def test_tweeted_player_out_is_told_once_on_x_and_not_picked_again(monkeypatch):
    *_, sent, _ = _setup(monkeypatch, _log(1, 12, line=19.5), _log(2, 13, line=15.5), _log(3, 10, line=19.5))
    said, ok = [], [False, True]
    monkeypatch.setattr(buffer, "quote", lambda name, text: said.append(text) or ok[len(said) - 1])
    with SessionLocal() as s:
        # tuiteados: Mild (1) y Warm (2); Hot (3) no
        s.add_all([AlertSent(key=k, channel="BUFFER", sent_at=NOW) for k in ("buffer:racha:12:2026-12-13:1", "buffer:racha:13:2026-12-13:2", "buffer:racha:10:2026-12-01")])
        s.commit()
        assert x_replies.send_out(NOW) == 0
        s.add_all([Injury(sport="nba", player_id=p, status=st, reported_at=NOW, source="t") for p, st in ((12, "Out"), (13, "Questionable"), (10, "Out"))])
        s.add(Game(id=89, sport="nba", league="nba", start_time=NOW + timedelta(hours=1), home_team_id=2, away_team_id=1, status="scheduled"))
        s.commit()
        assert [lg.id for lg, _ in x_replies.live_picks(s, NOW)] == [2]  # aunque la casa aún los ofrezca
        assert x_replies.send_out(NOW) == 0 and not said  # juega otro partido antes: la baja es de ese
        s.query(Game).filter(Game.id == 89).delete()
        s.commit()
    assert x_replies.send_out(NOW + timedelta(hours=8)) == 0  # ya ha empezado
    assert x_replies.send_out(NOW) == 1 and x_replies.send_out(NOW) == 0
    assert said == ["Pues Mild es baja esta noche. Este pick queda anulado"]
    body, _, searches = sent[0]  # no ha salido en X: aviso para ponerlo a mano
    assert said[0] in body and searches == [("Ver el tuit", "from:Gipsy365 Mild")]
    with SessionLocal() as s:
        s.query(AlertSent).filter(AlertSent.key.like("xout:%")).delete()
        s.commit()
    assert x_replies.send_out(NOW) == 1 and x_replies.send_out(NOW) == 0 and len(said) == 2 and len(sent) == 1  # en X sí: sin aviso


def test_a_traded_player_is_not_picked(monkeypatch):
    _setup(monkeypatch, _log(1, 12, line=19.5), _log(2, 13, line=15.5))
    with SessionLocal() as s:
        s.add(Team(id=3, sport="nba", league="nba", name="Nuggets", short_name="DEN"))
        s.flush()
        s.get(Player, 12).team_id = 3
        s.commit()
        assert [lg.id for lg, _ in x_replies.live_picks(s, NOW)] == [2]


def test_the_pick_of_an_early_game_goes_first_and_the_guide_moves(monkeypatch):
    *_, sent, _ = _setup(monkeypatch, _log(1, 12, line=19.5), _log(2, 13, line=15.5, prob=0.5))
    with SessionLocal() as s:
        pick = lambda hour: x_replies.pick_streak(s, NOW.replace(hour=hour), set())[0].id
        s.add(Game(id=89, sport="nba", league="nba", start_time=datetime(2026, 12, 13, 17), home_team_id=2, away_team_id=1, status="scheduled"))  # 18:00
        s.flush()
        s.get(PickLog, 2).game_id = 89
        s.commit()
        assert [pick(h) for h in (12, 15, 16, 17)] == [1, 1, 2, 1]  # de lejos, el mejor; a punto de empezar, el suyo; empezado, ya no
        assert [f"{t:%H:%M}" for t in x_replies.early_tips(s, NOW.date())] == ["18:00"]
        assert not x_replies.early_tips(s, NOW.date() - timedelta(days=1))
    assert x_replies.send_guide(NOW.replace(hour=14)) == 0 and x_replies.send_guide(NOW.replace(hour=15)) == 1  # 16:00, y no a las 19:00

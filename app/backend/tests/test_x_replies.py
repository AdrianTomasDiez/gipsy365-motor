from datetime import UTC, datetime, timedelta

from bet321.db import SessionLocal
from bet321.models import Game, Player, PlayerGameStats, Team
from bet321.notify import alerts, discord, x_replies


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
    monkeypatch.setattr(x_replies, "_absence_card", lambda *a: b"png")
    monkeypatch.setenv("DISCORD_WEBHOOK_X_REPLIES", "https://example.invalid/hook")
    sent = []
    monkeypatch.setattr(discord, "send_tweet", lambda url, content, images, search: sent.append((content, images)) or "m1")
    now = datetime(2026, 12, 13, 18, tzinfo=UTC)
    assert x_replies.send(now) == 3  # tope diario
    assert x_replies.send(now) == 0  # no repite
    content, imgs = sent[0]
    assert content.startswith("💬 Para responder a cuentas de NBA (p. ej. cuando anuncien la baja de Baja 0)\n```\n")
    assert imgs == [("baja.png", b"png")]


def test_streak_hot_cold_and_too_few_games():
    hot = x_replies.streak([14] * 10 + [30] * 5)  # temporada 19,3; últimos 5 a 30
    assert hot and hot[0] and hot[1] == 30
    cold = x_replies.streak([28] * 10 + [10] * 5)  # temporada 22; últimos 5 a 10
    assert cold and not cold[0]
    assert x_replies.streak([14] * 4 + [30] * 5) is None  # 9 partidos: pocos
    assert x_replies.streak([8] * 10 + [20] * 5) is None  # temporada < 15: no interesa
    t = x_replies.streak_text("Jonathan Kuminga", True, 30, 19.3, "Lakers")
    assert t.startswith("🔥 Jonathan Kuminga está on fire: 30,0 pts de media en sus últimos 5 partidos (19,3 en la temporada)")
    assert "contra Lakers" in t and "Gipsy365" in t and discord.tweet_len(t) <= discord.TWEET_MAX
    assert x_replies.streak_text("X", False, 10, 22, "Y").startswith("🥶 X no anda fino: 10,0 pts")


def _streak_db():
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


def test_send_streaks_biggest_two_and_no_repeat(monkeypatch):
    _streak_db()
    monkeypatch.setenv("DISCORD_WEBHOOK_X_REPLIES", "https://example.invalid/hook")
    monkeypatch.setattr(x_replies, "_streak_card", lambda *a: b"png")
    sent = []
    monkeypatch.setattr(discord, "send_tweet", lambda url, content, images, search: sent.append((content, images)) or "m1")
    now = datetime(2026, 12, 13, 18, tzinfo=UTC)
    assert x_replies.send_streaks(now) == 2  # Hot (+17,6) y Cold (-12): Warm (+6,7) se queda fuera por el tope
    assert "🔥 Hot está on fire" in sent[0][0] and "contra Lakers" in sent[0][0] and sent[0][1] == [("racha.png", b"png")]
    assert "🥶 Cold no anda fino" in sent[1][0] and "contra Lakers" in sent[1][0]
    assert x_replies.send_streaks(now) == 0  # tope del día
    assert x_replies.send_streaks(now + timedelta(days=1)) == 1  # al día siguiente: solo Warm (Hot y Cold, hace < 3 días)
    assert "Warm" in sent[2][0]
    assert x_replies.send_streaks(now + timedelta(days=3)) == 2  # pasados 3 días se pueden repetir


def _star_mocks(monkeypatch, sent):
    monkeypatch.setenv("DISCORD_WEBHOOK_STAR_NBA", "https://discord.test/star-nba")
    monkeypatch.setenv("DISCORD_WEBHOOK_X_REPLIES", "https://discord.test/x-replies")
    monkeypatch.setattr(alerts.discord, "pick_embed", lambda p: {"title": "x"})
    monkeypatch.setattr(alerts.discord, "bet_text", lambda p: p["bet"])
    monkeypatch.setattr(alerts, "_image", lambda *a: b"PNG")
    monkeypatch.setattr(alerts.discord, "send_one", lambda url, embed, image=None: ("c", "m1"))
    monkeypatch.setattr(discord, "send_tweet", lambda url, content, images, search: sent.append((url, content, images)) or "m2")


def _pick(edge, bet):
    return ("PICKS_NBA", {"edge": edge, "bet": bet, "price": 1.9, "player": None, "title": bet,
                          "game": {"start_time": "2026-12-14T01:00:00+00:00", "sport": "nba"}})


def test_second_pick_goes_to_x_replies_once(session, monkeypatch):
    sent = []
    _star_mocks(monkeypatch, sent)
    alerts._post_star(session, [_pick(0.30, "Uno"), _pick(0.10, "Tres"), _pick(0.20, "Dos")])
    assert len(sent) == 1 and sent[0][0] == "https://discord.test/x-replies" and sent[0][2] == [("pick.png", b"PNG")]
    assert sent[0][1].startswith("💬 Para responder a cuentas de NBA (pick nº2 de la jornada)\n```\n")
    assert "Nos gusta mucho Dos" in sent[0][1]
    tweet = sent[0][1].split("```")[1].strip("\n")
    assert discord.tweet_len(tweet) <= discord.TWEET_MAX
    # misma jornada otra vez (la estrella se borró y sale otra): el nº2 no se repite
    session.query(alerts.AlertSent).filter(alerts.AlertSent.key.like("star%")).delete()
    alerts._post_star(session, [_pick(0.30, "Uno"), _pick(0.20, "Dos")])
    assert len(sent) == 1


def test_no_second_pick_with_one_and_star_survives_errors(session, monkeypatch):
    sent = []
    _star_mocks(monkeypatch, sent)
    alerts._post_star(session, [_pick(0.30, "Uno")])
    assert sent == []
    session.query(alerts.AlertSent).delete()
    monkeypatch.setattr(x_replies, "send_second", lambda *a: 1 / 0)
    alerts._post_star(session, [_pick(0.30, "Uno"), _pick(0.20, "Dos")])  # no revienta
    assert session.query(alerts.AlertSent).filter(alerts.AlertSent.key.like("star:%")).count() == 1


def _drawn(monkeypatch):
    """Lo que se dibuja, sin buscar fotos en internet: la tarjeta sale de verdad con render_fact."""
    facts, real = [], x_replies.card.render_fact
    monkeypatch.setattr(x_replies.images, "for_pick", lambda s, p: {"photo": None, "home_logo": None, "away_logo": None})
    monkeypatch.setattr(x_replies.card, "render_fact", lambda fact, **pics: facts.append(fact) or real(fact, **pics))
    return facts


def test_cards_carry_the_stats_of_the_two_stretches(monkeypatch):
    _streak_db()
    today = datetime.now(UTC)
    with SessionLocal() as s:  # la tarjeta mira el próximo partido de verdad y la temporada de hoy
        for g in s.query(Game):
            g.start_time = (today + timedelta(hours=5) if g.status == "scheduled" else today - timedelta(days=20 - g.id)).replace(tzinfo=None)
        s.commit()
        season = x_replies._season("nba", today.date())
        if x_replies._season("nba", (today - timedelta(days=20)).date()) != season:
            return  # los 20 días pillan el cambio de temporada: no hay nada que comparar
        facts = _drawn(monkeypatch)
        assert x_replies._streak_card(s, 10, True, 36, 21.3)[1:4] == b"PNG"
        mate = {"name": "Baja", "played": set(range(1, 9)), "first": today - timedelta(days=30)}
        assert x_replies._absence_card(s, 10, mate, 29.7, 14, 7)[1:4] == b"PNG"
    streak, absence = facts
    assert streak["chart"][1] == "5/10 SOBRE SU MEDIA" and len(streak["games"]) == 10
    assert streak["tiles"][-1][:3] == ("Pts contra LAL", "21,3", "en 15 partidos")
    assert absence["oks"] == [True] * 5 + [False] * 5 and absence["chart"][1] == "5/5 SIN ÉL, SOBRE ESA MEDIA"
    assert absence["tiles"][-1][1] == "7" and absence["game"]["home"]["short_name"] == "GSW"

from datetime import UTC, datetime, timedelta

from bet321.db import SessionLocal
from bet321.models import Game, PickLog, Player, PlayerGameStats, Team
from bet321.notify import discord, x_replies


def test_replies_sound_like_a_person_and_only_use_facts_that_hold():
    seen = set()
    for turn in range(3):
        for args in (("Jusuf Nurkić", "reb", "over", 7.5, [9, 8, 11, 9, 5] * 2), ("Luka Dončić", "pra", "over", 44.5, [50, 45, 68] * 4),
                     ("Goga Bitadze", "pts", "under", 10.5, [9, 16, 6, 6, 8] * 2), ("Darius Garland", "ast", "under", 1.5, [1] * 10)):  # fmt: skip
            out = x_replies.replies(*args, "esta noche", turn)
            assert len(out) == 3 and out[2].startswith("¿")
            seen.update(out)
    for t in seen:
        assert discord.tweet_len(t) <= 180 and not any(w in t.lower() for w in ("gipsy", "#", "http", "pick", "cuota", "📊"))
    assert len(seen) == 36  # ninguna frase repetida
    assert "Nurkic lleva 8 rebotes o más en 8 de los últimos 10, ojo esta noche" in seen
    assert "Yo veo a Luka con 45 o más entre puntos, rebotes y asistencias esta noche. Viene de 50, 45 y 68" in seen
    assert "Yo no veo a Bitadze pasando de 10 puntos esta noche. Está en 9 de media esta temporada" in seen  # el 16 no se esconde: no dice «viene de»
    assert "¿Cuántas asistencias le ponéis a Garland esta noche? Yo digo que no pasa de 1" in seen
    # ningún dato lo apoya: sin dato y la opinión a secas
    assert x_replies.replies("X Y", "pts", "over", 20.5, [5] * 10, "hoy", 0)[0] == "Yo veo a Y con 21 puntos o más hoy"


def test_names_and_goals():
    assert [x_replies.short_name(n) for n in ("Kevin Porter Jr.", "Trey Murphy III", "Giannis Antetokounmpo", "Nikola Đurišić")] == [
        "Porter", "Murphy", "Giannis", "Durisic"]  # fmt: skip
    assert [x_replies.goal(*a) for a in (("over", 7.5), ("over", 8), ("under", 10.5), ("under", 8))] == [8, 9, 10, 7]


def _log(i, pid, **kw):
    base = {"key": f"k{i}", "sent_at": datetime(2026, 12, 13, 10), "game_id": 94 + 10, "sport": "nba", "market": "player_points", "stat": "pts",
            "side": "over", "line": 20.5, "title": "t", "bet": "+20,5 puntos X", "bookmaker": "b", "price": 1.9, "prob": 0.6, "units": 1, "stake": 1}  # fmt: skip
    return PickLog(id=i, player_id=pid, **base | kw)


def test_only_live_free_player_picks_get_replies(monkeypatch):
    _streak_db()
    now = datetime(2026, 12, 13, 18, tzinfo=UTC)
    with SessionLocal() as s:
        s.add_all([_log(1, 10), _log(2, 11, vip=True), _log(3, 12, withdrawn_at=datetime(2026, 12, 13)), _log(4, 13, result="win"),
                   _log(5, None, market="totals", stat=None), _log(6, 13, game_id=105)])  # 6: partido de dentro de más de 24 h
        s.commit()
    monkeypatch.setenv("DISCORD_WEBHOOK_X_REPLIES", "https://example.invalid/hook")
    monkeypatch.setattr(x_replies, "_pick_card", lambda *a: b"png")
    sent, gone = [], []
    monkeypatch.setattr(discord, "send_tweet", lambda url, content, images, search: sent.append((content, images, search)) or f"m{len(sent)}")
    monkeypatch.setattr(discord, "delete_tweet", lambda url, mid: gone.append(mid) or True)
    assert x_replies.send(now) == 1 and x_replies.send(now) == 0  # solo el 1, y una vez
    content, images, search = sent[0]
    assert content.startswith("💬 **Hot** · pick de la web: +20,5 puntos X (GSW–LAL, 02:00)") and content.count("```") == 6
    assert images == [("dato.png", b"png")] and search == "Hot" and gone == []
    with SessionLocal() as s:  # pierde su valor: fuera; si vuelve a valer, sale otra vez
        s.get(PickLog, 1).withdrawn_at = datetime(2026, 12, 13, 19)
        s.commit()
        assert x_replies.send(now) == 0 and gone == ["m1"]
        s.get(PickLog, 1).withdrawn_at = None
        s.commit()
    assert x_replies.send(now) == 1
    assert x_replies.send(now + timedelta(hours=8)) == 1 and gone == ["m1", "m2"]  # empezó el partido: fuera; ya toca el 6


def test_streak_hot_cold_and_too_few_games():
    hot = x_replies.streak([14] * 10 + [30] * 5)  # temporada 19,3; últimos 5 a 30
    assert hot and hot[0] and hot[1] == 30
    cold = x_replies.streak([28] * 10 + [10] * 5)  # temporada 22; últimos 5 a 10
    assert cold and not cold[0]
    assert x_replies.streak([14] * 4 + [30] * 5) is None  # 9 partidos: pocos
    assert x_replies.streak([8] * 10 + [20] * 5) is None  # temporada < 15: no interesa
    t = x_replies.streak_text("Jonathan Kuminga", True, 30, 19.3, "Lakers", "\n\n#NBA")
    assert t.startswith("🔥 Jonathan Kuminga está on fire: 30,0 pts de media en sus últimos 5 partidos (19,3 en la temporada)")
    assert "contra Lakers" in t and t.endswith("👀\n\n#NBA") and discord.tweet_len(t) <= discord.TWEET_MAX
    assert x_replies.streak_text("X", False, 10, 22, "Y", "").startswith("🥶 X no anda fino: 10,0 pts")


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


def test_streaks_today_biggest_first_without_the_recent_ones():
    _streak_db()
    now = datetime(2026, 12, 13, 18, tzinfo=UTC)
    with SessionLocal() as s:
        assert [(p.name, rival) for p, rival, _ in x_replies.streaks_today(s, now, set())] == [("Hot", "Lakers"), ("Cold", "Lakers"), ("Warm", "Warriors")]
        assert [p.name for p, *_ in x_replies.streaks_today(s, now, {10, 11})] == ["Warm"]


def _drawn(monkeypatch):
    """Lo que se dibuja, sin buscar fotos en internet: la tarjeta sale de verdad con render_fact."""
    facts, real = [], x_replies.card.render_fact
    monkeypatch.setattr(x_replies.images, "for_pick", lambda s, p: {"photo": None, "home_logo": None, "away_logo": None})
    monkeypatch.setattr(x_replies.card, "render_fact", lambda fact, **pics: facts.append(fact) or real(fact, **pics))
    return facts


def test_cards_of_a_streak_and_a_pick(monkeypatch):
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
        assert x_replies._pick_card(s, _log(1, 11, side="under", line=12.5, game_id=104))[1:4] == b"PNG"
    streak, pick = facts
    assert streak["chart"][1] == "5/10 SOBRE SU MEDIA" and len(streak["games"]) == 10 and streak["big"] == "+14,7"
    assert streak["tiles"][-1][:3] == ("Pts contra LAL", "21,3", "en 15 partidos")
    assert (pick["big"], pick["value"], pick["good"]) == ("-12,5", 19, False)  # 5 de 10: no se pinta de verde
    assert pick["chart"][1] == "5/10 CON 12 O MENOS" and pick["tiles"][0] == ("Últimos 5", "10,0", "de media", True)

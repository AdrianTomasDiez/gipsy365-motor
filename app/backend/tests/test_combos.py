from datetime import UTC, date, datetime, timedelta

import pytest

from bet321 import cloud, combos
from bet321.db import SessionLocal
from bet321.models import Combo, Game, Odds, Player, PlayerGameStats, Team

NOW = datetime(2026, 12, 5, 16, 30, tzinfo=UTC)  # 17:30 en Madrid
DAY = date(2026, 12, 5)
NIGHT = datetime(2026, 12, 6, 1, 0, tzinfo=UTC)  # 02:00 en Madrid: partido de la noche del 5


def _seed(session, n_games=4):
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="AAA"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="BBB")])
    session.flush()
    for g in range(1, n_games + 1):
        session.add(Game(id=g, sport="nba", league="nba", start_time=NIGHT.replace(tzinfo=None), home_team_id=1,
                         away_team_id=2, status="scheduled"))
        session.add_all([Player(id=10 * g + k, team_id=1, name=f"P{g}{k}") for k in (1, 2)])
    session.commit()


def _odds(session, game, player, price, ref="logro", market="player_points", line=19.5):
    session.add(Odds(game_id=game, market=market, player_id=player, line=line, side="over", bookmaker="Winamax",
                     price=price, ref=ref, fetched_at=NOW.replace(tzinfo=None)))


def _analysis(game, player, prob, start=NIGHT, market="player_points", line=19.5, side="over"):
    return {"game": {"id": game, "start_time": start.isoformat(), "home": {"id": 1, "short_name": "AAA"},
                     "away": {"id": 2, "short_name": "BBB"}},
            "player": {"id": player, "name": f"P{player}"}, "market": market, "line": line, "side": side, "prob": prob}


def test_pick_legs_two_per_game_only_logros_and_filters(session, monkeypatch):
    _seed(session)
    session.add(Player(id=13, team_id=1, name="P13"))
    session.flush()
    _odds(session, 1, 11, 1.50)
    _odds(session, 1, 12, 1.60)  # mismo partido: entra (MyMatch, hasta 2 por partido)
    _odds(session, 1, 13, 1.45)  # la tercera del mismo partido: fuera
    _odds(session, 2, 21, 1.80, ref=None)  # 2 vías: no se combina
    _odds(session, 2, 22, 2.00)
    _odds(session, 3, 31, 2.50)  # cuota fuera de 1,30-2,20
    _odds(session, 3, 32, 1.40)
    _odds(session, 4, 41, 1.70)  # prob. < 0,60
    session.commit()
    rows = [_analysis(1, 11, 0.80), _analysis(1, 12, 0.70), _analysis(1, 13, 0.78), _analysis(2, 21, 0.90), _analysis(2, 22, 0.65),
            _analysis(3, 31, 0.95), _analysis(3, 32, 0.75), _analysis(4, 41, 0.55),
            _analysis(4, 42, 0.99, start=NIGHT + timedelta(days=1))]  # otro día
    monkeypatch.setattr(combos, "prop_rows", lambda *a, **k: ((r, 20) for r in rows))
    legs = combos.pick_legs(session, "nba", DAY)
    assert [(leg["player_id"], leg["price"], leg["bet"]) for leg in legs] == [
        (11, 1.50, "+20 PUNTOS"), (13, 1.45, "+20 PUNTOS"), (32, 1.40, "+20 PUNTOS"), (22, 2.00, "+20 PUNTOS")]
    assert legs[0]["home"] == "AAA" and legs[0]["away_id"] == 2
    assert (legs[0]["market"], legs[0]["line"]) == ("player_points", 19.5)  # para liquidarla
    rows[:] = [r for r in rows if r["player"]["id"] in (11, 22)]  # solo 2: no hay combinada
    assert combos.pick_legs(session, "nba", DAY) == []


def test_leg_texts():
    assert combos._bet("nba", "player_points_rebounds_assists", 29.5) is None  # no se combina en Winamax
    assert combos._bet("nba", "player_blocks", 2.5) == "+3 TAPONES"
    assert combos._bet("nba", "player_threes", 2.5) == "+3 TRIPLES"
    assert combos._bet("football", "player_goals", 0.5) == "MARCA"
    assert combos._bet("football", "player_goals", 1.5) is None
    assert combos._bet("football", "player_shots_on_target", 1.5) == "+2 TIROS A PUERTA"


class Reply:
    is_success = True

    def json(self):
        return {"id": "999"}


def test_draft_as_soon_as_there_is_one_and_better_ones_replace_it(monkeypatch):
    sent = []
    legs = [{"name": "x", "game_id": 1}] * 3
    monkeypatch.setenv("DISCORD_COMBO_DRAFT_CHANNEL", "123")
    monkeypatch.setattr(combos, "pick_legs", lambda s, sport, day: legs)
    monkeypatch.setattr(combos, "render", lambda s, c: b"png")
    monkeypatch.setattr(combos.discord, "_bot", lambda *a: sent.append(a) or Reply())
    combos.drafts(NOW - timedelta(hours=9))  # sábado 8:30: el fin de semana, en silencio hasta las 9
    assert sent == []
    combos.drafts(NOW)  # en cuanto hay combinada: los dos deportes
    combos.drafts(NOW + timedelta(minutes=15))  # la misma: nada
    assert len(sent) == 2
    _, path, payload, files = sent[0]
    assert path == "/channels/123/messages" and "files[0]" in files
    assert payload["components"][0]["components"][0]["custom_id"].startswith("combo:")
    sent.clear()
    legs = [{"name": "x", "game_id": 1}] * 4  # sale una con más selecciones: se cambia
    combos.drafts(NOW + timedelta(minutes=30))
    assert [a[0] for a in sent] == ["DELETE", "POST", "DELETE", "POST"]
    assert sent[1][2]["content"].startswith("🔄 Ahora con 4 selecciones.")
    with SessionLocal() as s:
        assert s.query(Combo).count() == 4 and s.query(Combo).filter(Combo.draft_message_id.is_not(None)).count() == 2


def test_draft_without_channel_or_failed_send_retries_later(monkeypatch):
    monkeypatch.setattr(combos, "pick_legs", lambda s, sport, day: [{"name": "x"}] * 3)
    monkeypatch.setattr(combos, "render", lambda s, c: b"png")
    assert combos.post_draft("nba", DAY) is False  # sin canal: nada
    monkeypatch.setenv("DISCORD_COMBO_DRAFT_CHANNEL", "123")
    monkeypatch.setattr(combos.discord, "_bot", lambda *a: None)
    assert combos.post_draft("nba", DAY) is False
    with SessionLocal() as s:
        assert s.query(Combo).count() == 0  # sin borrador no queda combinada guardada


def test_tick_runs_the_drafts(monkeypatch):
    calls = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: calls.append(fn.__name__))
    monkeypatch.setattr(cloud, "_slots", lambda now: [])
    cloud.tick(NOW)
    assert "drafts" in calls


@pytest.mark.parametrize("bad", ["", "1", "x:2", "1:1.0", "1:2000", "1:2:5"])
def test_combo_value_is_validated(bad):
    with pytest.raises(SystemExit):
        combos.parse(bad)


def test_publish_is_idempotent(session, monkeypatch):
    session.add(Combo(id=7, sport="nba", day=DAY, legs=[]))
    session.commit()
    sent = []
    monkeypatch.setenv("DISCORD_WEBHOOK_COMBOS_NBA", "https://hook")
    monkeypatch.setattr(combos, "render", lambda s, c: b"png")
    monkeypatch.setattr(combos.discord, "send_files", lambda url, text, imgs: sent.append(text) or "1")
    deleted = []
    monkeypatch.setenv("DISCORD_COMBO_DRAFT_CHANNEL", "99")
    monkeypatch.setattr(combos.discord, "_bot", lambda method, path, *a: deleted.append((method, path)) or type("R", (), {"is_success": True})())
    with SessionLocal() as s:
        s.get(Combo, 7).draft_message_id = "555"
        s.commit()
    assert combos.parse("7:8,75") == (7, 8.75)
    assert combos.publish("7:8.75") == "publicada"
    assert combos.publish("7:8.75") == "ya publicada"
    assert deleted == [("DELETE", "/channels/99/messages/555")]  # el borrador se va del canal al publicar
    assert sent == ["🎲 Combinada NBA de hoy · cuota 8,75 en Winamax"]
    with SessionLocal() as s:
        c = s.get(Combo, 7)
        assert c.price == 8.75 and c.posted_at is not None and c.draft_message_id is None and c.message_id == "1"
        s.add(Combo(id=8, sport="nba", day=DAY, legs=[]))
        s.add(Combo(id=9, sport="nba", day=DAY, legs=[]))
        s.commit()
    assert combos.publish("8:3") == "sustituida por la 9"  # botón de un borrador viejo


def test_render_combo_draft_and_final():
    from bet321.notify.card import render_combo

    legs = [{"name": "Luka Dončić", "bet": "+25 PUNTOS", "price": 1.55, "prob": 0.7, "rates": {"L5": [4, 5], "L10": [7, 10], "L20": [12, 20]}, "home": "LAL", "away": "BOS"}] * 3
    for png in (render_combo("Combinada NBA", "05/12", legs), render_combo("Combinada NBA", "05/12", legs, price=8.75)):
        assert png.startswith(b"\x89PNG")


def test_logro_and_two_way_of_the_same_line_are_both_kept(session):
    # el logro suele pagar menos que el "más de" del 2 vías: si solo quedara la más alta, la combinada no lo vería
    from sqlalchemy import select

    from bet321.collectors.odds import store_odds_snapshot

    _seed(session, 1)
    row = {"market": "player_points", "player_id": 11, "line": 19.5, "side": "over", "bookmaker": "Winamax"}
    store_odds_snapshot(session, NOW, [(1, row | {"price": 1.90}), (1, row | {"price": 1.70, "ref": "logro"})])
    session.commit()
    store_odds_snapshot(session, NOW + timedelta(minutes=15), [(1, row | {"price": 1.90}), (1, row | {"price": 1.70, "ref": "logro"})])
    session.commit()
    assert sorted((o.price, o.ref or "") for o in session.scalars(select(Odds))) == [(1.70, "logro"), (1.90, "")]


def _leg(game, player, bet, line, market="player_points"):
    return {"name": f"P{player}", "bet": bet, "game_id": game, "player_id": player, "market": market, "line": line}


def test_settle_marks_the_card_and_keeps_a_balance(session, monkeypatch):
    _seed(session, 3)
    msgs, edits = [], []
    monkeypatch.setenv("DISCORD_WEBHOOK_COMBOS_NBA", "https://hook")
    monkeypatch.setattr(combos.discord, "send_files", lambda url, text, imgs: msgs.append(text) or "2")
    monkeypatch.setattr(combos.discord, "edit_content", lambda url, mid, text: edits.append((mid, text)) or True)
    legs = [_leg(1, 11, "+20 PUNTOS", 19.5), _leg(2, 21, "+5 REBOTES", 4.5, "player_rebounds"),
            {"name": "P31", "bet": "5+ ASISTENCIAS", "game_id": 3, "player_id": 31}]  # una de antes del 06/12: solo texto
    session.add(Combo(id=1, sport="nba", day=DAY, legs=legs, price=8.0, posted_at=NOW, message_id="77"))
    session.add(Combo(id=2, sport="nba", day=DAY, legs=[_leg(1, 12, "+10 PUNTOS", 9.5)], price=1.5, posted_at=NOW))
    session.commit()
    after = NIGHT + timedelta(hours=4)
    assert combos.settle(after) == 0 and msgs == []  # sin marcadores: nada
    game = session.get(Game, 1)
    game.home_score, game.away_score = 100, 90
    session.add_all([PlayerGameStats(player_id=11, game_id=1, team_id=1, stats={"pts": 25}),
                     PlayerGameStats(player_id=12, game_id=1, team_id=1, stats={"pts": 4})])
    session.commit()
    assert combos.settle(after) == 1  # la 2 falla; la 1 sigue esperando sus otros partidos
    assert msgs[0].startswith("❌ **Combinada NBA del 05/12: fallada**") and "❌ P12 · +10 PUNTOS (4)" in msgs[0]
    assert msgs[0].endswith("Fun bets: 1 jugadas · 0 acertadas · -10,00 € con 10 € en cada una")
    for g, pid, stats in ((2, 21, {"reb": 7}), (3, 31, {"ast": 5})):
        session.get(Game, g).home_score, session.get(Game, g).away_score = 100, 90
        session.add(PlayerGameStats(player_id=pid, game_id=g, team_id=1, stats=stats))
    session.commit()
    assert combos.settle(after) == 1
    assert msgs[1].startswith("✅ **Combinada NBA del 05/12: ¡acertada!** · cuota 8,00 → 80,00 € con 10 €")
    assert "✅ P31 · 5+ ASISTENCIAS (5)" in msgs[1] and "+60,00 €" in msgs[1]  # -10 + 70
    assert edits == [("77", "✅ ACERTADA · 🎲 Combinada NBA del 05/12 · cuota 8,00 en Winamax")]
    assert combos.settle(after) == 0  # ya liquidadas

from datetime import UTC, date, datetime, timedelta

import pytest

from bet321 import cloud, combos
from bet321.db import SessionLocal
from bet321.models import AlertSent, Combo, Game, Odds, Player, Team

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


def test_pick_legs_one_per_game_only_logros_and_filters(session, monkeypatch):
    _seed(session)
    _odds(session, 1, 11, 1.50)
    _odds(session, 1, 12, 1.60)  # mismo partido, menos prob.: fuera (sería un MyMatch)
    _odds(session, 2, 21, 1.80, ref=None)  # 2 vías: no se combina
    _odds(session, 2, 22, 2.00)
    _odds(session, 3, 31, 2.50)  # cuota fuera de 1,30-2,20
    _odds(session, 3, 32, 1.40)
    _odds(session, 4, 41, 1.70)  # prob. < 0,60
    session.commit()
    rows = [_analysis(1, 11, 0.80), _analysis(1, 12, 0.70), _analysis(2, 21, 0.90), _analysis(2, 22, 0.65),
            _analysis(3, 31, 0.95), _analysis(3, 32, 0.75), _analysis(4, 41, 0.55),
            _analysis(4, 42, 0.99, start=NIGHT + timedelta(days=1))]  # otro día
    monkeypatch.setattr(combos, "prop_rows", lambda *a, **k: ((r, 20) for r in rows))
    legs = combos.pick_legs(session, "nba", DAY)
    assert [(leg["player_id"], leg["price"], leg["bet"]) for leg in legs] == [
        (11, 1.50, "+20 PUNTOS"), (32, 1.40, "+20 PUNTOS"), (22, 2.00, "+20 PUNTOS")]
    assert legs[0]["home"] == "AAA" and legs[0]["away_id"] == 2
    rows.remove(rows[5])  # sin la del partido 3 solo quedan 2: no hay combinada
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


def test_draft_once_a_day_and_only_from_its_hour(monkeypatch):
    sent = []
    monkeypatch.setenv("DISCORD_COMBO_DRAFT_CHANNEL", "123")
    monkeypatch.setattr(combos, "pick_legs", lambda s, sport, day: [{"name": "x"}] * 3)
    monkeypatch.setattr(combos, "render", lambda s, c: b"png")
    monkeypatch.setattr(combos.discord, "_bot", lambda *a: sent.append(a) or Reply())
    combos.drafts(NOW - timedelta(hours=7))  # 10:30: ni fútbol ni NBA
    assert sent == []
    combos.drafts(NOW)  # 17:30: los dos
    combos.drafts(NOW + timedelta(minutes=15))  # la pasada siguiente: ya hechos
    assert len(sent) == 2
    _, path, payload, files = sent[0]
    assert path == "/channels/123/messages" and "files[0]" in files
    assert payload["components"][0]["components"][0]["custom_id"].startswith("combo:")
    with SessionLocal() as s:
        assert {c.draft_message_id for c in s.query(Combo)} == {"999"}
        assert s.query(AlertSent).filter(AlertSent.key == f"cloud:combo:nba:{DAY}").count() == 1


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
        assert c.price == 8.75 and c.posted_at is not None and c.draft_message_id is None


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

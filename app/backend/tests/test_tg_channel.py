from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from bet321.models import AlertSent, Game, Injury, PickLog, Player, Team
from bet321.notify import telegram, tg_channel

DAY = datetime(2026, 12, 20, tzinfo=UTC)
at = lambda h, m=0: DAY + timedelta(hours=h - 1, minutes=m)  # hora de Madrid (invierno)


@pytest.fixture
def channel(session, monkeypatch):
    """Lo que llega al canal gratis: (texto, botones, en silencio). Nada sale a Telegram."""
    sent, dropped = [], []
    for k, v in (("TELEGRAM_BOT_TOKEN", "t"), ("TELEGRAM_PUBLIC_CHAT_ID", "pub"), ("WHOP_URL", "https://whop.test")):
        monkeypatch.setenv(k, v)

    def photo(chat, png, caption, reply_markup=None, silent=False, token=None):
        assert chat == "pub" and png[1:4] == b"PNG"
        sent.append((caption, [b[0]["text"] for b in reply_markup["inline_keyboard"]], silent))
        return len(sent)

    monkeypatch.setattr(telegram, "send_photo", photo)
    monkeypatch.setattr(telegram, "drop_public", lambda mid: dropped.append(mid) or True)
    session.add_all([Team(id=1, sport="nba", league="nba", name="Raptors", short_name="TOR"),
                     Team(id=2, sport="nba", league="nba", name="Rockets", short_name="HOU")])  # fmt: skip
    session.flush()
    session.add_all([Player(id=10, team_id=2, name="Jabari Smith Jr."), Player(id=11, team_id=2, name="Alperen Şengün")])
    # ayer a las 21:00, esta madrugada a las 2:00 (la misma jornada) y esta noche a las 21:30
    session.add_all([Game(id=i, sport="nba", league="nba", start_time=t.replace(tzinfo=None), home_team_id=1, away_team_id=2, status="scheduled")
                     for i, t in ((1, at(-3)), (2, at(2)), (3, at(21, 30)))])  # fmt: skip
    session.commit()
    return sent, dropped


def _log(session, i, game, **over):
    session.add(PickLog(**{"key": f"k{i}", "sent_at": DAY, "game_id": game, "sport": "nba", "market": "player_points", "player_id": 10, "stat": "pts",
                           "side": "over", "line": 12.5, "title": "T", "bet": f"+12,5 puntos J{i}", "bookmaker": "Paf", "price": 1.8, "prob": 0.7,
                           "prudent_prob": 0.625, "units": 1.0, "stake": 0.0} | over))  # fmt: skip
    session.commit()


def test_results_go_out_once_at_ten_with_the_vip_and_change_if_one_settles_later(session, channel):
    sent, dropped = channel
    _log(session, 1, 1, result="win")
    _log(session, 2, 2, result="loss", vip=True)
    _log(session, 3, 2)  # sin liquidar
    _log(session, 4, 3)  # el de esta noche no es de esta jornada
    assert tg_channel.publish(at(9, 58)) == 0 and tg_channel.publish(at(10)) == 0  # falta uno: se espera
    assert tg_channel.publish(at(16)) == 0  # por la tarde ya no se cuenta lo de ayer
    assert tg_channel.publish(at(12)) == 1 and tg_channel.publish(at(12, 2)) == 0
    text, buttons, silent = sent[0]
    assert "Resultados del 19/12: 1 acierto y 1 fallo · -0,20 u" in text and "★ VIP +12,5 puntos J2" in text and "J1" not in text
    assert len(buttons) == 2 and not silent
    session.scalar(select(PickLog).where(PickLog.key == "k3")).result = "win"
    session.commit()
    assert tg_channel.publish(at(13)) == 1 and "2 aciertos y 1 fallo" in sent[1][0] and sent[1][2] and dropped == [1]
    assert list(session.scalars(select(AlertSent.key))) == ["tg-results:2026-12-19:3:2"]


def test_pick_of_the_day_once_with_its_reason_and_another_player_tomorrow(session, channel, monkeypatch):
    sent, _ = channel
    _log(session, 1, 3)
    _log(session, 2, 3, player_id=11)
    logs = {lg.player_id: lg for lg in session.scalars(select(PickLog))}
    game = session.get(Game, 3)
    games = [{"home": False, "opponent": {"id": 1, "short_name": "TOR"}, "stats": {"pts": 18}}] * 10
    asked = []
    monkeypatch.setattr(tg_channel.x_replies, "pick_streak", lambda s, now, recent: asked.append(recent) or next(
        ((logs[p], game, games, 9) for p in (10, 11) if p not in recent), None))
    monkeypatch.setattr(tg_channel.x_replies, "live_picks", lambda s, now: [None] * 5)
    monkeypatch.setattr(tg_channel.tracking, "price_now", lambda *a: 1.76)
    monkeypatch.setattr(tg_channel.images, "for_pick", lambda s, pick: {})
    assert tg_channel.publish(at(13, 58)) == 0
    assert tg_channel.publish(at(14)) == 1 and tg_channel.publish(at(14, 2)) == 0
    text, buttons, silent = sent[0]
    assert "PICK DEL DÍA · NBA" in text and "Hoy a las 21:30" in text and "Jabari Smith Jr. · Más de 12,5 puntos" in text
    assert "Cuota <b>1,76</b> en Paf <i>(vale hasta 1,60)</i>" in text and "Hoy hay 4 picks gratis más" in text
    assert "Lo ha cumplido en 9 de sus últimos 10 partidos. Smith promedia 18,0 puntos esta temporada" in text
    assert buttons == ["📋 Ver todos los picks de hoy"] and not silent
    assert tg_channel.publish(at(24 + 14)) == 1 and asked[-1] == {10} and "Alperen Şengün" in sent[1][0]


def test_player_out_corrects_the_pick_of_the_day_and_the_list_once(session, channel, monkeypatch):
    _log(session, 1, 3)
    _log(session, 2, 3, player_id=11)
    pick = session.scalar(select(PickLog).where(PickLog.key == "k1"))
    session.add(AlertSent(key=f"tg-pick:2026-12-20:10:77:{pick.id}", channel="TELEGRAM", sent_at=DAY))
    session.commit()
    edits, lists, ok = [], [], [None, True]
    monkeypatch.setattr(telegram, "edit_message", lambda chat, mid, text, **k: edits.append((mid, text, k["photo"])) or ok[len(edits) - 1])
    monkeypatch.setattr(telegram, "send_public_day", lambda text, mid, silent=False: lists.append(text) or 5)
    monkeypatch.setattr(tg_channel.x_replies, "pick_streak", lambda *a: None)
    tg_channel.publish(at(15))
    assert not edits and not lists  # nadie es baja
    session.add(Injury(sport="nba", player_id=10, status="Out", reported_at=DAY, source="t"))
    session.commit()
    for m in (2, 4, 6):  # la primera falla Telegram, la segunda sale y ya no se repite
        tg_channel.publish(at(15, m))
    mid, text, photo = edits[-1]
    assert len(edits) == 2 and (mid, photo) == (77, True)
    assert "PICK ANULADO · Jabari Smith Jr. no juega esta noche" in text and "<s>🎯 +12,5 puntos J1</s>" in text
    assert lists[-1].count("🚑 no juega") == 1 and "J2" in lists[-1].split("🚑 no juega")[1]


def test_a_closed_week_sends_its_calendar_once(session, channel, monkeypatch):
    sent, _ = channel
    monkeypatch.setattr(tg_channel.x_replies, "pick_streak", lambda *a: None)
    _log(session, 1, 1, result="win", market="h2h", player_id=None)
    _log(session, 2, 1, result="loss", market="h2h", player_id=None)
    noon = at(12) + timedelta(days=2)
    assert tg_channel.publish(at(12) + timedelta(days=1)) == 0  # el 21 la semana sigue abierta
    sent.clear()
    assert tg_channel.publish(noon) == 1 and tg_channel.publish(noon + timedelta(minutes=2)) == 0
    text, _, silent = sent[0]
    assert "Semana del 15/12 al 21/12" in text and "✅ 1 aciertos · ❌ 1 fallos" in text and "-0,20 u" in text and silent


def test_no_pick_no_message(session, channel, monkeypatch):
    monkeypatch.setattr(tg_channel.x_replies, "pick_streak", lambda *a: None)
    assert tg_channel.publish(at(15)) == 0 and channel[0] == []


def test_results_without_image_list_every_pick():
    lg = SimpleNamespace(result="win", bet="+12,5 puntos J1", title="T", price=1.8, units=1.0, value=20, vip=False)
    assert "+12,5 puntos J1 (20)" in telegram.jornada_summary_text([lg], "19/12")

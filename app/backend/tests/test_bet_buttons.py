from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select

from bet321 import tracking
from bet321.models import AlertSent, PickBet, PickLog
from bet321.notify import bet_buttons, discord, worker
from tests.test_tracking import ADRI, NOW, VIC, _log, _setup


def test_post_buttons_only_open_forum_picks_once(session, monkeypatch):
    _setup(session, start=NOW + timedelta(hours=3))
    forum = _log(session, key="pick:1:1", channel_id="55", message_id="55")
    _log(session, key="pick:1:2", channel_id="66", message_id="77")  # canal normal (VIP privado): sin botón
    calls = []

    def bot(method, path, body=None, files=None):
        calls.append((method, path, body))
        return SimpleNamespace(is_success=True)

    monkeypatch.setattr(discord, "_bot", bot)
    assert bet_buttons.post_buttons(NOW) == 1
    assert calls[0][:2] == ("POST", "/channels/55/messages")
    button = calls[0][2]["components"][0]["components"][0]
    assert (button["type"], button["style"], button["custom_id"]) == (2, 1, f"bet:{forum.id}")
    assert session.scalar(select(AlertSent.key)) == f"betbtn:{forum.id}"
    assert bet_buttons.post_buttons(NOW) == 0  # ya lo tiene
    assert bet_buttons.post_buttons(NOW + timedelta(hours=4)) == 0  # ya empezado


def test_post_buttons_retries_when_discord_fails(session):
    _setup(session, start=NOW + timedelta(hours=3))
    _log(session, channel_id="55", message_id="55")
    assert bet_buttons.post_buttons(NOW) == 0  # conftest: _bot devuelve None
    assert session.scalar(select(AlertSent.key)) is None


def test_apply_bet_edits_creates_and_updates_locked_bets(session):
    _setup(session, start=NOW + timedelta(hours=3))
    lg = _log(session, bets=[(ADRI, 1.0)])
    edits = [{"pick_id": lg.id, "discord_id": ADRI, "stake": 2.0, "price": 1.9},
             {"pick_id": lg.id, "discord_id": VIC, "stake": 5.0, "price": 2.1},  # solo unidades: sin euros
             {"pick_id": lg.id, "discord_id": "333", "stake": 3.0, "price": 2.0}]  # no lleva balance
    assert tracking.apply_bet_edits(session, edits, NOW) == 2
    bets = {b.user_id: (b.stake, b.price, b.locked) for b in session.scalars(select(PickBet))}
    assert bets == {ADRI: (2.0, 1.9, True), VIC: (None, 2.1, True)}
    assert session.get(PickLog, lg.id).placed is True
    assert tracking.apply_bet_edits(session, edits, NOW) == 0  # nada nuevo


def test_apply_edits_reads_applies_and_acks(session, monkeypatch):
    _setup(session, start=NOW + timedelta(hours=3))
    lg = _log(session)
    edit = {"pick_id": lg.id, "discord_id": ADRI, "discord_name": "A", "stake": 2.0, "price": 1.9, "updated_at": 5}
    acked = []
    monkeypatch.setattr(worker, "bet_edits", lambda: [edit])
    monkeypatch.setattr(worker, "ack_bet_edits", acked.append)
    assert bet_buttons.apply_edits(NOW) == 1
    assert acked == [[edit]]
    monkeypatch.setattr(worker, "bet_edits", lambda: None)  # Worker caído: no se toca nada
    assert bet_buttons.apply_edits(NOW) == 0


def test_ack_sends_only_keys(monkeypatch):
    sent = []
    monkeypatch.setattr(worker, "_call", lambda method, path, body=None: sent.append((method, path, body)) or {})
    assert worker.ack_bet_edits([{"pick_id": 1, "discord_id": "1", "stake": 2, "price": 1.9, "updated_at": 5}])
    assert sent == [("DELETE", "/bet-edits", [{"pick_id": 1, "discord_id": "1", "updated_at": 5}])]

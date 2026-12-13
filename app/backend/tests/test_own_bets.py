from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import select

from bet321 import tracking
from bet321.models import AlertSent, OwnBet
from bet321.notify import alerts, discord, own_bets, worker
from tests.test_tracking import ADRI, NOW, VIC


def _row(id=1, user=ADRI, result=None, stake=10.0, price=2.0, created=NOW):
    return {"id": id, "discord_id": user, "book": "Bet365", "what": "Over 2,5 goles", "price": price, "stake": stake,
            "result": result, "created_at": created.isoformat().replace("+00:00", "Z")}


def test_apply_own_bets_upserts_settles_and_deletes(session):
    assert tracking.apply_own_bets(session, [_row(), _row(2, VIC), _row(3, "333")], NOW) == 1  # VIC sin euros, 333 fuera
    assert [b.id for b in session.scalars(select(OwnBet))] == [1]
    assert tracking.apply_own_bets(session, [_row()], NOW) == 0  # nada nuevo
    assert tracking.apply_own_bets(session, [_row(result="win")], NOW + timedelta(hours=1)) == 1
    bet = session.get(OwnBet, 1)
    assert (bet.result, bet.settled_at.replace(tzinfo=None)) == ("win", tracking._naive(NOW + timedelta(hours=1)))
    tracking.apply_own_bets(session, [_row()], NOW)  # vuelve a pendiente
    assert session.get(OwnBet, 1).settled_at is None
    assert tracking.apply_own_bets(session, [_row(result="deleted")], NOW) == 1
    assert session.scalar(select(OwnBet)) is None


def test_bank_counts_settled_own_bets_and_respects_before(session):
    tracking.apply_own_bets(session, [_row(1), _row(2, stake=5.0)], NOW)
    assert tracking.bank(session, ADRI) == 100.0  # pendientes: no cuentan aún
    tracking.apply_own_bets(session, [_row(1, result="win")], NOW)
    tracking.apply_own_bets(session, [_row(2, stake=5.0, result="loss")], NOW + timedelta(days=1))
    assert tracking.bank(session, ADRI) == 105.0  # +10 −5
    assert tracking.bank(session, ADRI, NOW + timedelta(hours=1)) == 110.0  # la perdida aún no estaba liquidada


def test_staked_today_counts_own_bets_of_today(session):
    tracking.apply_own_bets(session, [_row(1, stake=7.0), _row(2, stake=3.0, created=NOW - timedelta(days=1))], NOW)
    assert tracking.staked_today(session, NOW, ADRI) == 7.0


def test_apply_reads_applies_and_acks(session, monkeypatch):
    acked, rows = [], [_row()]
    monkeypatch.setattr(worker, "own_bets", lambda: rows)
    monkeypatch.setattr(worker, "ack_own_bets", acked.append)
    assert own_bets.apply(NOW) == 1
    assert acked == [rows]
    monkeypatch.setattr(worker, "own_bets", lambda: None)  # Worker caído: no se toca nada
    assert own_bets.apply(NOW) == 0


def test_post_button_once_per_euro_bettor(session, monkeypatch):
    calls = []
    monkeypatch.setenv("DISCORD_WEBHOOK_BALANCE", "https://hook")
    monkeypatch.setattr(discord, "channel_of", lambda url: "99")
    monkeypatch.setattr(discord, "_bot", lambda m, p, body=None, files=None: calls.append((m, p, body)) or SimpleNamespace(is_success=True))
    assert own_bets.post_button(NOW) == 1  # el amigo va sin euros
    assert calls[0][:2] == ("POST", "/channels/99/messages")
    assert calls[0][2]["components"][0]["components"][0]["custom_id"] == "own:new"
    assert session.scalar(select(AlertSent.key)) == f"own-button:{ADRI}"
    assert own_bets.post_button(NOW) == 0


def test_clean_old_keeps_the_button(monkeypatch):
    old = (NOW - timedelta(days=5)).isoformat()
    msgs = [{"id": "1", "timestamp": old, "components": [{"components": [own_bets.BUTTON]}]}, {"id": "2", "timestamp": old}]
    monkeypatch.setenv("DISCORD_WEBHOOK_BALANCE", "https://hook")
    monkeypatch.setattr(discord, "channel_of", lambda url: "99")
    monkeypatch.setattr(discord, "_bot", lambda *a, **k: SimpleNamespace(is_success=True, json=lambda: msgs))
    monkeypatch.setattr(discord, "delete_message", lambda url, mid: True)
    assert alerts._clean_old("BALANCE", NOW, 2) == ["2"]


def test_panel_shows_own_bets(session):
    tracking.apply_own_bets(session, [_row(1, result="win"), _row(2, stake=4.0)], NOW)
    embed = alerts.panel_embeds(session, ADRI, NOW)[-1]
    assert embed["title"] == "🧾 Apuestas propias"
    assert "+10,00 €" in embed["description"] and "Bet365 · Over 2,5 goles @ 2,00 · 4,00 €" in embed["description"]
    assert all(e["title"] != "🧾 Apuestas propias" for e in alerts.panel_embeds(session, VIC, NOW))

"""Botón "➕ Apuesta propia" en el canal de balance: cada persona con euros apunta las apuestas que hace fuera de los
picks. El Worker (app/worker) guarda el formulario en D1; aquí se pone el botón y se pasan a su banca real
(tracking.apply_own_bets). No cuentan en la banca de Gipsy (los picks)."""

import logging
from datetime import UTC, datetime

from sqlalchemy import select

from bet321 import tracking
from bet321.db import SessionLocal
from bet321.models import AlertSent
from bet321.notify import alerts, discord, worker

log = logging.getLogger(__name__)

TEXT = "🧾 Apunta aquí las apuestas que hagas por tu cuenta (fuera de los picks). Cuentan en tu banca real, no en la de Gipsy."
BUTTON = {"type": 2, "style": 1, "label": "➕ Apuesta propia", "custom_id": "own:new"}


def post_button(now: datetime | None = None) -> int:
    """Un mensaje con el botón en el canal de balance de cada persona con euros, una sola vez (alerts._clean_old no
    lo borra). Lo publica el bot (un webhook no puede llevar botones). Devuelve cuántos se ponen."""
    now = now or datetime.now(UTC)
    sent = 0
    with SessionLocal() as s:
        for user, who in tracking.BETTORS.items():
            key = f"own-button:{user}"
            if who.get("bank") is None or s.scalar(select(AlertSent.id).where(AlertSent.key == key)):
                continue
            url = alerts._webhook(who["channel"])
            cid = url and discord.channel_of(url)  # el canal del webhook es el que usa el bot
            r = cid and discord._bot("POST", f"/channels/{cid}/messages",
                                     {"content": TEXT, "components": [{"type": 1, "components": [BUTTON]}]})
            if not r or not r.is_success:
                continue  # se reintenta en la pasada siguiente
            s.add(AlertSent(key=key, channel=who["channel"], sent_at=now))
            s.commit()
            sent += 1
    return sent


def apply(now: datetime | None = None) -> int:
    """Lee del Worker las apuestas propias nuevas o cambiadas, las guarda y se las confirma. Devuelve cuántas cambian."""
    rows = worker.own_bets()
    if not rows:
        return 0
    with SessionLocal() as s:
        changed = tracking.apply_own_bets(s, rows, now)
    worker.ack_own_bets(rows)
    return changed

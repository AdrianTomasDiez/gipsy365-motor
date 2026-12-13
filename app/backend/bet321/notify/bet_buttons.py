"""Botón "✏️ Mi apuesta" en cada pick de Discord: cada persona apunta sus euros y su cuota en un formulario.

El Worker (app/worker/src/interactions.js) guarda el formulario en D1; aquí se pone el botón y se pasa lo apuntado
al balance de cada persona (tracking.apply_bet_edits).
"""

import logging
from datetime import UTC, datetime

from sqlalchemy import select

from bet321 import tracking
from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, PickLog
from bet321.notify import discord, worker

log = logging.getLogger(__name__)

TEXT = "¿Lo has apostado? Pulsa para apuntar euros y cuota."
SILENT = 4096  # SUPPRESS_NOTIFICATIONS: el botón no avisa a quien sigue la publicación


def _body(pick_id: int) -> dict:
    button = {"type": 2, "style": 1, "label": "✏️ Mi apuesta", "custom_id": f"bet:{pick_id}"}
    return {"content": TEXT, "flags": SILENT, "components": [{"type": 1, "components": [button]}]}


def post_buttons(now: datetime | None = None) -> int:
    """Un mensaje con el botón dentro de cada publicación de pick (foro) que aún no lo tiene y no ha empezado.
    Los picks de un canal normal (channel_id != message_id) no llevan botón. Devuelve cuántos se ponen."""
    now = now or datetime.now(UTC)
    sent = 0
    with SessionLocal() as s:
        done = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like("betbtn:%"))))
        rows = s.scalars(select(PickLog).join(Game, Game.id == PickLog.game_id).where(
            PickLog.message_id.is_not(None), PickLog.channel_id == PickLog.message_id, PickLog.result.is_(None),
            Game.start_time > tracking._naive(now))).all()  # fmt: skip
        for lg in rows:
            key = f"betbtn:{lg.id}"
            if key in done:
                continue
            r = discord._bot("POST", f"/channels/{lg.channel_id}/messages", _body(lg.id))
            if r is None or not r.is_success:
                continue  # se reintenta en la pasada siguiente
            s.add(AlertSent(key=key, channel=lg.channel_id, sent_at=now))  # como alerts._store
            s.commit()
            sent += 1
    return sent


def apply_edits(now: datetime | None = None) -> int:
    """Lee del Worker lo apuntado con el botón, lo pasa a los balances y lo borra del Worker. Devuelve cuántas cambian."""
    edits = worker.bet_edits()
    if not edits:
        return 0
    for e in edits:
        if e.get("discord_id") not in tracking.BETTORS:
            log.info("Mi apuesta de %s (%s) ignorada: no lleva balance", e.get("discord_name"), e.get("discord_id"))
    with SessionLocal() as s:
        changed = tracking.apply_bet_edits(s, edits, now)
    worker.ack_bet_edits(edits)
    return changed

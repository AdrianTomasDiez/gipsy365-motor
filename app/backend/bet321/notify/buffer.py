"""Tuits de @Gipsy365 a sus horas, con Buffer (plan gratis; publicar por la API de X es de pago). Hora de Madrid:

- 10:00 resumen de la noche (el mismo de #historial, gane o pierda);
- 13:30 racha del día: el jugador que juega esta noche y más se sale de su media;
- 14:30 y 20:00 los picks de NBA que sigan en #tweets-nba (los que el dueño marcó con "Ya tuiteado" no están).

Cada uno es un hilo que acaba con el enlace al Telegram o a la web. Nunca sale un pick VIP sin liquidar, uno retirado ni
uno de un partido empezado. Sin BUFFER_API_KEY no hace nada. No responde a otras cuentas: X lo prohíbe y suspende.
"""

import base64
import logging
import os
import time as clock
from datetime import UTC, datetime, time, timedelta

import httpx
from sqlalchemy import select

from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, PickLog
from bet321.notify import alerts, discord, x_replies
from bet321.tracking import _naive

log = logging.getLogger(__name__)

API, UPLOADS = "https://api.buffer.com", "https://uploads.buffer.com/uploads"
ORG, X_CHANNEL = "6b258ac0ab2e8fa577fab6d7", "6b258b54b77058c04015b208"  # no son secretos; cambian si se vuelve a conectar X
LATE = timedelta(hours=2)  # si a su hora aún no hay nada que contar, se espera hasta 2 h
X_IMAGES = 4  # las que deja X por tuit
TELEGRAM = "Los picks gratis, en cuanto salen y con su resultado: https://t.me/Gipsy365\n\n+18 · Juega con responsabilidad"
WEB = "Las rachas y medias de todos los jugadores, gratis: https://gipsy365.pages.dev"
CREATE = "mutation($i: CreatePostInput!) { createPost(input: $i) { ... on PostActionSuccess { post { id } } ... on MutationError { message } } }"
STATUS = "query($i: PostInput!) { post(input: $i) { status error { message } } }"


def _call(url: str, **kwargs) -> dict:
    headers = {"Authorization": f"Bearer {os.environ['BUFFER_API_KEY']}", "User-Agent": "Mozilla/5.0", **kwargs.pop("headers", {})}
    r = httpx.post(url, headers=headers, timeout=60, **kwargs)
    r.raise_for_status()
    return r.json()


def _gql(query: str, **variables) -> dict:
    r = _call(API, json={"query": query, "variables": variables})
    if r.get("errors"):
        raise RuntimeError(r["errors"][0]["message"])
    (data,) = r["data"].values()
    if data.get("message"):
        raise RuntimeError(data["message"])
    return data


def _upload(name: str, png: bytes) -> str:
    meta = ",".join(f"{k} {base64.b64encode(v.encode()).decode()}" for k, v in (("filename", name), ("organizationId", ORG)))
    return _call(UPLOADS, content=png, headers={"Tus-Resumable": "1.0.0", "Content-Type": "application/offset+octet-stream",
                                                "Upload-Length": str(len(png)), "Upload-Metadata": meta})["id"]  # fmt: skip


def create(thread: list[tuple[str, list[tuple[str, bytes]]]], **extra) -> str:
    """Publica un hilo [(texto, imágenes)] ya mismo. Devuelve el id en Buffer. extra: más campos (saveToDraft)."""
    posts = [{"text": t, "assets": [{"image": {"id": _upload(*i)}} for i in imgs[:X_IMAGES]]} for t, imgs in thread]
    return _gql(CREATE, i={"channelId": X_CHANNEL, "schedulingType": "automatic", "mode": "shareNow", **posts[0],
                           "metadata": {"twitter": {"thread": posts}}, **extra})["post"]["id"]  # fmt: skip


def _send(thread: list) -> None:
    """Publica y espera a que X lo acepte; si no, error."""
    post = create(thread)
    for _ in range(4):
        clock.sleep(6)
        p = _gql(STATUS, i={"id": post})
        if p["status"] == "error":
            raise RuntimeError((p.get("error") or {}).get("message") or "X no lo ha aceptado")
        if p["status"] == "sent":
            return


# Cada tuit: (hilo, claves para apuntar, mensajes de #tweets-nba que ya sobran) o None si no hay nada que contar


def summary(s, now: datetime):
    day = now.astimezone(alerts.MADRID).date()
    if not s.scalar(select(AlertSent.id).where(AlertSent.key.like(f"history:{day:%d/%m}:%"))):
        return None  # la jornada no ha acabado o no hubo picks
    if not (done := alerts._period_logs(s, day, day)):
        return None
    _, text, images = alerts.history_tweet(s, done, now)
    return [(text, images), (TELEGRAM, [])], [], []


def streak(s, now: datetime):
    today = now.astimezone(alerts.MADRID).date()
    days = {f"{today - timedelta(days=i)}" for i in range(x_replies.STREAK_REPEAT_DAYS)}
    keys = [k.split(":") for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("buffer:racha:%")))]
    found = x_replies.streaks_today(s, now, {int(pid) for _, _, pid, day in keys if day in days})
    if not found:
        return None
    player, rival, (hot, last, season) = found[0]
    team = s.get(alerts.Team, player.team_id).name.split()[-1]
    text = x_replies.streak_text(player.name, hot, last, season, rival, f"\n\n#NBA #{team}")
    png = x_replies._streak_card(s, player.id, player.name, hot, last, season, rival)
    return [(text, [("racha.png", png)] if png else []), (WEB, [])], [f"buffer:racha:{player.id}:{today}"], []


def picks(s, now: datetime):
    live = set(s.scalars(select(PickLog.id).join(Game, Game.id == PickLog.game_id).where(
        PickLog.sport == "nba", PickLog.vip.is_not(True), PickLog.withdrawn_at.is_(None), PickLog.result.is_(None),
        Game.start_time > _naive(now))))  # fmt: skip
    if not live or not (url := alerts._webhook("TWEETS_NBA")):
        return None
    gone = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like("tweet-deleted:%"))))
    thread, mids = [], []
    for key in s.scalars(select(AlertSent.key).where(AlertSent.key.like("tweet:nba:%")).order_by(AlertSent.id)).all():
        mid, ids = key.split(":", 3)[2:]
        if f"tweet-deleted:{mid}" in gone or not live & {int(i) for i in ids.split(",") if i}:
            continue
        group = [e for e in alerts.read_tweet(s, key, url)[1] if e["id"] in live]
        if group:
            title = alerts.tweet_title("NBA", group)
            thread.append((discord.pick_tweet(title, [e["line"] for e in group]), alerts.tweet_files(s, title, group)))
            mids.append(mid)
    return ([*thread, (TELEGRAM, [])], [], mids) if thread else None


SLOTS = ((time(10), summary), (time(13, 30), streak), (time(14, 30), picks), (time(20), picks))


def publish(now: datetime | None = None) -> int:
    """Lo que toque a esta hora, una vez cada cosa al día. Devuelve cuántos hilos ha publicado."""
    if not os.environ.get("BUFFER_API_KEY"):
        return 0
    now = now or datetime.now(UTC)
    madrid, sent = now.astimezone(alerts.MADRID), 0
    for at, job in SLOTS:
        slot = datetime.combine(madrid.date(), at, alerts.MADRID)
        mark = f"buffer:{at:%H%M}:{madrid.date()}"
        if not slot <= madrid < slot + LATE:
            continue
        with SessionLocal() as s:
            if s.scalar(select(AlertSent.id).where(AlertSent.key == mark)) or not (made := job(s, now)):
                continue
            thread, keys, mids = made
            alerts._store(s, "BUFFER", [mark, *keys])  # antes de publicar: mejor perder un tuit que repetirlo
            url = os.environ.get("DISCORD_WEBHOOK_TWEETS_NBA")
            try:
                _send(thread)
            except Exception as e:
                log.exception("Buffer post failed")
                if url:
                    discord.send_one(url, {"content": f"⚠️ El tuit de las {at:%H:%M} no ha salido ({str(e)[:200]}). Hay que ponerlo a mano."})
                continue
            sent += 1
            for mid in mids:  # como pulsar "Ya tuiteado"
                if discord.delete_tweet(url, mid):
                    alerts._store(s, "TWEETS_NBA", [f"tweet-deleted:{mid}"])
    return sent

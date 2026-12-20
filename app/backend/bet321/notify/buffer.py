"""Tuits de @Gipsy365 con Buffer (plan gratis; publicar por la API de X es de pago). Hora de Madrid:

- 10:00 resumen de la noche (el mismo de #historial, gane o pierda) y cuántos picks gratis había solo en la web y en Telegram;
- 13:30, 19:00 y 22:00, un pick gratis cada vez: el que más viene cumpliendo, con su dato, su cuota y su casa.

Los demás picks no se tuitean: están en la web y en el Telegram, y los enlaces van en una respuesta. Nunca sale un pick VIP
sin liquidar, uno retirado ni uno de un partido empezado. Sin BUFFER_API_KEY no hace nada. No responde a otras cuentas: X
lo prohíbe y suspende.
"""

import base64
import logging
import os
import time as clock
from datetime import UTC, datetime, time, timedelta

import httpx
from sqlalchemy import select

from bet321.db import SessionLocal
from bet321.models import AlertSent, Player
from bet321.notify import alerts, card, discord, telegram, x_replies

log = logging.getLogger(__name__)

API, UPLOADS = "https://api.buffer.com", "https://uploads.buffer.com/uploads"
ORG, X_CHANNEL = "6b258ac0ab2e8fa577fab6d7", "6b258b54b77058c04015b208"  # no son secretos; cambian si se vuelve a conectar X
LATE = timedelta(hours=2)  # si a su hora aún no hay nada que contar, se espera hasta 2 h
X_IMAGES = 4  # las que deja X por tuit
# lo de antes lleva el día o el jugador: X rechaza dos tuits con el mismo texto
LINKS = f":\n🌐 {telegram.WEB_URL}\n📲 https://t.me/Gipsy365\n\n+18 · Juega con responsabilidad"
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
    for _ in range(2):  # el plan gratis tiene un tope de peticiones al mes
        clock.sleep(15)
        p = _gql(STATUS, i={"id": post})
        if p["status"] == "error":
            raise RuntimeError((p.get("error") or {}).get("message") or "X no lo ha aceptado")
        if p["status"] == "sent":
            return


# Cada uno devuelve (hilo, claves para apuntar), o None si todavía no hay nada que contar


def summary(s, now: datetime):
    day = now.astimezone(alerts.MADRID).date()
    if not s.scalar(select(AlertSent.id).where(AlertSent.key.like(f"history:{day:%d/%m}:%"))):
        return None  # la jornada no ha acabado o no hubo picks
    if not (done := alerts._period_logs(s, day, day)):
        return None
    _, text, images = alerts.history_tweet(s, done, now)
    here = {int(k.rsplit(":", 1)[1]) for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("buffer:racha:%:%:%")))}
    free = [lg for lg in done if not lg.vip]
    seen = sum(lg.id in here for lg in free)
    if seen and len(free) > seen:
        head, tags, rest = text.partition("\n\n#")
        more = f"{head}\n\n👀 Aquí viste {seen}. Había {len(free) - seen} gratis más en la web y en Telegram 👇{tags}{rest}"
        text = more if discord.tweet_len(more) <= discord.TWEET_MAX else text
    return [(text, images), (f"Los picks de esta noche ({day:%d/%m}), gratis y en cuanto salen{LINKS}", [])], []


def streak(s, now: datetime):
    today = now.astimezone(alerts.MADRID).date()
    days = {f"{today - timedelta(days=i)}" for i in range(x_replies.STREAK_REPEAT_DAYS)}
    keys = [k.split(":") for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("buffer:racha:%")))]
    if not (found := x_replies.pick_streak(s, now, {int(pid) for _, _, pid, day, *_ in keys if day in days})):
        return None
    lg, game, games, hits = found
    player = s.get(Player, lg.player_id)
    rival = s.get(alerts.Team, game.away_team_id if game.home_team_id == player.team_id else game.home_team_id).name
    team = s.get(alerts.Team, player.team_id).name.split()[-1]
    bet, price = (player.name, lg.stat, lg.side, lg.line), x_replies.price_words(s, lg, now)
    text = x_replies.streak_text(*bet, hits, rival, x_replies.when_of(game), price) + f"\n\n#NBA #{team}"
    png = x_replies._pick_card(s, lg, game, games, price=price)
    vals = [(g["opponent"]["id"], card.stat_value(g["stats"], lg.stat)) for g in games]
    why = x_replies.streak_detail(*bet, [v for _, v in vals], [v for t, v in vals if t in (game.home_team_id, game.away_team_id)], rival)
    others = len(x_replies.live_picks(s, now)) - 1
    more = f"{others} picks gratis más" if others > 1 else "otro pick gratis" if others else "más picks gratis en cuanto salgan"
    link = f"Aparte de {x_replies.plain_name(player.name).split()[-1]}, hoy hay {more} ({today:%d/%m}){LINKS}"
    if why and discord.tweet_len(f"{why}\n\n{link}") <= discord.TWEET_MAX:
        link = f"{why}\n\n{link}"
    return [(text, [("racha.png", png)] if png else []), (link, [])], [f"buffer:racha:{player.id}:{today}:{lg.id}"]


SLOTS = ((time(10), summary), (time(13, 30), streak), (time(19), streak), (time(22), streak))


def _seen(s, key: str) -> bool:
    return s.scalar(select(AlertSent.id).where(AlertSent.key == key)) is not None


def publish(now: datetime | None = None) -> int:
    """Lo que toque ahora, una sola vez cada cosa. Devuelve cuántos tuits ha publicado."""
    if not os.environ.get("BUFFER_API_KEY"):
        return 0
    now = now or datetime.now(UTC)
    madrid, sent = now.astimezone(alerts.MADRID), 0
    url = os.environ.get("DISCORD_WEBHOOK_TWEETS_NBA")
    with SessionLocal() as s:
        todo = []
        for at, job in SLOTS:
            slot = datetime.combine(madrid.date(), at, alerts.MADRID)
            mark = f"buffer:{at:%H%M}:{madrid.date()}"
            if slot <= madrid < slot + LATE and not _seen(s, mark) and (made := job(s, now)):
                todo.append((made[0], [mark, *made[1]]))
        for thread, marks in todo:
            alerts._store(s, "BUFFER", marks)  # antes de publicar: mejor perder un tuit que repetirlo
            try:
                _send(thread)
            except Exception as e:
                log.exception("Buffer post failed")
                if url:
                    discord.send_one(url, {"content": f"⚠️ Este tuit no ha salido ({str(e)[:200]}). Hay que ponerlo a mano:\n```\n{thread[0][0]}\n```"})
                continue
            sent += 1
    return sent

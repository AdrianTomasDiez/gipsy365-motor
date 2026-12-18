"""Tuits de @Gipsy365 con Buffer (plan gratis; publicar por la API de X es de pago). Hora de Madrid:

- los picks de NBA, que se van juntando en #tweets-nba, cuando el mensaje se llena; si no se llena, 3 h antes del primer
  partido (los que el dueño marcó con "Ya tuiteado" no están);
- 10:00 resumen de la noche (el mismo de #historial, gane o pierda);
- desde las 13:30, racha del día: el pick gratis que más viene cumpliendo (hasta las 22:30: algún día los picks salen tarde).

El enlace al Telegram o a la web va en una respuesta (en los picks, solo en el primero de cada día). Nunca sale un pick
VIP sin liquidar, uno retirado ni uno de un partido empezado. Sin BUFFER_API_KEY no hace nada. No responde a otras cuentas: X lo prohíbe y suspende.
"""

import base64
import logging
import os
import time as clock
from datetime import UTC, datetime, time, timedelta

import httpx
from sqlalchemy import select

from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, PickLog, Player
from bet321.notify import alerts, card, discord, x_replies
from bet321.tracking import _naive

log = logging.getLogger(__name__)

API, UPLOADS = "https://api.buffer.com", "https://uploads.buffer.com/uploads"
ORG, X_CHANNEL = "6b258ac0ab2e8fa577fab6d7", "6b258b54b77058c04015b208"  # no son secretos; cambian si se vuelve a conectar X
LATE = timedelta(hours=2)  # si a su hora aún no hay nada que contar, se espera hasta 2 h
LAST_CALL = timedelta(hours=3)  # antes del primer partido, sale aunque no esté lleno
PICK_LINE = 35  # lo que ocupa la línea de pick más corta, con su salto (33 en los de diciembre)
X_IMAGES = 4  # las que deja X por tuit
# con el día o el jugador: X rechaza dos tuits con el mismo texto
TELEGRAM = "{what}, gratis y en cuanto salen: https://t.me/Gipsy365\n\n+18 · Juega con responsabilidad"
WEB = "{why}{more}, con su cuota y su casa: https://gipsy365.pages.dev\n\n+18 · Juega con responsabilidad"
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


# Los de hora fija devuelven (hilo, claves para apuntar), o None si todavía no hay nada que contar


def summary(s, now: datetime):
    day = now.astimezone(alerts.MADRID).date()
    if not s.scalar(select(AlertSent.id).where(AlertSent.key.like(f"history:{day:%d/%m}:%"))):
        return None  # la jornada no ha acabado o no hubo picks
    if not (done := alerts._period_logs(s, day, day)):
        return None
    _, text, images = alerts.history_tweet(s, done, now)
    return [(text, images), (TELEGRAM.format(what=f"Los picks de esta noche ({day:%d/%m})"), [])], []


def streak(s, now: datetime):
    today = now.astimezone(alerts.MADRID).date()
    days = {f"{today - timedelta(days=i)}" for i in range(x_replies.STREAK_REPEAT_DAYS)}
    keys = [k.split(":") for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("buffer:racha:%")))]
    if not (found := x_replies.pick_streak(s, now, {int(pid) for _, _, pid, day in keys if day in days})):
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
    more = f"Los otros {others} picks gratis de hoy" if others > 1 else "Todos los picks gratis"
    link = WEB.format(why=f"{why}\n\n" if why else "", more=more)
    return [(text, [("racha.png", png)] if png else []), (link, [])], [f"buffer:racha:{player.id}:{today}"]


def picks(s, now: datetime) -> list[tuple]:
    """Los mensajes de #tweets-nba que ya tocan: los llenos (no cabe otro pick con su título y sus hashtags) y, si no se
    llenan, 3 h antes del primer partido. [(hilo, claves, mensaje)]"""
    live = dict(s.execute(select(PickLog.id, Game.start_time).join(Game, Game.id == PickLog.game_id).where(
        PickLog.sport == "nba", PickLog.vip.is_not(True), PickLog.withdrawn_at.is_(None), PickLog.result.is_(None),
        Game.start_time > _naive(now))).all())  # fmt: skip
    if not live or not (url := alerts._webhook("TWEETS_NBA")):
        return []
    gone = {k.split(":")[-1] for k in s.scalars(select(AlertSent.key).where(
        AlertSent.key.like("tweet-deleted:%") | AlertSent.key.like("buffer:tweet:%")))}  # fmt: skip
    keys = s.scalars(select(AlertSent.key).where(AlertSent.key.like("tweet:nba:%")).order_by(AlertSent.id)).all()
    out = []
    for key in keys:
        mid, ids = key.split(":", 3)[2:]
        starts = [live[int(i)] for i in ids.split(",") if i and int(i) in live]
        if mid in gone or not starts or not (msg := discord.get_tweet(url, mid)):  # None: "Ya tuiteado"
            continue
        # a un mensaje que no es el último ya no se le juntan más picks (alerts._open_tweet)
        full = key != keys[-1] or discord.tweet_len(msg["content"].strip("`\n")) + PICK_LINE > discord.TWEET_MAX
        if not full and min(starts) - LAST_CALL > _naive(now):
            continue
        if not (group := [e for e in alerts.read_tweet(s, key, url)[1] if e["id"] in live]):
            continue
        title = alerts.tweet_title("NBA", group)
        thread = [(discord.pick_tweet(title, [e["line"] for e in group]), alerts.tweet_files(s, title, group))]
        day = min(e["day"] for e in group)
        marks = [f"buffer:tweet:{mid}"]
        if not _seen(s, link := f"buffer:enlace:{day}") and link not in {m for _, ms, _ in out for m in ms}:
            thread.append((TELEGRAM.format(what=f"Los picks del {day:%d/%m}"), []))
            marks.append(link)
        out.append((thread, marks, mid))
    return out


SLOTS = ((time(10), summary, LATE), (time(13, 30), streak, timedelta(hours=9)))  # hora, qué y hasta cuánto después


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
        for at, job, late in SLOTS:
            slot = datetime.combine(madrid.date(), at, alerts.MADRID)
            mark = f"buffer:{at:%H%M}:{madrid.date()}"
            if slot <= madrid < slot + late and not _seen(s, mark) and (made := job(s, now)):
                todo.append((made[0], [mark, *made[1]], None))
        for thread, marks, mid in todo + picks(s, now):
            alerts._store(s, "BUFFER", marks)  # antes de publicar: mejor perder un tuit que repetirlo
            try:
                _send(thread)
            except Exception as e:
                log.exception("Buffer post failed")
                if url:
                    discord.send_one(url, {"content": f"⚠️ Este tuit no ha salido ({str(e)[:200]}). Hay que ponerlo a mano:\n```\n{thread[0][0]}\n```"})
                continue
            sent += 1
            if mid:  # como pulsar "Ya tuiteado"; se apunta aunque Discord falle, para que no se le junten más picks
                discord.delete_tweet(url, mid)
                alerts._store(s, "TWEETS_NBA", [f"tweet-deleted:{mid}"])
    return sent

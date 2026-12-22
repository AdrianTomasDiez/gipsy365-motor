"""Tuits de @Gipsy365 con Buffer (plan gratis; publicar por la API de X es de pago). Hora de Madrid:

- 10:00 resumen de la noche (el mismo de #historial, gane o pierda) y cuántos picks gratis había solo en la web y en Telegram;
- 13:30, 19:00 y 22:00, un pick gratis cada vez: el que más viene cumpliendo, con su cuota y su casa. La frase con la que abre la
  escribe una IA con los datos de ese jugador (writer.py); si no puede, sale la de siempre (x_replies.streak_text).

Los demás picks no se tuitean: están en la web y en el Telegram. Los enlaces van en una respuesta, solo en el resumen y en el pick
de las 19:00: X no deja publicar tuits automáticos casi iguales, y con cuatro al día lo eran. Nunca sale un pick VIP
sin liquidar, uno retirado ni uno de un partido empezado. Sin BUFFER_API_KEY no hace nada. No responde a otras cuentas: X
lo prohíbe y suspende.

Si un jugador ya tuiteado es baja, void cita nuestro tuit para decirlo (22/12): Buffer no deja responder a un tuit propio.
"""

import base64
import logging
import os
import time as clock
from datetime import UTC, datetime, time, timedelta

import httpx
from sqlalchemy import select

from bet321.db import SessionLocal
from bet321.models import AlertSent, Player, Team
from bet321.notify import alerts, card, discord, telegram, writer, x_replies

log = logging.getLogger(__name__)

API, UPLOADS = "https://api.buffer.com", "https://uploads.buffer.com/uploads"
ORG, X_CHANNEL = "6b258ac0ab2e8fa577fab6d7", "6b258b54b77058c04015b208"  # no son secretos; cambian si se vuelve a conectar X
LATE = timedelta(hours=2)  # si a su hora aún no hay nada que contar, se espera hasta 2 h
OEMBED = "https://publish.x.com/oembed"
X_IMAGES = 4  # las que deja X por tuit
# lo de antes lleva el día o el jugador: X rechaza dos tuits con el mismo texto
LINKS = f":\n🌐 {telegram.WEB_URL}\n📲 https://t.me/Gipsy365\n\n+18 · Juega con responsabilidad"
CREATE = "mutation($i: CreatePostInput!) { createPost(input: $i) { ... on PostActionSuccess { post { id } } ... on MutationError { message } } }"
LAST = "query($i: PostsInput!) { posts(first: 8, input: $i) { edges { node { text externalLink } } } }"
LINK_AT = 19  # la hora del pick que lleva los enlaces debajo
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


def _last() -> list[dict]:
    """Nuestros últimos tuits, del más nuevo al más viejo: text y externalLink."""
    return [e["node"] for e in _gql(LAST, i={"organizationId": ORG, "filter": {"status": ["sent"], "channelIds": [X_CHANNEL]}})["edges"]]


def _send(thread: list, **extra) -> None:
    """Publica y espera a que X lo acepte; si no, error."""
    post = create(thread, **extra)
    for _ in range(2):  # el plan gratis tiene un tope de peticiones al mes
        clock.sleep(15)
        p = _gql(STATUS, i={"id": post})
        if p["status"] == "error":
            raise RuntimeError((p.get("error") or {}).get("message") or "X no lo ha aceptado")
        if p["status"] == "sent":
            return


def void(name: str, text: str) -> bool:
    """Dice en X que un jugador que ya tuiteamos no juega, citando su tuit. Si ese tuit ya está borrado no dice nada (True): suelto no
    se entendería. False: no ha salido."""
    if not os.environ.get("BUFFER_API_KEY"):
        return False
    try:
        full, plain = x_replies.plain_name(name), lambda t: x_replies.plain_name(t["text"])
        tweets = sorted(_last(), key=lambda t: full not in plain(t))  # delante, los que llevan el nombre entero: hay apellidos repetidos
        link = next(t["externalLink"] for t in tweets if full.split()[-1] in plain(t) and not t["text"].startswith("📊"))  # 📊: el resumen
        tweet = link.rsplit("/", 1)[1]
        # Buffer sigue listando los borrados; esto es de X, gratis y sin clave
        if httpx.get(OEMBED, params={"url": f"https://x.com/Gipsy365/status/{tweet}"}, follow_redirects=True, timeout=30).status_code != 404:
            _send([(text, [])], metadata={"twitter": {"retweet": {"id": tweet, "comment": text}}})
        return True
    except Exception:
        log.exception("Void tweet failed")
        return False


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


def pick_facts(s, found: tuple, player: Player, now: datetime) -> list[str]:
    """Lo que puede contar la IA del jugador y de su partido, sacado de nuestra base."""
    lg, game, games, hits = found
    teams = {t.id: t.name for t in s.scalars(select(Team).where(Team.sport == "nba"))}
    home = game.home_team_id == player.team_id
    rival, name = game.away_team_id if home else game.home_team_id, x_replies.plain_name(player.name)
    parts = [k for c, k in (("p", "pts"), ("r", "reb"), ("a", "ast")) if c in lg.stat] if lg.stat in x_replies.SUMS else []
    say = lambda g, stat: f"{card.stat_value(g['stats'], stat):g} {x_replies._word(stat, card.stat_value(g['stats'], stat))}"
    amount = lambda g: say(g, lg.stat) + (f" ({', '.join(say(g, k) for k in parts)})" if parts else "")
    mean = lambda gs: x_replies._n(sum(card.stat_value(g["stats"], lg.stat) for g in gs) / len(gs))
    unit, where = x_replies._word(lg.stat, 2), lambda at_home: "en casa" if at_home else "fuera"

    def line(g: dict) -> str:
        ago = (now.astimezone(alerts.MADRID).date() - (datetime.fromisoformat(g["date"]) - timedelta(hours=10)).date()).days
        won = "ganó" if g["team_score"] > g["opponent_score"] else "perdió"
        return (f"{'anoche' if ago == 1 else f'hace {ago} días'}, {where(g['home'])}, contra {teams[g['opponent']['id']]}: {amount(g)} en {g['minutes']:.0f} minutos; "
                f"su equipo {won} {max(g['team_score'], g['opponent_score'])}-{min(g['team_score'], g['opponent_score'])}")  # fmt: skip

    out = [f"{name}, de {teams[player.team_id]}. {x_replies.when_of(game).capitalize()} juega {where(home)} contra {teams[rival]}.",
           f"Nuestro pronóstico: {x_replies.pick_words(lg.stat, lg.side, lg.line)}. Lo cumple en {hits} de sus últimos {x_replies.STREAK_OF} partidos.",
           f"Esta temporada: {mean(games)} {unit} de media en {len(games)} partidos, y {sum(g['minutes'] for g in games) / len(games):.0f} minutos por partido.",
           *(f"Partido de {line(g)}." for g in games[:8])]  # fmt: skip
    for at_home in (True, False):
        if len(some := [g for g in games if g["home"] == at_home]) >= 4:
            out.append(f"Jugando {where(at_home)}: {mean(some)} {unit} de media.")
    if versus := [g for g in games if g["opponent"]["id"] == rival]:
        out.append(f"La última vez contra {teams[rival]}, {line(versus[0])}.")
    return out


def _pick_text(s, found: tuple, player: Player, rival: str, price: str, now: datetime) -> str:
    lg, game, _, hits = found
    when = x_replies.when_of(game)
    usual = x_replies.streak_text(player.name, lg.stat, lg.side, lg.line, hits, rival, when, price)
    try:
        last = [t["text"].split("\n")[0] for t in _last()]
        first = writer.opening(pick_facts(s, found, player, now), last, lg.stat in x_replies.SUMS)
    except Exception:  # sin la frase de la IA el tuit sale igual
        log.exception("Tweet opening failed")
        first = ""
    if not first:
        return usual
    words = x_replies.pick_words(lg.stat, lg.side, lg.line)
    text = f"{first}\n\n🎯 {x_replies.plain_name(player.name)}, {words}\n💰 Cuota {price}\n\n{when.capitalize()}, contra {rival} · +18"
    return text if discord.tweet_len(text) <= discord.TWEET_MAX - 25 else usual  # 25: los hashtags


def streak(s, now: datetime):
    today = now.astimezone(alerts.MADRID).date()
    days = {f"{today - timedelta(days=i)}" for i in range(x_replies.STREAK_REPEAT_DAYS)}
    keys = [k.split(":") for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("buffer:racha:%")))]
    if not (found := x_replies.pick_streak(s, now, {int(pid) for _, _, pid, day, *_ in keys if day in days})):
        return None
    lg, game, games, hits = found
    player = s.get(Player, lg.player_id)
    rival = s.get(Team, game.away_team_id if game.home_team_id == player.team_id else game.home_team_id).name
    team = s.get(Team, player.team_id).name.split()[-1]
    bet, price = (player.name, lg.stat, lg.side, lg.line), x_replies.price_words(s, lg, now)
    text = _pick_text(s, found, player, rival, price, now) + f"\n\n#NBA #{team}"
    png, mark = x_replies._pick_card(s, lg, game, games, price=price), [f"buffer:racha:{player.id}:{today}:{lg.id}"]
    tweet = (text, [("racha.png", png)] if png else [])
    if now.astimezone(alerts.MADRID).hour not in range(LINK_AT, LINK_AT + 2):
        return [tweet], mark
    vals = [(g["opponent"]["id"], card.stat_value(g["stats"], lg.stat)) for g in games]
    why = x_replies.streak_detail(*bet, [v for _, v in vals], [v for t, v in vals if t in (game.home_team_id, game.away_team_id)], rival)
    others = len(x_replies.live_picks(s, now)) - 1
    more = f"{others} picks gratis más" if others > 1 else "otro pick gratis" if others else "más picks gratis en cuanto salgan"
    link = f"Aparte de {x_replies.plain_name(player.name).split()[-1]}, hoy hay {more} ({today:%d/%m}){LINKS}"
    if why and discord.tweet_len(f"{why}\n\n{link}") <= discord.TWEET_MAX:
        link = f"{why}\n\n{link}"
    return [tweet, (link, [])], mark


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

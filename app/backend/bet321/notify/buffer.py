"""Tuits de @Gipsy365 con Buffer (plan gratis; publicar por la API de X es de pago). Hora de Madrid:

- 10:00 resumen de la noche (el mismo de #historial, gane o pierda) y cuántos picks gratis había solo en la web y en Telegram;
- 13:30, 19:00 y 22:00, un pick gratis cada vez: el que más viene cumpliendo, con su cuota y su casa.

Los dos empiezan contando algo que pasó, escrito por una IA con los datos (writer.py). Si no le sale nada bueno, el pick no se
tuitea: el 22/12 el usuario borró de X los de plantilla y las respuestas con los enlaces, porque eran todos iguales. Los enlaces
están en la biografía y en el tuit fijado. Los demás picks están en la web y en el Telegram. Nunca sale un pick VIP
sin liquidar, uno retirado ni uno de un partido empezado. Sin BUFFER_API_KEY no hace nada. No responde a otras cuentas: X
lo prohíbe y suspende.

Si un jugador ya tuiteado es baja, void cita nuestro tuit para decirlo (22/12): Buffer no deja responder a un tuit propio.
"""

import base64
import logging
import math
import os
import time as clock
from datetime import UTC, datetime, time, timedelta

import httpx
from sqlalchemy import select

from bet321.db import SessionLocal
from bet321.models import AlertSent, Player, Team
from bet321.notify import alerts, card, clips, discord, dossier, writer, x_replies

log = logging.getLogger(__name__)

API, UPLOADS = "https://api.buffer.com", "https://uploads.buffer.com/uploads"
ORG, X_CHANNEL = "6b258ac0ab2e8fa577fab6d7", "6b258b54b77058c04015b208"  # no son secretos; cambian si se vuelve a conectar X
LATE = timedelta(hours=2)  # si a su hora aún no hay nada que contar, se espera hasta 2 h
OEMBED = "https://publish.x.com/oembed"
X_IMAGES = 4  # las que deja X por tuit
CREATE = "mutation($i: CreatePostInput!) { createPost(input: $i) { ... on PostActionSuccess { post { id } } ... on MutationError { message } } }"
LAST = "query($i: PostsInput!) { posts(first: 8, input: $i) { edges { node { text externalLink } } } }"
TRY = 4  # solo se le pide a la IA en los primeros minutos de cada media hora: su cupo gratis es de 20 al día y lo usan los vídeos
STORY = 190  # letras del principio, como mucho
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
        link = next(t["externalLink"] for t in tweets if full.split()[-1] in plain(t) and "✅" not in t["text"])  # ✅: el resumen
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
    text = text.partition("\n\n#")[0]
    if seen and len(free) > seen:
        text += f"\n\n👀 Aquí viste {seen}. Había {len(free) - seen} gratis más en la web y en Telegram"
    title, _, numbers = text.partition("\n\n")
    first = _opening(lambda: night_facts(s, done), discord.TWEET_MAX - discord.tweet_len(numbers) - 2, task=writer.NIGHT)
    return [(f"{first or title}\n\n{numbers}", images)], []


def night_facts(s, done: list) -> list[str]:
    """Cómo acabó cada pick de jugador de la noche, para que la IA cuente uno."""
    out = []
    for lg in done:
        if lg.sport != "nba" or not lg.player_id or lg.value is None or lg.result not in ("win", "loss"):
            continue
        short = lg.value - math.floor(lg.line) if lg.side == "under" else math.ceil(lg.line) - lg.value
        out.append(f"{x_replies.plain_name(s.get(Player, lg.player_id).name)}: dijimos {x_replies.pick_words(lg.stat, lg.side, lg.line)} e hizo {lg.value:g}. "
                   + ("Acertado." if lg.result == "win" else f"Fallado por {short:g}."))  # fmt: skip
    return out


def _opening(gather, room: int, total: bool = False, task: str = writer.PICK) -> str:
    """El principio del tuit con los datos que da `gather()`, o "" si algo falla: sin él, el resto sigue."""
    try:
        last = [t["text"].split("\n")[0] for t in _last()]
        return writer.opening(facts, last, total, min(room, STORY), task) if (facts := gather()) else ""
    except Exception:
        log.exception("Tweet opening failed")
        return ""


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


def story_facts(s, found: tuple, player: Player, now: datetime) -> list[str]:
    """pick_facts y lo que pasó en sus partidos, jugada a jugada: de ahí salen las historias."""
    n = clips.Night(s, now)
    r = n.logs[player.id][0]
    plays = [f"{n.name(player.id)}, {dossier._when(n, r['night'])}: {p}" for p in dossier._plays(n, r)[:45]]
    return pick_facts(s, found, player, now) + dossier.build(n, {"players": [player.id], "start": True})["facts"] + plays + dossier._game(n, r["game"])


def streak(s, now: datetime):
    if now.minute % 30 >= TRY:
        return None
    today = now.astimezone(alerts.MADRID).date()
    days = {f"{today - timedelta(days=i)}" for i in range(x_replies.STREAK_REPEAT_DAYS)}
    keys = [k.split(":") for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("buffer:racha:%")))]
    if not (found := x_replies.pick_streak(s, now, {int(pid) for _, _, pid, day, *_ in keys if day in days})):
        return None
    lg, game, games, hits = found
    player = s.get(Player, lg.player_id)
    rival = s.get(Team, game.away_team_id if game.home_team_id == player.team_id else game.home_team_id).name
    price = x_replies.price_words(s, lg, now)
    pick = f"🎯 {x_replies.plain_name(player.name)}, {x_replies.pick_words(lg.stat, lg.side, lg.line)}\n💰 {price}\n\n{x_replies.when_of(game).capitalize()}, contra {rival} · +18"
    if not (first := _opening(lambda: story_facts(s, found, player, now), discord.TWEET_MAX - discord.tweet_len(pick) - 2, lg.stat in x_replies.SUMS)):
        return None
    png = x_replies._pick_card(s, lg, game, games, price=price)
    return [(f"{first}\n\n{pick}", [("racha.png", png)] if png else [])], [f"buffer:racha:{player.id}:{today}:{lg.id}"]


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

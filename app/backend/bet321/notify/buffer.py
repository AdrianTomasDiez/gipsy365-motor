"""Tuits de @Gipsy365 con Buffer (plan gratis; publicar por la API de X es de pago). Hora de Madrid:

- 10:00 resumen de la noche (el mismo de #historial, gane o pierda), solo con su imagen, y cuántos picks gratis había solo en la web y en Telegram;
- 12:00 del día siguiente a cerrar una semana o un mes, su balance con el calendario (recap);
- 19:00 y 22:00, un pick gratis cada vez: el que más viene cumpliendo, con su cuota y su casa. Los días que se juega por la
  tarde (Navidad, algunos fines de semana), 90 min antes de cada partido, con un pick suyo si lo hay (slots);
- 20:30, los picks del día en una lista (day_picks);
- cuando acaba un partido de la tarde, cómo quedó lo que tuiteamos, acierto o fallo, citando ese tuit (results).

Desde el 27/12 son largos (lo pidió el usuario: que haya que abrirlos para verlos enteros): X corta a las 280 letras, y el pick, la lista y el
balance quedan detrás. Con frases de verdad y no con líneas vacías: a lo que su sistema ve hecho para forzar clics no le cuenta ni el clic ni
el rato de lectura (PROMOTES_CLICKS, en xai-org/x-algorithm). Si Buffer no sabe que la cuenta es Premium, salen los cortos (_premium).

El resumen y los picks empiezan contando algo que pasó, escrito por una IA con los datos (writer.py). Si no le sale nada bueno, el pick no se
tuitea: el 22/12 el usuario borró de X los de plantilla y las respuestas con los enlaces, porque eran todos iguales. Esa misma tarde
echó en falta los enlaces: cada pick lleva debajo una respuesta con ellos que nombra a otros jugadores con pick (_more). Nunca sale un pick VIP
sin liquidar, uno retirado ni uno de un partido empezado. Sin BUFFER_API_KEY no hace nada. No responde a otras cuentas: X
lo prohíbe y suspende.

Si un jugador ya tuiteado es baja, x_replies.send_out cita nuestro tuit para decirlo (22/12): Buffer no deja responder a uno propio.
"""

import base64
import logging
import math
import os
import time as clock
from collections.abc import Callable
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace

import httpx
from sqlalchemy import or_, select

from bet321 import picks, tracking
from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, PickLog, Player, Team
from bet321.notify import alerts, card, clips, discord, dossier, writer, x_replies

log = logging.getLogger(__name__)

API, UPLOADS = "https://api.buffer.com", "https://uploads.buffer.com/uploads"
ORG, X_CHANNEL = "6b258ac0ab2e8fa577fab6d7", "6b258b54b77058c04015b208"  # no son secretos; cambian si se vuelve a conectar X
LATE = timedelta(hours=2)  # si a su hora aún no hay nada que contar, se espera hasta 2 h
OEMBED = "https://publish.x.com/oembed"
X_IMAGES = 4  # las que deja X por tuit
CREATE = "mutation($i: CreatePostInput!) { createPost(input: $i) { ... on PostActionSuccess { post { id } } ... on MutationError { message } } }"
LAST = "query($i: PostsInput!) { posts(first: 8, input: $i) { edges { node { text externalLink } } } }"
STORY = 190  # letras del principio, como mucho
LEAD = timedelta(minutes=90)  # lo que sale un pick antes de un partido de la tarde
HOUR = timedelta(hours=1)  # los partidos (o los tuits) con menos de esto entre ellos van juntos
VIEWS = "query($i: PostsInput!) { posts(first: 100, input: $i) { edges { node { sentAt text metrics { type value } } } } }"  # shortcut: 100 son dos semanas largas
WEEK_AT = 18  # los lunes: Buffer mira las visitas en X una vez al día, sobre las 16:30
PLAN = "query($i: ChannelInput!) { channel(input: $i) { metadata { ... on TwitterMetadata { subscriptionType } } } }"
LISTED, LIST_MIN = 5, 3  # picks en la lista del día: los demás, en la web; con menos de 3 no hay lista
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


def _premium() -> bool:
    """Si Buffer deja pasar de 280 letras. Lo mira al conectar X: tras pagar Premium hay que volver a conectarla (27/12)."""
    try:
        return (_gql(PLAN, i={"id": X_CHANNEL}).get("metadata") or {}).get("subscriptionType") not in (None, "None")
    except Exception:
        log.exception("Buffer plan check failed")
        return False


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


def quote(name: str, text: str) -> bool:
    """Dice algo en X de un jugador que ya tuiteamos (que no juega, cómo acabó) citando su tuit. Si ese tuit ya está borrado no dice nada
    (True): suelto no se entendería. False: no ha salido."""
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
        log.exception("Quote tweet failed")
        return False


# Cada uno devuelve (hilo, claves para apuntar), o None si todavía no hay nada que contar


def summary(s, now: datetime):
    day = now.astimezone(alerts.MADRID).date()
    if not s.scalar(select(AlertSent.id).where(AlertSent.key.like(f"history:{day:%d/%m}:%"))):
        return None  # la jornada no ha acabado o no hubo picks
    if not (done := alerts._period_logs(s, day, day)):
        return None
    _, text, images = alerts.history_tweet(s, done, now)
    here = {int(k.rsplit(":", 1)[1]) for k in s.scalars(select(AlertSent.key).where(or_(AlertSent.key.like("buffer:racha:%:%:%"), AlertSent.key.like("buffer:lista:%"))))}
    free = [lg for lg in done if not lg.vip]
    seen = sum(lg.id in here for lg in free)
    text, _, tags = text.partition("\n\n#")
    if seen and len(free) > seen:
        text += f"\n\n👀 Aquí viste {seen}. Había {len(free) - seen} gratis más en gipsy365.com y en Telegram"  # enlace: desde el 22/12 la cuenta es Premium y X no lo hunde
    title, _, numbers = (f"{text}\n\n#{tags}" if tags else text).partition("\n\n")
    long = _premium()
    first = _opening(lambda: night_facts(s, done), STORY if long else discord.TWEET_MAX - discord.tweet_len(numbers) - 13, task=writer.NIGHT)  # 2 del salto y 11 del enlace: X lo cuenta como 23 letras
    if long:
        numbers = "\n\n".join([*(_ended(s, lg) for lg in done if lg.result in ("win", "loss")), numbers])
    return [(f"{first or title}\n\n{numbers}", images[:1])], []  # la segunda es el calendario: va aparte, en recap


def _ended(s, lg: PickLog) -> str:
    """Un pick ya resuelto, en una línea: «❌ Goga Bitadze, menos de 10,5 puntos. Hizo 11»."""
    mark = "✅" if lg.result == "win" else "❌"
    if not lg.player_id or lg.value is None or lg.stat not in (*x_replies.WORDS, *x_replies.SUMS):
        return f"{mark} {lg.bet or lg.title}"
    return f"{mark} {x_replies.plain_name(s.get(Player, lg.player_id).name)}, {x_replies.pick_words(lg.stat, lg.side, lg.line)}. Hizo {lg.value:g}"


def recap(s, now: datetime):
    """El balance de la semana o del mes que acabó ayer, con su calendario. Los tramos son los de #historial (alerts.close_history)."""
    if not (closed := alerts.just_closed(now.astimezone(alerts.MADRID).date())) or not (logs := alerts._period_logs(s, *closed[:2])):
        return None
    start, _, title = closed
    won, lost = (sum(lg.result == r for lg in logs) for r in ("win", "loss"))
    text = f"📊 {title}\n\n{discord.score(won, lost)}\n💰 {discord._ue(sum(map(tracking.units_profit, logs)))}\n\n#NBA #apuestas"
    first = _opening(lambda: night_facts(s, logs), discord.TWEET_MAX - discord.tweet_len(text) - 2, task=writer.WEEK if title.startswith("Semana") else writer.MONTH)
    return [(f"{first}\n\n{text}".strip(), alerts.period_calendar(s, logs, start, title))], []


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


RESULT = writer.VOICE + """
Escribe CUATRO principios de tuit distintos sobre cómo ha acabado hoy el pronóstico de DATOS, que publicamos hace unas horas. El partido acaba de terminar: di «hoy», nunca «anoche».
Debajo irá ya puesto si acertamos o fallamos: lo tuyo es contar el momento en que se decidió. Si salió mal, se dice sin excusas y con gracia; si salió bien, sin chulería.
Fallamos nosotros, no el jugador: nada de «nos dejó tirados» ni «nos hundió». Di «nosotros» o «yo», nunca «vosotros».

EL TONO (inventado: no copies ni la estructura ni las frases)
«Un rebote. Nos faltó un rebote y el tío se fue a sentar.»
«En el descanso llevaba 3 y yo ya estaba buscando excusas. Las guardo para otro día.»"""


def result_facts(s, lg: PickLog, game: Game, now: datetime) -> list[str]:
    n = clips.Night(s, now - LEAD)  # el que acaba pasada la medianoche también es de hoy
    return night_facts(s, [lg]) + [f"{n.name(lg.player_id)}, hoy: {p}" for p in dossier._plays(n, {"game": game, "pid": lg.player_id})[:45]] + dossier._game(n, game)


def results(s, now: datetime) -> list[tuple[str, str, str]]:
    """[(jugador, texto, clave)] de los partidos de la tarde que ya han acabado y de los que tuiteamos un pick, para citarlo: uno por
    partido, cuando están resueltos todos sus picks gratis. Los que acaban más tarde de la 1:30 van en el resumen de las 10:00."""
    day = (now.astimezone(alerts.MADRID) - LEAD).date()
    noon = datetime.combine(day, time(12), alerts.MADRID)
    tweeted = [int(k.rsplit(":", 1)[1]) for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like(f"buffer:racha:%:{day}:%")).order_by(AlertSent.id))]
    rows = s.execute(select(PickLog, Game).join(Game, Game.id == PickLog.game_id).where(
        PickLog.id.in_(tweeted), PickLog.result.in_(("win", "loss")), PickLog.value.is_not(None),
        Game.start_time >= tracking._naive(noon), Game.start_time < tracking._naive(noon + timedelta(hours=12)))).all()  # fmt: skip
    out = []
    for lg, game in {g.id: (lg, g) for lg, g in sorted(rows, key=lambda r: tweeted.index(r[0].id))}.values():  # de cada partido, el último
        free = list(s.scalars(select(PickLog).where(PickLog.game_id == game.id, PickLog.vip.is_not(True))))
        if _seen(s, mark := f"buffer:acaba:{game.id}") or any(p.result is None for p in free):
            continue
        won, lost = (sum(p.result == r for p in free) for r in ("win", "loss"))
        home, away = (clips.nick(s.get(Team, t)) for t in (game.home_team_id, game.away_team_id))
        name = x_replies.plain_name(s.get(Player, lg.player_id).name)
        tail = f"En el {home} - {away}: ✅ {won} · ❌ {lost}" if won + lost > 1 else "✅ Acertado" if won else "❌ Fallado"
        first = _opening(lambda lg=lg, game=game: result_facts(s, lg, game, now), STORY, lg.stat in x_replies.SUMS, RESULT)
        out.append((name, f"{first or f'{name} ha acabado con {lg.value:g} {x_replies._word(lg.stat, lg.value)}.'}\n\n{tail}", mark))
    return out


def _opening(gather, room: int, total: bool = False, task: str = writer.PICK, *long: bool) -> str:
    """El principio del tuit con los datos que da `gather()`, o "" si algo falla: sin él, el resto sigue."""
    try:
        last = [t["text"].split("\n")[0] for t in _last()]
        return writer.opening(facts, last, total, min(room, STORY), task, *long) if (facts := gather()) else ""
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


def _more(s, player: Player, hits: int, now: datetime, turn: int) -> str:
    """La respuesta a nuestro pick, con los enlaces: quién más tiene pick hoy o, si no hay nadie, en cuántos de sus últimos partidos lo
    cumplió. turn: los picks tuiteados hasta ahora; cambia la frase de uno al siguiente y a quién nombra."""
    who = lambda p: x_replies.NICKNAMES.get(p.name) or x_replies.plain_name(p.name)
    me, of = who(player), x_replies.STREAK_OF
    ids = list(dict.fromkeys(lg.player_id for lg, _ in x_replies.live_picks(s, now) if lg.player_id != player.id))
    if ids:
        cut = turn * 3 % len(ids)
        *some, last = [who(s.get(Player, i)) for i in (ids[cut:] + ids[:cut])[:3]]
        names = f"{', '.join(some)} y {last}" if some else last
        texts = (f"¿No te convence {me}? Hoy también hay pick de {names}, gratis", f"Hoy también hay pick de {names}. Gratis, con la casa que mejor lo paga",
                 f"De {names} también hay pick hoy. Están todos aquí, gratis", f"Si esperabas algo de {names}, hoy también hay pick. Y gratis")  # fmt: skip
    else:
        texts = (f"{me} lo ha cumplido en {hits} de sus últimos {of} partidos. Los tienes uno a uno en la web, y lo que salga luego, en Telegram",
                 f"¿Por qué {me}? Por {hits} de sus últimos {of} partidos. Están todos en la web. El próximo pick, en Telegram antes que aquí",
                 f"{hits} de los últimos {of} partidos de {me} habrían entrado. Míralos en la web. Y si sale otro pick, lo pongo en Telegram")  # fmt: skip
    return f"{texts[turn % len(texts)]}\n\n👉 t.me/Gipsy365\n🌐 gipsy365.com"


def _ask_now(s, now: datetime) -> bool:
    """A la IA, una vez cada media hora: su cupo gratis es de 20 al día y lo usan los vídeos. Se apunta en vez de mirar el minuto: el 23/12
    solo valían los 4 primeros y las pasadas, de 7 min, se los saltaban."""
    if _seen(s, asked := f"buffer:ia:{now:%Y-%m-%d-%H}:{now.minute // 30}"):
        return False
    alerts._store(s, "BUFFER", [asked])
    return True


def _cheaper(s, lg: PickLog, now: datetime) -> str:
    """«En Paf, la misma apuesta paga 1,70», con la casa que menos paga ahora de las que se miran cada pocos minutos; o ""."""
    here = tracking.price_now(s, lg, now) or lg.price
    asks = [(p, b) for b in picks.FRESH_BOOKS if b != lg.bookmaker and (p := tracking.price_now(s, SimpleNamespace(
        game_id=lg.game_id, market=lg.market, bookmaker=b, side=lg.side, player_id=lg.player_id, line=lg.line), now))]  # fmt: skip
    price, book = min(asks, default=(here, ""))
    return f"En {book}, la misma apuesta paga {price:.2f}".replace(".", ",") if here - price >= 0.05 else ""


def day_picks(s, now: datetime):
    """Los picks gratis del día, hasta LISTED, en una lista: primero los que más vienen cumpliendo. Sin Premium o con pocos, un pick."""
    best = {p[0].player_id: p for p in reversed(x_replies.best_picks(s, now))}  # uno por jugador
    best = sorted(best.values(), key=lambda p: (p[3], p[0].prob), reverse=True)
    if len(best) < LIST_MIN or not _premium():
        return streak(s, now)
    if not _ask_now(s, now):
        return None
    top = best[:LISTED]
    # la historia y la tarjeta, de uno que no haya salido ya hoy
    today = now.astimezone(alerts.MADRID).date()
    told = {k.split(":")[2] for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like(f"buffer:racha:%:{today}:%")))}
    star = next((p for p in top if str(p[0].player_id) not in told), top[0])
    lg, game, games, _ = star
    if not (first := _opening(lambda: story_facts(s, star, s.get(Player, lg.player_id), now), STORY, lg.stat in x_replies.SUMS, writer.DAY)) and now.astimezone(alerts.MADRID).time() < time(21, 30):
        return None  # luego sale sin historia: la lista vale por sí sola
    lines = [f"🎯 {x_replies.plain_name(s.get(Player, p.player_id).name)}, {x_replies.pick_words(p.stat, p.side, p.line)}\n"
             f"💰 {x_replies.price_words(s, p, now)}\n📊 Lo cumple en {hits} de sus {x_replies.STREAK_OF} últimos" for p, _, _, hits in top]  # fmt: skip
    rest = len({lg.id for lg, _ in x_replies.live_picks(s, now)}) - len(top)
    more = f"Y {rest} más, gratis, en gipsy365.com" if rest > 0 else "Cada uno, partido a partido, en gipsy365.com"
    png = x_replies._pick_card(s, lg, game, games, price=x_replies.price_words(s, lg, now))
    text = "\n\n".join([*[first] * bool(first), "Los picks de hoy:", *lines, f"{more} · +18", "#NBA #apuestas"])
    return [(text, [("racha.png", png)] if png else [])], [f"buffer:lista:{p[0].id}" for p in top]


def streak(s, now: datetime):
    today = now.astimezone(alerts.MADRID).date()
    days = {f"{today - timedelta(days=i)}" for i in range(x_replies.STREAK_REPEAT_DAYS)}
    keys = [k.split(":") for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("buffer:racha:%")))]
    if not (found := x_replies.pick_streak(s, now, {int(pid) for _, _, pid, day, *_ in keys if day in days})):
        return None
    if not _ask_now(s, now):
        return None
    lg, game, games, hits = found
    player = s.get(Player, lg.player_id)
    rival = s.get(Team, game.away_team_id if game.home_team_id == player.team_id else game.home_team_id).name
    price = x_replies.price_words(s, lg, now)
    long, extra = _premium(), ""
    if long:
        last = ", ".join(f"{card.stat_value(g['stats'], lg.stat):g}" for g in games[: x_replies.STREAK_OF])
        extra = "\n".join(filter(None, [_cheaper(s, lg, now), f"\n📊 Sus {x_replies.STREAK_OF} últimos, del más nuevo al más viejo: {last}"])) + "\n\n"
    pick = (f"🎯 {x_replies.plain_name(player.name)}, {x_replies.pick_words(lg.stat, lg.side, lg.line)}\n💰 {price}\n{extra or chr(10)}"
            f"{x_replies.when_of(game).capitalize()}, contra {rival} · +18\n\n#NBA #{clips.nick(s.get(Team, player.team_id))}")  # dos como mucho: con más, X lo enseña menos
    if not (first := _opening(lambda: story_facts(s, found, player, now), STORY if long else discord.TWEET_MAX - discord.tweet_len(pick) - 2, lg.stat in x_replies.SUMS, writer.PICK, *[True] * long)):
        return None
    png = x_replies._pick_card(s, lg, game, games, price=price)
    more = _more(s, player, hits, now, len(keys))
    return [(f"{first}\n\n{pick}", [("racha.png", png)] if png else []), (more, [])], [f"buffer:racha:{player.id}:{today}:{lg.id}"]


def week_report(now: datetime | None = None) -> bool:
    """Los lunes a las 18:00, cómo fue en X la semana que acabó ayer, comparada con la anterior, para el dueño (22/12: quiere verlo cada
    semana y no al acabar el mes de X Premium). Buffer no cuenta seguidores ni las respuestas a mano: para eso, el panel de X."""
    madrid = (now or datetime.now(UTC)).astimezone(alerts.MADRID)
    url, monday = os.environ.get("DISCORD_WEBHOOK_TWEETS_NBA"), madrid.date() - timedelta(days=7)
    if madrid.weekday() or madrid.hour < WEEK_AT or not url or not os.environ.get("BUFFER_API_KEY"):
        return False
    with SessionLocal() as s:
        if _seen(s, f"xweek:{monday}"):
            return False
        weeks = {monday: [], monday - timedelta(days=7): []}
        for e in _gql(VIEWS, i={"organizationId": ORG, "filter": {"status": ["sent"], "channelIds": [X_CHANNEL]}})["edges"]:
            day = datetime.fromisoformat(e["node"]["sentAt"]).astimezone(alerts.MADRID).date()
            m = {x["type"]: x["value"] for x in e["node"]["metrics"] or []}
            if m.get("impressions") and (week := day - timedelta(days=day.weekday())) in weeks:  # 0: borrado antes de medirse
                weeks[week].append((m, " ".join(e["node"]["text"].split())[:90]))
        tweets, before = weeks.values()
        if not tweets:
            return False
        views = lambda t: t[0]["impressions"]
        mean = lambda ts: sum(map(views, ts)) / len(ts)
        total = lambda kind: round(sum(m.get(kind) or 0 for m, _ in tweets))
        change = f" (la anterior, {mean(before):.0f}: {mean(tweets) / mean(before) - 1:+.0%})" if before else ""
        best, worst = max(tweets, key=views), min(tweets, key=views)
        text = (f"📈 **Tu semana en X, del {monday:%d/%m} al {monday + timedelta(days=6):%d/%m}**\n"
                f"👀 **{mean(tweets):.0f} visitas por tuit**{change}\n"
                f"📝 {len(tweets)} tuits · {total('impressions')} visitas · ❤️ {total('reactions')} · 💬 {total('comments')} · 🔁 {total('reposts')}\n"
                f"🏆 El mejor, {views(best):.0f}: «{best[1]}…»\n🥶 El peor, {views(worst):.0f}: «{worst[1]}…»\n"
                "Seguidores y tus respuestas a mano: <https://x.com/i/account_analytics>")  # fmt: skip
        if not discord.send_files(url, text, []):
            return False
        alerts._store(s, "BUFFER", [f"xweek:{monday}"])
        return True


SLOTS = ((time(10), summary), (time(12), recap), (time(19), streak), (time(20, 30), day_picks), (time(22), streak))  # 23/12: era a las 13:30, y a esa hora casi nunca hay picks


def slots(s, day: date) -> list[tuple[datetime, Callable]]:
    """[(hora de Madrid, qué sale)]. Los días con partidos por la tarde sale un pick LEAD antes de cada uno (los que empiezan casi a la vez,
    juntos) en lugar del de hora fija que le caiga al lado."""
    tips = []
    for t in x_replies.early_tips(s, day):
        if not tips or t - tips[-1] > HOUR:
            tips.append(t)
    early = [t - LEAD for t in tips if all(job is not day_picks or abs(datetime.combine(day, at, alerts.MADRID) - t + LEAD) > HOUR for at, job in SLOTS)]
    fixed = [(datetime.combine(day, at, alerts.MADRID), job) for at, job in SLOTS]
    return sorted([(at, job) for at, job in fixed if job is not streak or all(abs(at - e) > HOUR for e in early)] + [(e, streak) for e in early], key=lambda x: x[0])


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
        lost = lambda text, why: url and discord.send_one(url, {"content": f"⚠️ Este tuit no ha salido ({why}). Hay que ponerlo a mano:\n```\n{text}\n```"})
        todo, today = [], slots(s, madrid.date())
        for (at, job), (then, _) in zip(today, [*today[1:], (today[-1][0] + LATE, None)], strict=True):
            mark = f"buffer:{at:%H%M}:{madrid.date()}"
            if at <= madrid < min(at + LATE, then) and not _seen(s, mark) and (made := job(s, now)):  # nunca dos a la vez
                todo.append((made[0], [mark, *made[1]]))
        for thread, marks in todo:
            alerts._store(s, "BUFFER", marks)  # antes de publicar: mejor perder un tuit que repetirlo
            try:
                _send(thread)
            except Exception as e:
                log.exception("Buffer post failed")
                lost(thread[0][0], str(e)[:200])
                continue
            sent += 1
        for name, text, mark in results(s, now):
            alerts._store(s, "BUFFER", [mark])
            if quote(name, text):
                sent += 1
            else:
                lost(text, f"es la cita del tuit de {name}")
    return sent

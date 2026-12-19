"""Respuestas para X: material para que el dueño conteste a otras cuentas, en su canal (#x-respuestas, webhook
DISCORD_WEBHOOK_X_REPLIES). X prohíbe automatizar respuestas: las copia y las publica él a mano.

18/12/2026, como lo pidió el dueño: solo hay respuesta cuando hay algo a lo que responder. Es baja un jugador importante (la
gente lo está tuiteando) y tenemos un pick gratis de un compañero que sin él viene cumpliendo ese pick: «Austin Reaves sin Luka
está en 28 puntos por partido». Como mucho una por baja y una por pick, escrita como la pondría él: sin hashtags, cuotas ni Gipsy365.
Se borra al empezar el partido, si el pick pierde su valor o si el que era baja al final juega.

Además, cada tarde una guía (send_guide) con botones que buscan en X a quién responder y qué decir a quien pide un pick.

También la racha del día (pick_streak), que es un tuit propio de un jugador con pick: la publica buffer.py.
"""

import logging
import math
import unicodedata
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select

from bet321 import picks, tracking
from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, PickLog, Player, PlayerGameStats, Team
from bet321.notify import alerts, bajas, card, discord, images
from bet321.players_api import _season, player_games
from bet321.tracking import _naive

log = logging.getLogger(__name__)

CHANNEL = "X_REPLIES"
WITHIN = timedelta(hours=24)
MIN_WITHOUT, MIN_WITH = 3, 3  # partidos de cada tramo: con menos, el dato es azar
MIN_LINE = 4  # «0,2 asistencias sin Barnes» no le interesa a nadie
MIN_JUMP = 0.10  # lo que tiene que cambiar su media sin el compañero para compararla con la de los dos en pista
STREAK_OF, STREAK_MIN = 10, 7  # racha del día: cumple en 7 de sus últimos 10 partidos o más
STREAK_REPEAT_DAYS = 3
GUIDE_FROM, GUIDE_LAST, GUIDE_PICKS, GUIDE_GAMES = 19, 21, 3, 4  # horas de Madrid: a las 21 sale aunque no haya picks

# cuentas a las que responder (Proyecto/Plan de marketing.md, miradas una a una el 17/12/2026); las que ya nos siguen, delante
TIPSTERS = ("Makarrismo", "NbaGreenBet", "zonatipsterNBA", "danicrack18_", "PelonPickShow", "EVStrategyHub", "EltitoGrama", "DonMiicky",
            "ElTiteAnalista", "SoyCharlyPicks", "melvonijr", "bucketsbase")  # fmt: skip
MEDIA = ("NBAspain", "GIGANTESbasket", "nbamaniacs", "hispanosnba", "NBALatam")

# como los llama todo el mundo
NICKNAMES = {"Giannis Antetokounmpo": "Giannis", "Luka Dončić": "Luka", "LeBron James": "LeBron",
             "Victor Wembanyama": "Wemby", "Shai Gilgeous-Alexander": "Shai"}  # fmt: skip
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}
WORDS = {"pts": ("punto", "puntos"), "reb": ("rebote", "rebotes"), "ast": ("asistencia", "asistencias"),
         "fg3m": ("triple", "triples"), "stl": ("robo", "robos"), "blk": ("tapón", "tapones")}  # fmt: skip
SUMS = {"pra": "puntos, rebotes y asistencias", "pr": "puntos y rebotes", "pa": "puntos y asistencias", "ra": "rebotes y asistencias"}


def plain_name(name: str) -> str:
    """Como se escribe en un tuit, sin acentos raros ni "Jr.": "Jusuf Nurkić" → "Jusuf Nurkic"."""
    plain = unicodedata.normalize("NFKD", name.replace("Đ", "D").replace("đ", "d")).encode("ascii", "ignore").decode()
    return " ".join(p for p in plain.split() if p.lower().strip(".") not in SUFFIXES) or name


def short_name(name: str) -> str:
    return NICKNAMES.get(name) or plain_name(name).split()[-1]


def goal(side: str, line: float) -> int:
    """Lo que tiene que hacer para que salga el pick: más de 7,5 → 8 (o más); menos de 10,5 → 10 (o menos)."""
    return math.ceil(line) - 1 if side == "under" else math.floor(line) + 1


def _word(stat: str, n: float) -> str:
    return f"entre {SUMS[stat]}" if stat in SUMS else WORDS[stat][n != 1]


def _amount(stat: str, side: str, line: float) -> tuple[str, str]:
    """("8 rebotes", "8 rebotes o más"); sumas: ("45 entre puntos...", "45 o más entre puntos...")."""
    num, more = goal(side, line), "o menos" if side == "under" else "o más"
    word = _word(stat, num)
    return f"{num} {word}", f"{num} {more} {word}" if stat in SUMS else f"{num} {word} {more}"


def pick_words(stat: str, side: str, line: float) -> str:
    """"menos de 10,5 puntos", "más de 44,5 entre puntos, rebotes y asistencias"."""
    return f"{'menos' if side == 'under' else 'más'} de {line:g} ".replace(".", ",") + _word(stat, line)


def price_words(s, lg: PickLog, now: datetime) -> str:
    """"1,73 en Winamax": lo que paga ahora o, si no se sabe, con lo que se publicó."""
    return f"{tracking.price_now(s, lg, now) or lg.price:.2f}".replace(".", ",") + f" en {lg.bookmaker}"


def _n(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def _mean(vals: list[float]) -> float:
    return sum(vals) / len(vals)


def score(without: list[float], with_: list[float], side: str, line: float) -> tuple | None:
    """Cómo de buena es la respuesta (mejor, la más alta; antes un "más de" que un "menos de"), o None si lo que hace sin el
    compañero no apoya el pick: la media y dos de cada tres partidos."""
    if line < MIN_LINE or len(without) < MIN_WITHOUT or len(with_) < MIN_WITH:
        return None
    hits = sum(card.hit(v, side, line) for v in without)
    if not card.hit(_mean(without), side, line) or hits * 3 < len(without) * 2:
        return None
    return side != "under", hits / len(without), len(without)


def replies(name: str, mate: str, stat: str, side: str, line: float, without: list[float], with_: list[float], when: str) -> list[str]:
    """Tres formas de contestar a «{mate} es baja» con el pick de su compañero `name`."""
    who, out = NICKNAMES.get(name) or plain_name(name), short_name(mate)
    much, least = _amount(stat, side, line)
    avg = lambda v: f"{v:.0f}" if v >= 10 else _n(v).removesuffix(",0")
    a, b = _mean(without), _mean(with_)
    k, n = sum(card.hit(v, side, line) for v in without), len(without)
    span = f"{k} de los {n} partidos" if k < n else f"los {n} partidos"
    under = side == "under"
    both = f", con los dos en pista en {avg(b)}" if (b - a if under else a - b) >= MIN_JUMP * b else ""
    return [f"{who} sin {out} está en {avg(a)} {_word(stat, a)} por partido{both}",
            f"Pues {who} no ha pasado de {much} en {span} sin {out}" if under else f"Pues ojo con {who}, {least} en {span} sin {out}",
            f"Sin {out} yo {when} no veo a {who} pasando de {much}" if under else f"Sin {out} yo {when} veo a {who} con {least}"]  # fmt: skip


def when_of(game: Game) -> str:
    hour = game.start_time.replace(tzinfo=UTC).astimezone(alerts.MADRID).hour
    return "esta noche" if hour >= 20 or hour < 9 else "hoy"


def live_picks(s, now: datetime) -> list[tuple[PickLog, Game]]:
    """Los picks de jugadores NBA que están en la web (board_api.todays_picks) y se juegan en 24 h, sin los VIP ni los que
    han perdido su valor."""
    q = (select(PickLog, Game).join(Game, Game.id == PickLog.game_id).order_by(Game.start_time, PickLog.id)
         .where(PickLog.sport == "nba", PickLog.player_id.is_not(None), PickLog.stat.in_([*WORDS, *SUMS]), PickLog.vip.is_not(True),
                PickLog.withdrawn_at.is_(None), PickLog.result.is_(None), Game.start_time > _naive(now),
                Game.start_time <= _naive(now + WITHIN)))  # fmt: skip
    return [(lg, g) for lg, g in s.execute(q)]


def _season_games(s, pid: int, now: datetime) -> list[dict]:
    """Los partidos que ha jugado esta temporada, del más nuevo al más viejo."""
    season = _season("nba", now.date())
    return [g for g in player_games(s, pid, 100)["games"] if g["minutes"] and g["team_score"] is not None and g["season"] == season]


def _split(s, pid: int, team: int, mate: dict, games: list[dict]) -> tuple[list[dict], list[dict]]:
    """Sus partidos (sin el compañero, con él), solo los de este equipo y desde que llegó el compañero."""
    here = set(s.scalars(select(PlayerGameStats.game_id).where(PlayerGameStats.player_id == pid, PlayerGameStats.team_id == team)))
    games = [g for g in games if g["game_id"] in here and datetime.fromisoformat(g["date"]) >= mate["first"]]
    return [g for g in games if g["game_id"] not in mate["played"]], [g for g in games if g["game_id"] in mate["played"]]


def _pick_card(s, lg: PickLog, game: Game, games: list[dict], mate: str = "", without: list[dict] = (), with_: list[dict] = (),
               price: str = "") -> bytes | None:
    """Tarjeta del pick con los datos que lo apoyan (card.render_fact): sus últimos 10 partidos o, con `mate`, los que jugó sin él."""
    try:
        value = lambda g: card.stat_value(g["stats"], lg.stat)
        mean = lambda gs: _mean([value(g) for g in gs])
        mins = lambda gs: _mean([g["minutes"] for g in gs])
        player, home, away = s.get(Player, lg.player_id), s.get(Team, game.home_team_id), s.get(Team, game.away_team_id)
        at_home = home.id == player.team_id
        rival = away if at_home else home
        base, before = (without, with_) if mate else (games[:10], games)
        shown = base[:10]
        hits = sum(card.hit(value(g), lg.side, lg.line) for g in shown)
        good, unit = hits * 2 > len(shown), discord.STAT_SHORT[lg.market]
        # en verde, lo que apoya el pick
        tile = lambda label, gs, foot: (label, _n(mean(gs)), foot, card.hit(mean(gs), lg.side, lg.line))
        count = lambda gs: f"en {len(gs)} partido{'s' * (len(gs) > 1)}"
        where, versus = [g for g in games if g["home"] == at_home], [g for g in games if g["opponent"]["id"] == rival.id]
        tiles = [tile(f"Con {short_name(mate)}", with_, count(with_))] if mate else []
        tiles += [tile("Últimos 5", games[:5], "de media"), tile("Temporada", games, count(games))]
        if where and not mate:
            tiles.append(tile("En casa" if at_home else "Fuera de casa", where, count(where)))
        if versus:
            tiles.append(tile(f"Contra {rival.short_name}", versus, count(versus)))
        top, a, b = max(shown, key=value), mins(base), mins(before)
        tiles += [("Su mejor partido", f"{value(top):g}", f"contra {top['opponent']['short_name']}", None),
                  ("Minutos", _n(a), f"{'con él' if mate else 'temporada'} {_n(b)}", None if abs(a - b) < 0.05 * b else a > b)]  # fmt: skip
        title = f"{unit}, partidos sin {mate}" if mate else f"{unit}, últimos {len(shown)} partidos"
        note = f"{hits}/{len(shown)} con {goal(lg.side, lg.line)} o {'menos' if lg.side == 'under' else 'más'}"
        fact = {"name": player.name, "game": {"home": {"short_name": home.short_name}, "away": {"short_name": away.short_name},
                                              "start_time": game.start_time.replace(tzinfo=UTC).isoformat()},
                "value": mean(base), "unit": unit, "good": good,
                "sub": f"De media en {len(base)} partidos sin {mate}" if mate else f"De media en sus últimos {len(base)} partidos",
                "tag": "Pick de hoy", "big": f"{'-' if lg.side == 'under' else '+'}{lg.line:g}".replace(".", ","), "big_sub": f"{unit} · {price}" if price else unit,
                "tiles": tiles, "games": shown, "stat": lg.stat, "side": lg.side, "line": lg.line,
                "chart": (title.upper(), note.upper(), good)}  # fmt: skip
        pics = images.for_pick(s, {"game": {"sport": "nba", "home": {"id": home.id}, "away": {"id": away.id}}, "player": {"id": player.id}})
        return card.render_fact(fact, **pics)
    except Exception:  # sin imagen el texto sigue valiendo
        log.exception("Pick fact card render failed")
        return None


def _found(s, now: datetime) -> list[tuple]:
    """[(nota, pick, partido, baja, partidos sin él, partidos con él)], la mejor respuesta primero."""
    if not (live := live_picks(s, now)):
        return []
    absent = {t: [m for m in ms if bajas._starter(s, m["id"])] for t, ms in picks.absent_teammates(s).items()}
    out = []
    for lg, game in live:
        team = s.get(Player, lg.player_id).team_id
        if not (mates := absent.get(team)):
            continue
        games = _season_games(s, lg.player_id, now)
        for mate in mates:
            sides = _split(s, lg.player_id, team, mate, games)
            mark = score(*([card.stat_value(g["stats"], lg.stat) for g in side] for side in sides), lg.side, lg.line)
            if mark:
                out.append((mark, lg, game, mate, *sides))
    return sorted(out, key=lambda f: f[0], reverse=True)


def send(now: datetime | None = None) -> int:
    """Un mensaje por cada baja que beneficia a uno de nuestros picks, y fuera los que ya no valen. Devuelve cuántos manda."""
    now = now or datetime.now(UTC)
    if not (url := alerts._webhook(CHANNEL)):
        return 0
    with SessionLocal() as s:
        found, sent = _found(s, now), 0
        valid = {(mate["id"], lg.id) for _, lg, _, mate, *_ in found}
        mates, used = set(), set()  # una por baja y una por pick
        for key in list(s.scalars(select(AlertSent.key).where(AlertSent.key.like("xbaja:%")))):
            _, mate, pick, mid = key.split(":")
            if (int(mate), int(pick)) in valid:
                mates.add(int(mate))
                used.add(int(pick))
            elif discord.delete_tweet(url, mid):  # también si ya lo quitó el botón "Ya tuiteado"
                s.execute(delete(AlertSent).where(AlertSent.key == key))
                s.commit()
        for _, lg, game, mate, without, with_ in found:
            if mate["id"] in mates or lg.id in used:
                continue
            name, start = s.get(Player, lg.player_id).name, game.start_time.replace(tzinfo=UTC).astimezone(alerts.MADRID)
            vals = [[card.stat_value(g["stats"], lg.stat) for g in side] for side in (without, with_)]
            options = replies(name, mate["name"], lg.stat, lg.side, lg.line, *vals, when_of(game))
            teams = "–".join(s.get(Team, t).short_name for t in (game.home_team_id, game.away_team_id))
            body = (f"🚑 **{mate['name']} es baja** ({teams}, {start:%H:%M}) y tenemos pick: {lg.bet}\n"
                    "Responde a un tuit que lo cuente. Elige una; la imagen es opcional.\n" + "\n".join(f"```\n{o}\n```" for o in options))  # fmt: skip
            png = _pick_card(s, lg, game, _season_games(s, lg.player_id, now), mate["name"], without, with_)
            query = f'"{plain_name(mate["name"])}" (baja OR out OR lesión OR descartado) -filter:replies'
            if not (mid := discord.send_tweet(url, body, [("dato.png", png)] if png else [], [("Buscar a quién responder", query)])):
                continue  # se reintenta en la siguiente pasada
            alerts._store(s, CHANNEL, [f"xbaja:{mate['id']}:{lg.id}:{mid}"])
            mates.add(mate["id"])
            used.add(lg.id)
            sent += 1
        if sent:
            log.info("X replies sent: %d", sent)
        return sent


def best_picks(s, now: datetime) -> list[tuple[PickLog, Game, list[dict], int]]:
    """[(pick, partido, partidos del jugador, en cuántos de los 10 últimos cumple)], el que más viene cumpliendo primero."""
    out = []
    for lg, game in live_picks(s, now):
        if len(games := _season_games(s, lg.player_id, now)) < STREAK_OF:
            continue
        hits = sum(card.hit(card.stat_value(g["stats"], lg.stat), lg.side, lg.line) for g in games[:STREAK_OF])
        if hits >= STREAK_MIN:
            out.append((lg, game, games, hits))
    return sorted(out, key=lambda p: (p[3], p[0].prob), reverse=True)


def pick_streak(s, now: datetime, recent: set[int]) -> tuple[PickLog, Game, list[dict], int] | None:
    """El pick de la racha del día, sin los jugadores de `recent`."""
    return next((p for p in best_picks(s, now) if p[0].player_id not in recent), None)


def streak_text(name: str, stat: str, side: str, line: float, hits: int, rival: str, when: str, price: str) -> str:
    much, _ = _amount(stat, side, line)
    span = f"{hits} de sus últimos {STREAK_OF} partidos" if hits < STREAK_OF else f"sus últimos {STREAK_OF} partidos"
    did = f"no ha pasado de {much}" if side == "under" else f"ha llegado a {much}"
    return f"🔥 {name} {did} en {span}.\n\n🎯 Pick: {pick_words(stat, side, line)}\n💰 Cuota {price}\n\n{when.capitalize()}, contra {rival} 👀"


def streak_detail(name: str, stat: str, side: str, line: float, season: list[float], versus: list[float], rival: str) -> str:
    """Más razones para el pick (solo las que lo apoyan): su media y lo que hizo la última vez contra ese rival. Puede ser ""."""
    avg = _mean(season)
    why = [f"promedia {_n(avg)} {_word(stat, 2)} esta temporada"] if card.hit(avg, side, line) else []
    if versus and card.hit(versus[0], side, line):
        why.append(f"la última vez contra {rival} hizo {versus[0]:g}")
    return f"{plain_name(name).split()[-1]} {' y '.join(why)}." if why else ""


def _done(side: str, line: float, hits: int) -> tuple[str, str]:
    """("ha llegado a", "7 de los últimos 10"), o ("no ha pasado de", "los últimos 10")."""
    return "no ha pasado de" if side == "under" else "ha llegado a", f"{hits} de los últimos {STREAK_OF}" if hits < STREAK_OF else f"los últimos {STREAK_OF}"


def fact_text(name: str, stat: str, side: str, line: float, hits: int, when: str, turn: int) -> str:
    """Para un tuit que habla de ese partido o de ese jugador: solo el dato, sin cuota."""
    who, (did, span), much = NICKNAMES.get(name) or plain_name(name), _done(side, line, hits), _amount(stat, side, line)[0]
    return (f"Ojo {when} con {who}, {did} {much} en {span}", f"{who} {did} {much} en {span}, yo {when} me fijaría en él",
            f"Yo {when} estaría atento a {who}. En {span} {did} {much}")[turn % 3]  # fmt: skip


def asked_text(name: str, stat: str, side: str, line: float, hits: int, when: str, price: str, turn: int) -> str:
    """Para quien pide un pick. turn: para que las frases de la guía no empiecen igual."""
    did, span = _done(side, line, hits)
    start = (f"Yo {when} voy con", f"A mí {when} me gusta", f"Para {when} yo miraría a")[turn % 3]
    return (f"{start} {NICKNAMES.get(name) or plain_name(name)}, {pick_words(stat, side, line)}. "
            f"{did.capitalize()} {goal(side, line)} en {span} y está a {price}")  # fmt: skip


def send_guide(now: datetime | None = None) -> int:
    """La guía del día: a partir de las 19:00, si hay partidos esta noche. Se cambia por otra si se retira uno de sus picks y
    se borra al día siguiente."""
    now = now or datetime.now(UTC)
    if not (url := alerts._webhook(CHANNEL)):
        return 0
    madrid = now.astimezone(alerts.MADRID)
    night, open_ = f"{(madrid - timedelta(hours=12)).date()}", madrid.hour >= GUIDE_FROM
    with SessionLocal() as s:
        for key in list(s.scalars(select(AlertSent.key).where(AlertSent.key.like("xguia:%")))):
            _, day, mid, ids = key.split(":")
            if day == night:
                lost = ids and s.scalar(select(PickLog.id).where(PickLog.id.in_(map(int, ids.split(","))), PickLog.withdrawn_at.is_not(None)))
                if not open_ or not lost or not discord.get_tweet(url, mid):  # None: ya la quitó el dueño
                    return 0
            if discord.delete_tweet(url, mid):
                s.execute(delete(AlertSent).where(AlertSent.key == key))
                s.commit()
        if not open_:
            return 0
        games = list(s.scalars(select(Game).where(Game.sport == "nba", Game.status == "scheduled", Game.start_time > _naive(now),
                                                  Game.start_time <= _naive(now + WITHIN)).order_by(Game.start_time)))  # fmt: skip
        top = list({p[0].player_id: p for p in reversed(best_picks(s, now))}.values())[::-1][:GUIDE_PICKS]
        if not games or (not top and madrid.hour < GUIDE_LAST):
            return 0
        body = ("📋 **A quién responder hoy** · 10 minutos, 5 respuestas (los botones 🔎 abren sus tuits, lo último primero)\n"
                f"1. **Tipsters NBA:** de mil a 35 mil seguidores, ahí tu respuesta se ve. Primero los que ya te siguen: {TIPSTERS[0]} y {TIPSTERS[1]}.\n"
                "2. **Piden picks:** dales uno de los de abajo.\n"
                "3. **Bajas de hoy:** di a quién le viene bien. Si encaja con un pick, tienes su mensaje 🚑 aquí.\n"
                "4. **Medios NBA:** solo tuits de hace menos de 30 minutos; después hay cientos de respuestas.\n"
                "**El tuit bueno:** de hace menos de 2 horas y con pocas respuestas. **La tuya:** una frase, sin enlaces y nunca igual dos veces. "
                "Si te contestan, sigue tú la charla.")  # fmt: skip
        if top:
            names = [(s.get(Player, lg.player_id).name, lg, when_of(g), hits) for lg, g, _, hits in top]
            block = lambda title, lines: f"\n\n**{title}**\n" + "\n".join(f"```\n{x}\n```" for x in lines)
            body += block("Si el tuit va de su partido", [fact_text(n, lg.stat, lg.side, lg.line, hits, w, i) for i, (n, lg, w, hits) in enumerate(names)])
            body += block("Si te piden un pick", [asked_text(n, lg.stat, lg.side, lg.line, hits, w, price_words(s, lg, now), i) for i, (n, lg, w, hits) in enumerate(names)])
        latest = lambda accounts: f"({' OR '.join(f'from:{a}' for a in accounts)}) -filter:replies"
        searches = [("Tipsters NBA", latest(TIPSTERS)), ("Medios NBA", latest(MEDIA)),
                    ("Piden picks", "(pick OR picks OR apuesta OR apuestas OR pronóstico) nba ? lang:es -filter:links -filter:replies"),
                    ("Bajas de hoy", '(baja OR descartado OR lesión OR "no jugará") nba lang:es -filter:replies')]  # fmt: skip
        for g in list({g.id: g for g in [*(p[1] for p in top), *games]}.values())[:GUIDE_GAMES]:  # primero, los de esos picks
            home, away = s.get(Team, g.home_team_id), s.get(Team, g.away_team_id)
            both = f"{home.name.split()[-1]} {away.name.split()[-1]}"  # sueltos no: «Magic» o «Heat» salen en cualquier tuit
            searches.append((f"{home.short_name}–{away.short_name}", f'(({both}) OR "{home.name}" OR "{away.name}") lang:es -filter:replies'))
        if not (mid := discord.send_tweet(url, body, [], searches)):
            return 0  # se reintenta en la siguiente pasada
        alerts._store(s, CHANNEL, [f"xguia:{night}:{mid}:{','.join(str(p[0].id) for p in top)}"])
        return 1

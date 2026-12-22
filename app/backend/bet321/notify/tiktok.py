"""Los vídeos del día de TikTok: cuatro franjas, y en cada una un formato distinto cada vez.

Aquí se elige el formato (`FORMATS`; no se repite en varios días) y se arma el guion con los datos reales: los de la noche, los
jugadores y los juegos están en clips.py; los de las predicciones, aquí (solo picks gratis, nunca VIP). Al lanzarlo, el workflow
tiktok.yml le pone las frases, la voz y los dibujos (app/video/diario.py) y lo manda a Discord. Se publica cuando el dueño pulsa
el botón, nunca solo. En TikTok no se puede promocionar apuestas: ni cuotas, ni casas, ni la palabra pick.

Un guion es una lista de escenas (app/video/src/tiktok/types.ts). `options`: frases entre las que se elige una al azar, con
lo que sale escrito en gigante: en las de enfado tiene que ser la frase entera, que si no el subtítulo tapa la boca del balón.
`fixed`: no se reescribe. Las demás las reescribe una IA, que no puede tocar ningún número.
"""

import json
import logging
import os
import re
from datetime import UTC, datetime, time, timedelta

import httpx
from sqlalchemy import select

from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, Injury, PickLog, Player, Team
from bet321.notify import alerts, buffer, card, clips, discord, dossier, x_replies
from bet321.notify.clips import (
    Night,
    beat,
    dec,
    dolls,
    either,
    moments,
    nick,
    shout,
    tags,
    whole,
)
from bet321.notify.x_replies import SUMS, WORDS, goal, plain_name, short_name
from bet321.tracking import OWNER, _naive

log = logging.getLogger(__name__)

AHEAD = timedelta(hours=1, minutes=30)  # lo mínimo entre hacer el vídeo y el partido de hoy
REPEAT_DAYS = 5  # en las predicciones, un jugador no vuelve a salir en estos días
RESTS = 14  # y en los demás vídeos, en estos
LASTS = timedelta(hours=20)  # lo que se puede tardar en publicar un vídeo que no habla de un partido de hoy
BANNED = re.compile(r"apuest|apost|cuota|\bpicks?\b|\bvip\b|telegram|t\.me|unidades|bet365|winamax|stake", re.IGNORECASE)  # como en app/video/publicar.py
TIMED = re.compile(r"⏰ Sale solo <t:(\d+):")
WEB = {"kind": "web", "url": "gipsy365.com", "rows": ["DATOS DE CADA JUGADOR", "LESIONES", "PARTIDOS EN DIRECTO"]}
CLOSE = 3  # un fallo por más que esto no tiene gracia (o por más del 15 %, en los números grandes)
CHANNEL = "6b258b22b77058c04015b020"  # TikTok en Buffer; no es secreto
PARTS = {"pts": "PUNTOS", "reb": "REB.", "ast": "ASIS."}
ORDINAL = {1: "primer", 2: "segundo", 3: "tercer"}
VERB = {"reb": "cogió", "ast": "dio", "pts": "metió", "fg3m": "metió"}
SENT = "query($i: PostsInput!) { posts(input: $i, first: 5) { edges { node { text sentAt } } } }"

WEB_LINES = ["Tenéis más datos en la página web, Gipsy365.", "Y si queréis más datos, los tenéis en la página web, Gipsy365."]
WEB_TEXT = "Más datos en gipsy365.com"
WILD = "gritando, furioso"
ANGRY = "indignado, contándoselo a un amigo, rápido"
HAPPY = "eufórico, casi gritando de alegría"
CALM = "más tranquilo, cercano y con chispa"


def _when(m: dict) -> str:
    if m["period"] < 4:
        return f"en el {ORDINAL[m['period']]} cuarto"
    if m["period"] > 4:
        return "en la prórroga"
    left = m["clock"].split(":")
    n, unit = (int(left[0]), "minuto") if len(left) == 2 and int(left[0]) else (int(float(left[-1])), "segundo")
    return f"a falta de {n} {unit}{'s' * (n != 1)}"


def _words(stat: str, n: int) -> str:
    """Detrás de un número: "10 puntos"; en las sumas, nada (se explica aparte)."""
    return "" if stat in SUMS else f" {WORDS[stat][n != 1]}"


def last_night(s, lg: PickLog, game: Game, summary: dict) -> tuple[list[dict], str]:
    """Las escenas de lo que pasó con nuestro pick de anoche y la frase para el texto del vídeo."""
    player, home, away = s.get(Player, lg.player_id), s.get(Team, game.home_team_id), s.get(Team, game.away_team_id)
    under, won, top, end = lg.side == "under", lg.result == "win", goal(lg.side, lg.line), int(lg.value)
    name, short, unit = plain_name(player.name), short_name(player.name), _words(lg.stat, top)
    mine, rival = (home, away) if home.id == player.team_id else (away, home)
    claim = f"{top}{unit.upper()} {'O MENOS' if under else 'O MÁS'}"
    meter = lambda m, a, b: {"kind": "meter", "from": a, "value": b, "limit": top, "goal": not under, "clock": f"{m['period']}º {m['clock']}",
                             "score": f"{home.short_name} {m['home']} · {away.short_name} {m['away']}",
                             "parts": " + ".join(f"{m['parts'][k]} {PARTS[k]}" for k in card.SUMS[lg.stat]) if lg.stat in SUMS
                             else f"{WORDS[lg.stat][1].upper()} DE {short.upper()}"}  # fmt: skip
    if won:
        beats = [shout([("¡Toma ya! ¡Toma ya!", ["¡TOMA", "YA!"]), ("¡Te lo dije! ¡Te lo dije!", ["¡TE LO", "DIJE!"]),
                         ("¡Vamos, hombre! ¡Vamos!", ["¡VAMOS,", "HOMBRE!"])], "green", "hopeful", HAPPY, fx="confetti")]  # fmt: skip
    else:
        loud = short.upper()
        beats = [shout([(f"¡{short}! ¡Me has jodido la noche!", [f"¡{loud}!", "¡ME HAS JODIDO", "LA NOCHE!"]),
                         (f"¡No, {short}, no! ¡No me hagas esto!", [f"¡NO, {loud}!", "¡NO ME", "HAGAS ESTO!"]),
                         (f"¡{short}, tío! ¡Lo tenía hecho!", [f"¡{loud}, TÍO!", "¡LO TENÍA", "HECHO!"]),
                         (f"¡Venga ya, {short}! ¡Venga ya!", ["¡VENGA YA,", f"{loud}!"])], "red", "scream", WILD)]  # fmt: skip
    mood, bg = ("hopeful", "green") if won else ("angry", "navy")
    said = f"no pasaba de {top}{unit}" if under else f"llegaba a {top}{unit}"
    beats.append(beat(f"Que yo dije que {name} {said}, ¿vale?", bg, mood, {"kind": "pick", "name": name.upper(),
                       "info": f"ANOCHE, CONTRA {rival.name.split()[-1].upper()}", "claim": claim}, HAPPY if won else ANGRY))  # fmt: skip
    if lg.stat in SUMS:
        beats.append(beat(f"Entre {SUMS[lg.stat]}.", bg, mood, {"kind": "shout", "lines": SUMS[lg.stat].upper().replace(", ", "|").replace(" Y ", "|+ ").split("|")}))

    steps = moments(summary, str((player.external_ids or {}).get("espn")), lg.stat)
    steps = steps if steps and steps[-1]["total"] == end else []  # si no cuadra con el resultado, no se cuenta la jugada
    crossed = next((i for i, m in enumerate(steps) if (m["total"] > top if under else m["total"] >= top)), None)
    if crossed is not None and (won or under):  # la jugada con la que se pasa o con la que llega
        m, before = steps[crossed], steps[crossed - 1]["total"] if crossed else 0
        had = {**m, "parts": steps[crossed - 1]["parts"] if crossed else dict.fromkeys(m["parts"], 0)}
        beats.append(beat(f"Y {_when(m)} llevaba {before}{' justos' * (before == top)}.", "green" if under else bg, "hopeful" if under else "worried",
                           meter(had, max(0, before - 4), before)))  # fmt: skip
        if under:
            beats.append(shout([("¡Pues no!", ["¡PUES", "NO!"]), ("¿Y qué hace? ¡La lía!", ["¿Y QUÉ HACE?", "¡LA LÍA!"])], "red", "shocked"))
        beats.append(beat(f"Va, {m['how']}... ¡y {m['total']}!", "red" if under else "green", "shocked" if under else "hopeful", meter(m, before, m["total"])))
    elif not won and not under and steps:
        m = steps[-1]
        beats.append(beat(f"Y {_when(m)} llevaba {end}. ¡Le falta{'ba' if top - end == 1 else 'ban'} {top - end}!", "green", "hopeful", meter(m, max(0, end - 4), end)))
        beats.append(shout([("¿Y qué hizo? ¡Nada!", ["¿Y QUÉ HIZO?", "¡NADA!"]), ("¡Pues ni uno más!", ["¡NI UNO", "MÁS!"])], "red", "shocked"))
    off = abs(end - top)
    if not won:
        beats.append(beat(f"¡Por {off}! ¡Por {off}!", "red", "angry", {"kind": "shout", "lines": ["¡POR", f"{off}!"]}))
    rows = sorted(([t.name.split()[-1].upper(), p] for t, p in ((home, game.home_score), (away, game.away_score))), key=lambda r: -r[1])
    beat_them = rows[0][0] == mine.name.split()[-1].upper()
    team = ("Y encima su equipo ganó." if beat_them else "¡Y encima perdieron!") if not won else f"Acabó con {end}{_words(lg.stat, end)}."
    beats.append(beat(team, "green" if won else "red", mood, {"kind": "score", "rows": rows, "note": f"Y {short.upper()} ACABÓ CON {end}"}))
    beats.append(shout([("<exhales> Venga, a por el de hoy.", ["A POR EL", "DE HOY"])] if won else
                        [("<exhales> Bueno. Vale. Respiro.", ["RESPIRO"]), ("<exhales> Ya está. Ya se me pasa.", ["YA SE", "ME PASA"])], "navy", "calm", CALM))  # fmt: skip
    caption = (f"¡TE LO DIJE! 😎 Dije que {name} {said}… y acabó con {end}." if won else
               f"¡{short.upper()}, POR {off}! 😤 Dije que {said}… y acabó con {end}.")  # fmt: skip
    return beats, caption


def tonight(s, lg: PickLog, game: Game, games: list[dict], angry: bool, style: str = "", web: bool = False) -> tuple[list[dict], str]:
    """Las escenas del jugador de hoy: qué decimos, por qué, la pega (su último fallo) y la pregunta. `web`: nombra la página."""
    player, home = s.get(Player, lg.player_id), s.get(Team, game.home_team_id)
    at_home, under, top = home.id == player.team_id, lg.side == "under", goal(lg.side, lg.line)
    name, team, unit = plain_name(player.name), s.get(Team, player.team_id).name.split()[-1], _words(lg.stat, top)
    value = lambda g: int(card.stat_value(g["stats"], lg.stat))
    ok = lambda gs: sum(card.hit(value(g), lg.side, lg.line) for g in gs)
    what = (SUMS.get(lg.stat) or WORDS[lg.stat][1]).upper()
    bars = lambda title, gs: {"kind": "games", "title": title, "values": [value(g) for g in reversed(gs)], "limit": top, "goal": not under,
                              "note": f"{what} · {'TOPE' if under else 'META'} {top}"}  # fmt: skip
    info = f"{team.upper()} · {x_replies.when_of(game).upper()}, {game.start_time.replace(tzinfo=UTC).astimezone(alerts.MADRID):%H:%M}"
    who = {"kind": "pick", "name": name.upper(), "info": info}
    beats = [beat(f"Hoy voy con {name}, de los {team}.", "blue", "wink", who, style),
             beat(f"Y digo que {'no pasa de' if under else 'llega a'} {top}{unit or ' entre ' + SUMS[lg.stat]}.", "blue", "wink",
                   who | {"claim": f"{top}{unit.upper()} {'O MENOS' if under else 'O MÁS'}"})]  # fmt: skip
    n = max((k for k in (20, 15, 10) if len(games) >= k), key=lambda k: (ok(games[:k]) / k, k))
    beats.append(beat(f"¿Por qué? Pues porque {'se ha quedado ahí' if under else 'ha llegado'} en {ok(games[:n])} de sus últimos {n}.", "blue", "hopeful",
                       bars(f"{ok(games[:n])} DE SUS ÚLTIMOS {n}", games[:n])))  # fmt: skip
    where = [g for g in games if g["home"] == at_home][:15]
    if len(where) >= 5 and ok(where) >= 0.75 * len(where):
        place = "en casa" if at_home else "fuera de casa"
        beats.append(beat(f"Y {place}, como hoy, en {ok(where)} de {len(where)}.", "blue", "hopeful", bars(f"{place.upper()}: {ok(where)} DE {len(where)}", where)))
    if (miss := next((i for i, g in enumerate(games[:5]) if not card.hit(value(g), lg.side, lg.line)), None)) is not None:
        v = value(games[miss])
        ago = "en el último partido" if not miss else f"hace {miss + 1} partidos"
        beats.append(beat(f"Eso sí, ojo: {ago} {VERB.get(lg.stat, 'hizo')} {v}{_words(lg.stat, v) or ' entre ' + SUMS[lg.stat]}.", "navy", "worried", bars("SUS ÚLTIMOS 5", games[:5])))
    if web:
        beats.append(either(WEB_LINES, "green", "wink", WEB))
    ask = f"¿{'Pasa de' if under else 'Llega a'} {top}"
    beats.append(beat(f"¿Tú qué dices? {ask}, o no?", "blue", "wink", {"kind": "shout", "lines": [ask.upper(), "O NO?"]}, fixed=True))
    if angry:
        beats.append(shout([("Yo ya estoy tranquilo, ¿eh? Tranquilísimo.", ["YA ESTOY", "TRANQUILO"]),
                             ("Y como falle otra vez... no. No digo nada.", ["NO DIGO", "NADA"])], "navy", "boil"))  # fmt: skip
    return beats, f"Hoy voy con {name}: {x_replies._amount(lg.stat, lg.side, lg.line)[1]}. ¿{'Pasa o no pasa' if under else 'Llega o no llega'}?{f' {WEB_TEXT}' if web else ''} 🏀 {tags(name, team)}"


def told(now: datetime) -> str:
    """Los textos de los vídeos publicados en los dos últimos días, para contar cómo acabó lo que se dijo en ellos."""
    data = buffer._call(buffer.API, json={"query": SENT, "variables": {"i": {"organizationId": buffer.ORG, "filter": {"status": ["sent"], "channelIds": [CHANNEL]}}}})
    posts = [e["node"] for e in data["data"]["posts"]["edges"]]
    return " ".join(p["text"] for p in posts if p["sentAt"] and datetime.fromisoformat(p["sentAt"]) > now - timedelta(hours=48))


def pick_yesterday(s, now: datetime, captions: str) -> tuple[PickLog, Game] | None:
    """El pick de anoche que se cuenta: el del último vídeo, acertara o no; si no, el que falló por menos o, sin fallos así,
    el acierto más justo."""
    rows = s.execute(select(PickLog, Game).join(Game, Game.id == PickLog.game_id).where(
        PickLog.sport == "nba", PickLog.player_id.is_not(None), PickLog.stat.in_([*WORDS, *SUMS]), PickLog.vip.is_not(True),
        PickLog.result.in_(("win", "loss")), PickLog.value.is_not(None), Game.home_score.is_not(None), Game.start_time > _naive(now - timedelta(hours=30))
    ).order_by(PickLog.id)).all()  # fmt: skip
    said = [r for r in rows if plain_name(s.get(Player, r[0].player_id).name) in captions]
    if said:
        return said[0]
    off = lambda lg: abs(int(lg.value) - goal(lg.side, lg.line))
    rows = [(lg, g) for lg, g in rows if lg.withdrawn_at is None and off(lg) <= max(CLOSE, 0.15 * lg.line)]
    return min(rows, key=lambda r: (r[0].result == "win", off(r[0]) / r[0].line), default=None)


def pick_today(s, now: datetime, skip: set[int]) -> tuple[PickLog, Game, list[dict], int] | None:
    found = [p for p in x_replies.best_picks(s, now) if p[0].player_id not in skip and p[1].start_time > _naive(now + AHEAD)]
    return x_replies.soonest(found, now, timedelta(days=1))  # si hoy se juega por la tarde, de esos partidos


def _guion(n: Night, kind: str, title: str, about: str, caption: str, beats: list[dict], found: list[tuple], **look) -> dict:
    """`found`: los picks de hoy de los que habla; se puede publicar hasta que empiece el primero."""
    players = [lg.player_id for lg, *_ in found]
    return clips._guion(n, kind, title, about, caption, beats, players, **look) | {"start": int(min(g.start_time for _, g, *_ in found).replace(tzinfo=UTC).timestamp())}


def rage(n: Night) -> dict | None:
    """El de siempre: el fallo (o el acierto) de anoche, a gritos, y a quién miramos hoy. Como mucho uno por semana."""
    if not (found := pick_today(n.s, n.now, n.skip)) or not (before := pick_yesterday(n.s, n.now, told(n.now))):
        return None
    (old, played), (lg, game, games, _) = before, found
    beats, caption = last_night(n.s, old, played, n.summary(played))
    today, ask = tonight(n.s, lg, game, games, old.result == "loss")
    g = _guion(n, "enfado", "PREDICCIONES NBA", f"anoche, {n.name(old.player_id)} ({'acierto' if old.result == 'win' else 'fallo'}); hoy, {n.name(lg.player_id)}", f"{caption} {ask}", beats + today, [found])
    return g | {"names": sorted({*g["names"], n.name(old.player_id)}), "also": [old.player_id]}


def calm(n: Night) -> dict | None:
    """La predicción de hoy, tranquila y con sus datos, y la web al final."""
    if not (found := pick_today(n.s, n.now, n.skip)):
        return None
    lg, game, games, _ = found
    beats, caption = tonight(n.s, lg, game, games, False, CALM, web=True)
    return _guion(n, "prediccion", "LA PREDICCIÓN DE HOY", n.name(lg.player_id), caption, beats, [found], set="rays", cut="push")


def two_faces(n: Night) -> dict | None:
    """La predicción del que cambia según juegue en casa o fuera: solo si lo de hoy le pilla en el lado que nos da la razón."""
    for found in x_replies.best_picks(n.s, n.now):
        lg, game, games, _ = found
        if lg.player_id in n.skip or game.start_time < _naive(n.now + AHEAD):
            continue
        player = n.player(lg.player_id)
        home, under, top = game.home_team_id == player.team_id, lg.side == "under", goal(lg.side, lg.line)
        value = lambda g: int(card.stat_value(g["stats"], lg.stat))
        here, there = ([g for g in games if g["home"] is h] for h in (home, not home))
        if min(len(here), len(there)) < 6:
            continue
        a, b = (sum(map(value, gs)) / len(gs) for gs in (here, there))
        hits = sum(card.hit(value(g), lg.side, lg.line) for g in here[:10])
        if (b - a if under else a - b) < 0.2 * max(a, b) or hits < 0.7 * len(here[:10]):
            continue
        name, team, unit = n.name(lg.player_id), nick(n.teams[player.team_id]), _words(lg.stat, top)
        rival = nick(n.teams[game.away_team_id if home else game.home_team_id])
        mine, other = ("en casa", "fuera de casa") if home else ("fuera de casa", "en casa")
        what = " entre " + SUMS[lg.stat] if lg.stat in SUMS else unit
        note = (SUMS.get(lg.stat) or WORDS[lg.stat][1]).upper().replace(", ", " + ").replace(" Y ", " + ")
        low, high = (("here", a, mine), ("there", b, other)) if a < b else (("there", b, other), ("here", a, mine))
        split = lambda *on: {"kind": "split", "who": n.who(lg.player_id), "left": {"title": low[2].upper()} | ({"value": dec(low[1])} if low[0] in on else {}),
                             "right": {"title": high[2].upper()} | ({"value": dec(high[1])} if high[0] in on else {}), "on": [s for s, x in (("left", low), ("right", high)) if x[0] in on] or ["left", "right"], "note": note}  # fmt: skip
        claim = f"{top}{unit.upper()} {'O MENOS' if under else 'O MÁS'}"
        beats = [
            either(["Este jugador es dos personas distintas.", "Hay dos versiones de este jugador. Y hoy toca una."], "navy", "wink", split(), CALM),
            beat(f"{other.capitalize()}, {name} hace unos {whole(b)}{what}.", "navy", "calm", split("there")),
            beat(f"¿Y {mine}? {'Se queda en' if a < b else 'Sube a'} {whole(a)}.", "navy", "worried" if a < b else "hopeful", split("here", "there")),
            beat(f"{mine.capitalize()}, {'no ha pasado de' if under else 'ha llegado a'} {top} en {hits} de sus últimos {len(here[:10])}.", "blue", "hopeful",
                 {"kind": "games", "title": f"{mine.upper()}: {hits} DE {len(here[:10])}", "values": [value(g) for g in reversed(here[:10])], "limit": top, "goal": not under, "note": f"{note} · {'TOPE' if under else 'META'} {top}"}),
            beat(f"Y {x_replies.when_of(game)} juega {mine}, contra los {rival}. Así que yo digo {top} o {'menos' if under else 'más'}.", "orange", "hopeful",
                 {"kind": "pick", "name": name.upper(), "info": f"{team.upper()} · {x_replies.when_of(game).upper()}, {game.start_time.replace(tzinfo=UTC).astimezone(alerts.MADRID):%H:%M}", "claim": claim}),
            either(WEB_LINES, "green", "wink", WEB),
            shout([(f"¿Tú qué dices? ¿{'Pasa o no pasa' if under else 'Llega o no llega'}?", [f"¿{'PASA' if under else 'LLEGA'}", f"O NO {'PASA' if under else 'LLEGA'}?"])], "blue", "wink"),
        ]  # fmt: skip
        return _guion(n, "dos-caras", "LA PREDICCIÓN DE HOY", f"{name}, {mine} contra los {rival}", f"{mine.capitalize()} es uno. {other.capitalize()}, otro 👀 {x_replies.when_of(game).capitalize()} digo esto de {name}: {x_replies._amount(lg.stat, lg.side, lg.line)[1]}. ¿Tú qué dices? {WEB_TEXT} 🏀 {tags(name, team)}",
                      beats, [found], cut="slice")  # fmt: skip
    return None


def three(n: Night) -> dict | None:
    """Tres cosas que van a pasar esta noche, de tres jugadores de partidos distintos."""
    found = []
    for p in x_replies.best_picks(n.s, n.now):
        if p[1].start_time > _naive(n.now + AHEAD) and p[0].player_id not in n.skip and p[1].id not in {f[1].id for f in found}:
            found.append(p)
    if len(found := found[:3]) < 3:
        return None
    beats = [shout([("Tres cosas que van a pasar esta noche en la NBA. Apúntalas.", ["TRES COSAS", "QUE VAN A PASAR"]), ("Tengo tres corazonadas para esta noche en la NBA.", ["TRES", "CORAZONADAS"])], "navy", "wink", CALM)]
    for (lg, game, games, hits), first, bg in zip(found, clips.ORDER, ("blue", "purple", "orange")):
        under, top = lg.side == "under", goal(lg.side, lg.line)
        name, unit = n.name(lg.player_id), _words(lg.stat, top)
        what = f"{top}{unit or ' entre ' + SUMS[lg.stat]}"
        beats.append(beat(f"{first} {name} {'no pasa de' if under else 'llega a'} {what}.", bg, "wink", dolls(n.who(lg.player_id, pose="stand" if under else "cheer", value=top, label=f"{'' if lg.stat in SUMS else WORDS[lg.stat][1].upper() + ' '}{'O MENOS' if under else 'O MÁS'}"))))
        beats.append(beat(f"Le ha pasado en {hits} de sus últimos {x_replies.STREAK_OF}.", bg, "hopeful", {"kind": "games", "title": f"{hits} DE SUS ÚLTIMOS {x_replies.STREAK_OF}", "values": [int(card.stat_value(g["stats"], lg.stat)) for g in reversed(games[: x_replies.STREAK_OF])],
                          "limit": top, "goal": not under, "note": f"{(SUMS.get(lg.stat) or WORDS[lg.stat][1]).upper()} · {'TOPE' if under else 'META'} {top}"}))  # fmt: skip
    beats.append(shout([("¿Cuántas acierto? Di un número.", ["¿CUÁNTAS", "ACIERTO?"]), ("¿Cuál ves más difícil?", ["¿CUÁL VES", "MÁS DIFÍCIL?"])], "navy", "wink"))
    names = [n.name(f[0].player_id) for f in found]
    return _guion(n, "tres", "TRES COSAS PARA HOY", ", ".join(names), f"Esta noche: {'; '.join(f'{m}, {x_replies._amount(f[0].stat, f[0].side, f[0].line)[1]}' for m, f in zip(names, found))}. ¿Cuántas acierto? 👀 🏀 {tags(*names)}", beats, found, set="rays", cut="zoom", wear="band")  # fmt: skip


def results(n: Night) -> dict | None:
    """Cómo voy: las predicciones gratis de los últimos 7 días, buenas y malas, y la de hoy."""
    if not (found := pick_today(n.s, n.now, n.skip)):
        return None
    rows = n.s.execute(select(PickLog, Game).join(Game, Game.id == PickLog.game_id).where(
        PickLog.sport == "nba", PickLog.player_id.is_not(None), PickLog.stat.in_([*WORDS, *SUMS]), PickLog.vip.is_not(True), PickLog.withdrawn_at.is_(None),
        PickLog.result.in_(("win", "loss")), PickLog.value.is_not(None), Game.start_time > _naive(n.now - timedelta(days=7)))).all()  # fmt: skip
    won, lost = ([lg for lg, _ in rows if lg.result == r] for r in ("win", "loss"))
    if len(rows) < 8 or not won or not lost:
        return None
    off = lambda lg: abs(int(lg.value) - goal(lg.side, lg.line))
    worst, best = min(lost, key=off), max(won, key=lambda lg: off(lg) / lg.line)
    good = len(won) > len(lost)
    lg, game, *_ = found
    top, unit = goal(lg.side, lg.line), _words(lg.stat, goal(lg.side, lg.line))
    told_as = lambda p: f"{n.name(p.player_id)}. Dije {x_replies._amount(p.stat, p.side, p.line)[1]}, y acabó con {int(p.value)}."
    beats = [
        shout([("Toca hacer cuentas. Y las malas también se cuentan.", ["TOCA HACER", "CUENTAS"]), ("¿Acierto o me lo invento? Te enseño mi semana.", ["¿ACIERTO O", "ME LO INVENTO?"])], "navy", "wink", "sincero y cercano, riéndose un poco de sí mismo"),
        beat(f"Esta semana he dicho {len(rows)} cosas. He acertado {len(won)} y he fallado {len(lost)}.", "green" if good else "red", "hopeful" if good else "worried", {"kind": "score", "rows": [["ACIERTOS", len(won)], ["FALLOS", len(lost)]], "note": "MIS PREDICCIONES EN 7 DÍAS"}),
        beat(f"La mejor, {told_as(best)}", "green", "hopeful", dolls(n.who(best.player_id, pose="cheer", value=int(best.value), label=f"DIJE {goal(best.side, best.line)} O {'MENOS' if best.side == 'under' else 'MÁS'}"), title="LA MEJOR")),
        beat(f"La que más duele, {told_as(worst)}", "red", "worried", dolls(n.who(worst.player_id, pose="shrug", value=int(worst.value), label=f"DIJE {goal(worst.side, worst.line)} O {'MENOS' if worst.side == 'under' else 'MÁS'}"), title="LA QUE MÁS DUELE")),
        beat(f"¿Y para hoy? {n.name(lg.player_id)} {'no pasa de' if lg.side == 'under' else 'llega a'} {top}{unit or ' entre ' + SUMS[lg.stat]}.", "blue", "wink",
             {"kind": "pick", "name": n.name(lg.player_id).upper(), "info": f"{x_replies.when_of(game).upper()}, {game.start_time.replace(tzinfo=UTC).astimezone(alerts.MADRID):%H:%M}", "claim": f"{top}{unit.upper()} {'O MENOS' if lg.side == 'under' else 'O MÁS'}"}),
        shout([("¿Esta la acierto, o no?", ["¿LA ACIERTO,", "O NO?"]), ("¿Tú qué nota me pones?", ["¿QUÉ NOTA", "ME PONES?"])], "navy", "wink"),
    ]  # fmt: skip
    return _guion(n, "cuentas", "MIS CUENTAS", f"{len(won)} aciertos y {len(lost)} fallos en 7 días; hoy, {n.name(lg.player_id)}",
                  f"{len(won)} aciertos y {len(lost)} fallos esta semana. Las malas también se cuentan 😅 ¿Qué nota me pones? 🏀 {tags(n.name(lg.player_id))}", beats, [found], set="news", cut="push", wear="tie",
                  ticker=f"{len(won)} ACIERTOS  ·  {len(lost)} FALLOS  ·  ESTA SEMANA")  # fmt: skip


# franja: desde y hasta qué hora de Madrid se hace, y sus formatos con los días que descansa cada uno. Desde el 21/12/2026, solo los que
# dan para una historia; los de listas, premios y adivinanzas siguen en clips.py, sin usar
SLOTS = {
    "noche": (time(9, 30), time(14, 0), {clips.thriller: 1, clips.comeback: 1, clips.upset: 1}),
    "jugador": (time(14, 0), time(18, 30), {f: 3 for f in (clips.rematch, clips.back, clips.burst, clips.bench, clips.sidekick, clips.cold)}),
    "dato": (time(18, 30), time(21, 30), {f: 5 for f in (clips.leap, clips.hot, clips.drop, clips.home_away, clips.team_streak, clips.carbon)}),
    "previa": (time(21, 30), time(23, 59), {rage: 7, two_faces: 2, results: 7, calm: 1}),
}  # fmt: skip


def slot_at(s, madrid: datetime) -> str | None:
    """La franja de esta hora. Si hoy se juega por la tarde, la previa y la del jugador se cambian la hora: así llega antes del partido."""
    hours = {k: v[:2] for k, v in SLOTS.items()}
    if x_replies.early_tips(s, madrid.date()):
        hours["previa"], hours["jugador"] = hours["jugador"], hours["previa"]
    return next((k for k, (a, b) in hours.items() if a <= madrid.time() < b), None)


def choose(n: Night, slot: str, used: dict[str, str]) -> dict | None:
    """El guion de esta franja: el formato que más lleva sin salir, entre los que hoy dan para un vídeo. `used`: {formato: último día}."""
    formats = SLOTS[slot][2]
    order = sorted(formats, key=lambda f: used.get(f.__name__, ""))
    for rest in (1, 0.5):  # si con los descansos no sale ninguno, se acortan
        for f in order:
            if used.get(f.__name__, "") > f"{n.day - timedelta(days=max(1, formats[f] * rest))}":
                continue
            try:
                if guion := f(n):
                    guion |= dossier.build(n, guion)
            except Exception:  # un formato roto no deja el día sin vídeo
                log.exception("TikTok format failed: %s", f.__name__)
                continue
            if guion and (bad := BANNED.search(json.dumps(guion, ensure_ascii=False).replace('"kind": "pick"', ""))):
                log.error("TikTok format %s says %r", f.__name__, bad[0])
            elif guion:
                return {"start": int((n.now + LASTS).timestamp())} | guion | {"format": f.__name__}
    return None


def with_web(guion: dict) -> dict:
    """La mención a la web, justo antes de la pregunta final."""
    *beats, last = guion["beats"]
    return guion | {"beats": [*beats, either(WEB_LINES, "green", "wink", WEB), last], "caption": guion["caption"].replace(" 🏀", f" {WEB_TEXT} 🏀", 1)}


def _launch(**inputs: str) -> None:
    httpx.post(f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/actions/workflows/tiktok.yml/dispatches", timeout=30,
               headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json"},
               json={"ref": "main", "inputs": inputs}).raise_for_status()  # fmt: skip


def send(now: datetime | None = None) -> int:
    """Lanza el vídeo de la franja que toca, una vez. Solo en la nube (GITHUB_REPOSITORY)."""
    now = now or datetime.now(UTC)
    madrid = now.astimezone(alerts.MADRID)
    if not os.environ.get("GITHUB_REPOSITORY") or not os.environ.get("BUFFER_API_KEY"):
        return 0
    with SessionLocal() as s:
        if not (slot := slot_at(s, madrid)):
            return 0
        # tiktok:<día>:<franja>:<formato>:<jugadores>; hasta el 19/12/2026, tiktok:<día>:<jugador>:<pick>, siempre del enfadado (rage)
        done = [k.split(":") for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("tiktok:%")))]
        if any(k[1:3] == [f"{madrid.date()}", slot] for k in done):
            return 0
        rest = f"{madrid.date() - timedelta(days=REPEAT_DAYS if slot == 'previa' else RESTS)}"
        recent = {int(p) for k in done if k[1] > rest for p in (k[4].split("-") if len(k) == 5 else k[2:3]) if p}
        n = Night(s, now, recent)
        if slot != "previa" and madrid.hour < 13 and any(g.home_score is None for g in _of_last_night(s, n)):
            return 0  # aún falta algún resultado
        guion = choose(n, slot, {k[3] if len(k) == 5 else "rage": k[1] for k in sorted(done)})
        if guion is None and slot == "previa":
            return 0  # puede salir una predicción más tarde
        if guion and slot == "jugador" and madrid.toordinal() % 2:  # con lo que ya sale en las predicciones, uno de cada cuatro vídeos
            guion = with_web(guion)
        name, players = (guion["format"], guion["players"]) if guion else ("nada", [])
        if guion:
            _launch(action="make", guion=json.dumps(guion, ensure_ascii=False))
        alerts._store(s, "TIKTOK", [f"tiktok:{madrid.date()}:{slot}:{name}:{'-'.join(map(str, players))}"])
    return int(guion is not None)


def _open(channel: str) -> list[tuple[dict, int]]:
    """Los vídeos del canal que aún se pueden publicar y hasta cuándo."""
    r = discord._bot("GET", f"/channels/{channel}/messages?limit=100")
    found = [(m, b.get("custom_id", "").split(":")) for m in (r.json() if r and r.is_success else []) for row in m.get("components", []) for b in row["components"]]
    return [(m, int(k[2])) for m, k in found if k[:2] == ["tt", "ok"]]


def warn_out(now: datetime | None = None) -> int:
    """🚑 Un vídeo sin publicar habla de alguien que es baja en ese partido: se le dice al dueño, una vez por jugador."""
    now, channel, sent = now or datetime.now(UTC), os.environ.get("DISCORD_TIKTOK_CHANNEL"), 0
    if not channel or not (videos := [(m, end) for m, end in _open(channel) if end > now.timestamp()]):
        return 0
    with SessionLocal() as s:
        told = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like("tiktok-out:%"))))
        for m, end in videos:
            for player, comment in x_replies.out_at(s, _naive(datetime.fromtimestamp(end, UTC)), now):
                key = f"tiktok-out:{m['id']}:{player.id}"
                if key in told or plain_name(player.name) not in plain_name(m["content"]):
                    continue
                text = f"🚑 <@{OWNER}> **{player.name} es baja** en este partido{f' ({comment})' if comment else ''}. Mejor no publiques este vídeo."
                r = discord._bot("POST", f"/channels/{channel}/messages", {"content": text, "message_reference": {"message_id": m["id"], "fail_if_not_exists": False}})
                if r and r.is_success:
                    alerts._store(s, "TIKTOK", [key])
                    sent += 1
    return sent


def publish_timed(now: datetime | None = None) -> int:
    """Un vídeo solo sale sin que el dueño pulse el botón si él ha pedido una hora y Claude la ha escrito en su mensaje («⏰ Sale solo <t:…:f>»).
    Si alguien que sale en él está de baja en ese momento, no se publica: se le avisa y decide él con su botón. Una vez por vídeo."""
    now, channel, sent = now or datetime.now(UTC), os.environ.get("DISCORD_TIKTOK_CHANNEL"), 0
    if not channel or not os.environ.get("GITHUB_REPOSITORY"):
        return 0
    due = [m for m, end in _open(channel) if end > now.timestamp() and (at := TIMED.search(m["content"])) and int(at[1]) <= now.timestamp()]
    if not due:
        return 0
    with SessionLocal() as s:
        hurt = [plain_name(name) for name in s.scalars(select(Player.name).join(Injury, Injury.player_id == Player.id).where(Injury.status == "Out"))]
        for m in due:
            if s.scalar(select(AlertSent.id).where(AlertSent.key == (key := f"tiktok-timed:{m['id']}"))):
                continue
            alerts._store(s, "TIKTOK", [key])  # antes de lanzarlo: mejor que no salga a que salga dos veces
            tell = lambda text, mid=m["id"]: discord._bot("POST", f"/channels/{channel}/messages", {"content": f"<@{OWNER}> {text}", "message_reference": {"message_id": mid, "fail_if_not_exists": False}})
            if out := next((name for name in hurt if name in plain_name(m["content"])), None):
                tell(f"🚑 **{out} está de baja ahora mismo**, así que no lo he publicado solo. Si crees que llega al partido, dale tú a «Publicar».")
                continue
            try:
                _launch(action="publish", post=re.search(r"tt:ok:\d+:([0-9a-f]{24})", json.dumps(m["components"]))[1], message=m["id"])
            except httpx.HTTPError:
                log.exception("Timed TikTok failed")
                tell("⚠️ No he podido publicarlo a su hora. Dale tú a «Publicar».")
                continue
            discord._bot("PATCH", f"/channels/{channel}/messages/{m['id']}", {"content": f"{m['content']}\n\n⏳ Publicando en TikTok… (un par de minutos)", "components": []})  # como el botón
            sent += 1
    return sent


def _spent(m: dict, now: datetime) -> bool:
    """Si un mensaje del canal ya no sirve: publicado hace una hora, caducado sin publicar o un aviso de ayer."""
    if ends := [int(b["custom_id"].split(":")[2]) for row in m.get("components", []) for b in row["components"] if b.get("custom_id", "").startswith("tt:")]:
        return max(ends) < now.timestamp()  # con el partido empezado, el Worker ya no deja publicarlo
    age = now - datetime.fromisoformat(m.get("edited_timestamp") or m["timestamp"])
    return age > (timedelta(hours=1) if m["content"].startswith("✅") else timedelta(days=1))


def clean(now: datetime | None = None) -> int:
    """Deja en 🎬・tiktok solo los vídeos que aún se pueden publicar. Las otras versiones las quita app/video/diario.py al publicar una."""
    now, channel = now or datetime.now(UTC), os.environ.get("DISCORD_TIKTOK_CHANNEL")
    r = channel and discord._bot("GET", f"/channels/{channel}/messages?limit=100")
    if not r or not r.is_success:
        return 0
    old = [m["id"] for m in r.json() if m["author"].get("bot") and _spent(m, now)]
    return sum(bool(d and d.is_success) for d in (discord._bot("DELETE", f"/channels/{channel}/messages/{mid}") for mid in old))


def _of_last_night(s, n: Night) -> list[Game]:
    """Los partidos de anoche, acabados o no."""
    noon = datetime.combine(n.day, time(0)) - timedelta(days=1) + clips.NIGHT
    return list(s.scalars(select(Game).where(Game.sport == "nba", Game.start_time >= noon, Game.start_time < noon + timedelta(days=1))))

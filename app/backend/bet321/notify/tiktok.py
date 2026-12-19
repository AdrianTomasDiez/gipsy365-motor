"""Vídeo diario de TikTok: qué pasó anoche con un pick nuestro y a quién miramos hoy.

Aquí solo se eligen los dos picks (gratis, nunca VIP) y se arma el guion con los datos reales; al lanzarlo, el workflow
tiktok.yml le pone las frases, la voz y los dibujos (app/video/diario.py) y lo manda a Discord. Se publica cuando el dueño
pulsa el botón, nunca solo. En TikTok no se puede promocionar apuestas: ni cuotas, ni casas, ni la palabra pick.

Un guion es una lista de escenas (app/video/src/tiktok/types.ts). `options`: frases entre las que se elige una al azar, con
lo que sale escrito en gigante: en las de enfado tiene que ser la frase entera, que si no el subtítulo tapa la boca del balón.
`fixed`: no se reescribe. Las demás las reescribe una IA, que no puede tocar ningún número.
"""

import json
import logging
import os
import re
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import select

from bet321.collectors import espn_nba
from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, PickLog, Player, Team
from bet321.notify import alerts, buffer, card, x_replies
from bet321.notify.x_replies import SUMS, WORDS, goal, plain_name, short_name
from bet321.tracking import _naive

log = logging.getLogger(__name__)

FROM, UNTIL = 12, 21  # horas de Madrid: antes casi nunca hay pick; después ya no da tiempo a verlo y publicarlo
AHEAD = timedelta(hours=2)  # lo mínimo entre hacer el vídeo y el partido de hoy
REPEAT_DAYS = 5  # un jugador no vuelve a salir en estos días
CLOSE = 3  # un fallo por más que esto no tiene gracia (o por más del 15 %, en los números grandes)
CHANNEL = "6b258b22b77058c04015b020"  # TikTok en Buffer; no es secreto
PARTS = {"pts": "PUNTOS", "reb": "REB.", "ast": "ASIS."}
ORDINAL = {1: "primer", 2: "segundo", 3: "tercer"}
VERB = {"reb": "cogió", "ast": "dio", "pts": "metió", "fg3m": "metió"}
SENT = "query($i: PostsInput!) { posts(input: $i, first: 5) { edges { node { text sentAt } } } }"

WILD = "gritando, furioso"
ANGRY = "indignado, contándoselo a un amigo, rápido"
HAPPY = "eufórico, casi gritando de alegría"
CALM = "más tranquilo, cercano y con chispa"


def moments(summary: dict, athlete: str, stat: str) -> list[dict]:
    """Cada vez que el jugador suma, según las jugadas de ESPN: lo que lleva, cuándo, el marcador y con qué."""
    have, out = dict.fromkeys(("pts", "reb", "ast"), 0), []
    for p in summary.get("plays") or []:
        who = [a["athlete"]["id"] for a in p.get("participants") or []]
        kind, shot = p["type"]["text"], p.get("scoringPlay")
        if athlete not in who[:2]:
            continue
        if shot and who[0] == athlete:
            part, n = "pts", p["scoreValue"]
            how = "tiro libre" if "Free Throw" in kind else "triple" if n == 3 else "mate" if "Dunk" in kind else "canasta"
        elif shot and "assists)" in p["text"]:
            part, n, how = "ast", 1, "asistencia"
        elif kind.endswith("Rebound") and who[0] == athlete:
            part, n, how = "reb", 1, "rebote"
        else:
            continue
        if part not in card.SUMS.get(stat, (stat,)):
            continue
        have[part] += n
        out.append({"total": sum(have.values()), "parts": dict(have), "how": how, "period": p["period"]["number"],
                    "clock": p["clock"]["displayValue"], "home": p["homeScore"], "away": p["awayScore"]})  # fmt: skip
    return out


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


def _beat(text: str, bg: str, mood: str, viz: dict, style: str = "", fixed: bool = False) -> dict:
    return {"text": text, "bg": bg, "mood": mood, "viz": viz} | ({"style": style} if style else {}) | ({"fixed": True} if fixed else {})


def _shout(options: list[tuple[str, list[str]]], bg: str, mood: str, style: str = "", **viz) -> dict:
    return _beat("", bg, mood, {"kind": "shout", "lines": [], **viz}, style) | {"options": options}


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
        beats = [_shout([("¡Toma ya! ¡Toma ya!", ["¡TOMA", "YA!"]), ("¡Te lo dije! ¡Te lo dije!", ["¡TE LO", "DIJE!"]),
                         ("¡Vamos, hombre! ¡Vamos!", ["¡VAMOS,", "HOMBRE!"])], "green", "hopeful", HAPPY, fx="confetti")]  # fmt: skip
    else:
        loud = short.upper()
        beats = [_shout([(f"¡{short}! ¡Me has jodido la noche!", [f"¡{loud}!", "¡ME HAS JODIDO", "LA NOCHE!"]),
                         (f"¡No, {short}, no! ¡No me hagas esto!", [f"¡NO, {loud}!", "¡NO ME", "HAGAS ESTO!"]),
                         (f"¡{short}, tío! ¡Lo tenía hecho!", [f"¡{loud}, TÍO!", "¡LO TENÍA", "HECHO!"]),
                         (f"¡Venga ya, {short}! ¡Venga ya!", ["¡VENGA YA,", f"{loud}!"])], "red", "scream", WILD)]  # fmt: skip
    mood, bg = ("hopeful", "green") if won else ("angry", "navy")
    said = f"no pasaba de {top}{unit}" if under else f"llegaba a {top}{unit}"
    beats.append(_beat(f"Que yo dije que {name} {said}, ¿vale?", bg, mood, {"kind": "pick", "name": name.upper(),
                       "info": f"ANOCHE, CONTRA {rival.name.split()[-1].upper()}", "claim": claim}, HAPPY if won else ANGRY))  # fmt: skip
    if lg.stat in SUMS:
        beats.append(_beat(f"Entre {SUMS[lg.stat]}.", bg, mood, {"kind": "shout", "lines": SUMS[lg.stat].upper().replace(", ", "|").replace(" Y ", "|+ ").split("|")}))

    steps = moments(summary, str((player.external_ids or {}).get("espn")), lg.stat)
    steps = steps if steps and steps[-1]["total"] == end else []  # si no cuadra con el resultado, no se cuenta la jugada
    crossed = next((i for i, m in enumerate(steps) if (m["total"] > top if under else m["total"] >= top)), None)
    if crossed is not None and (won or under):  # la jugada con la que se pasa o con la que llega
        m, before = steps[crossed], steps[crossed - 1]["total"] if crossed else 0
        had = {**m, "parts": steps[crossed - 1]["parts"] if crossed else dict.fromkeys(m["parts"], 0)}
        beats.append(_beat(f"Y {_when(m)} llevaba {before}{' justos' * (before == top)}.", "green" if under else bg, "hopeful" if under else "worried",
                           meter(had, max(0, before - 4), before)))  # fmt: skip
        if under:
            beats.append(_shout([("¡Pues no!", ["¡PUES", "NO!"]), ("¿Y qué hace? ¡La lía!", ["¿Y QUÉ HACE?", "¡LA LÍA!"])], "red", "shocked"))
        beats.append(_beat(f"Va, {m['how']}... ¡y {m['total']}!", "red" if under else "green", "shocked" if under else "hopeful", meter(m, before, m["total"])))
    elif not won and not under and steps:
        m = steps[-1]
        beats.append(_beat(f"Y {_when(m)} llevaba {end}. ¡Le falta{'ba' if top - end == 1 else 'ban'} {top - end}!", "green", "hopeful", meter(m, max(0, end - 4), end)))
        beats.append(_shout([("¿Y qué hizo? ¡Nada!", ["¿Y QUÉ HIZO?", "¡NADA!"]), ("¡Pues ni uno más!", ["¡NI UNO", "MÁS!"])], "red", "shocked"))
    off = abs(end - top)
    if not won:
        beats.append(_beat(f"¡Por {off}! ¡Por {off}!", "red", "angry", {"kind": "shout", "lines": ["¡POR", f"{off}!"]}))
    rows = sorted(([t.name.split()[-1].upper(), p] for t, p in ((home, game.home_score), (away, game.away_score))), key=lambda r: -r[1])
    beat_them = rows[0][0] == mine.name.split()[-1].upper()
    team = ("Y encima su equipo ganó." if beat_them else "¡Y encima perdieron!") if not won else f"Acabó con {end}{_words(lg.stat, end)}."
    beats.append(_beat(team, "green" if won else "red", mood, {"kind": "score", "rows": rows, "note": f"Y {short.upper()} ACABÓ CON {end}"}))
    beats.append(_shout([("<exhales> Venga, a por el de hoy.", ["A POR EL", "DE HOY"])] if won else
                        [("<exhales> Bueno. Vale. Respiro.", ["RESPIRO"]), ("<exhales> Ya está. Ya se me pasa.", ["YA SE", "ME PASA"])], "navy", "calm", CALM))  # fmt: skip
    caption = (f"¡TE LO DIJE! 😎 Dije que {name} {said}… y acabó con {end}." if won else
               f"¡{short.upper()}, POR {off}! 😤 Dije que {said}… y acabó con {end}.")  # fmt: skip
    return beats, caption


def tonight(s, lg: PickLog, game: Game, games: list[dict], angry: bool, style: str = "") -> tuple[list[dict], str]:
    """Las escenas del jugador de hoy: qué decimos, por qué, la pega (su último fallo) y la pregunta."""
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
    beats = [_beat(f"Hoy voy con {name}, de los {team}.", "blue", "wink", who, style),
             _beat(f"Y digo que {'no pasa de' if under else 'llega a'} {top}{unit or ' entre ' + SUMS[lg.stat]}.", "blue", "wink",
                   who | {"claim": f"{top}{unit.upper()} {'O MENOS' if under else 'O MÁS'}"})]  # fmt: skip
    n = max((k for k in (20, 15, 10) if len(games) >= k), key=lambda k: (ok(games[:k]) / k, k))
    beats.append(_beat(f"¿Por qué? Pues porque {'se ha quedado ahí' if under else 'ha llegado'} en {ok(games[:n])} de sus últimos {n}.", "blue", "hopeful",
                       bars(f"{ok(games[:n])} DE SUS ÚLTIMOS {n}", games[:n])))  # fmt: skip
    where = [g for g in games if g["home"] == at_home][:15]
    if len(where) >= 5 and ok(where) >= 0.75 * len(where):
        place = "en casa" if at_home else "fuera de casa"
        beats.append(_beat(f"Y {place}, como hoy, en {ok(where)} de {len(where)}.", "blue", "hopeful", bars(f"{place.upper()}: {ok(where)} DE {len(where)}", where)))
    if (miss := next((i for i, g in enumerate(games[:5]) if not card.hit(value(g), lg.side, lg.line)), None)) is not None:
        v = value(games[miss])
        ago = "en el último partido" if not miss else f"hace {miss + 1} partidos"
        beats.append(_beat(f"Eso sí, ojo: {ago} {VERB.get(lg.stat, 'hizo')} {v}{_words(lg.stat, v)}.", "navy", "worried", bars("SUS ÚLTIMOS 5", games[:5])))
    ask = f"¿{'Pasa de' if under else 'Llega a'} {top}"
    beats.append(_beat(f"¿Tú qué dices? {ask}, o no?", "blue", "wink", {"kind": "shout", "lines": [ask.upper(), "O NO?"]}, fixed=True))
    beats.append(_shout([("Mañana te cuento cómo acaba.", ["MAÑANA", "TE CUENTO"])], "blue", "hopeful"))
    if angry:
        beats.append(_shout([("Yo ya estoy tranquilo, ¿eh? Tranquilísimo.", ["YA ESTOY", "TRANQUILO"]),
                             ("Y como falle otra vez... no. No digo nada.", ["NO DIGO", "NADA"])], "navy", "boil"))  # fmt: skip
    tags = " ".join(f"#{re.sub(r'[^A-Za-z0-9]', '', w)}" for w in ("NBA", name, team, "baloncesto"))
    return beats, f"Hoy voy con {name}: {x_replies._amount(lg.stat, lg.side, lg.line)[1]}. ¿{'Pasa o no pasa' if under else 'Llega o no llega'}? 🏀 {tags}"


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
    return next((p for p in x_replies.best_picks(s, now) if p[0].player_id not in skip and p[1].start_time > _naive(now + AHEAD)), None)


def script(s, now: datetime, captions: str, found: tuple[PickLog, Game, list[dict], int]) -> dict:
    """El guion de hoy: lo de anoche, si hay algo que contar, y `found` (pick_today)."""
    lg, game, games, _ = found
    beats, caption, about = [], "", "sin historia de anoche"
    if before := pick_yesterday(s, now, captions):
        old, played = before
        try:
            summary = espn_nba._get("summary", event=played.external_ids["espn"])
        except Exception:  # sin las jugadas se cuenta solo el resultado
            log.exception("ESPN plays failed")
            summary = {}
        beats, caption = last_night(s, old, played, summary)
        about = f"anoche, {plain_name(s.get(Player, old.player_id).name)} ({'acierto' if old.result == 'win' else 'fallo'})"
    today, ask = tonight(s, lg, game, games, bool(before) and before[0].result == "loss", "" if before else CALM)
    name = plain_name(s.get(Player, lg.player_id).name)
    return {"slug": f"{now.astimezone(alerts.MADRID):%Y-%m-%d}-{name.split()[-1].lower()}", "caption": f"{caption} {ask}".strip(),
            "about": f"{about}; hoy, {name}", "start": int(game.start_time.replace(tzinfo=UTC).timestamp()),
            "names": sorted({name, *([plain_name(s.get(Player, before[0].player_id).name)] if before else [])}),
            "pick": lg.id, "player": lg.player_id, "beats": beats + today}  # fmt: skip


def send(now: datetime | None = None) -> int:
    """Lanza el vídeo del día en cuanto hay un pick bueno. Solo en la nube (GITHUB_REPOSITORY) y una vez al día."""
    now = now or datetime.now(UTC)
    madrid, repo = now.astimezone(alerts.MADRID), os.environ.get("GITHUB_REPOSITORY")
    if not repo or not os.environ.get("BUFFER_API_KEY") or not FROM <= madrid.hour < UNTIL:
        return 0
    with SessionLocal() as s:
        done = [k.split(":") for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("tiktok:%")))]
        if any(day == f"{madrid.date()}" for _, day, *_ in done):
            return 0
        recent = {int(player) for _, day, player, _ in done if day > f"{madrid.date() - timedelta(days=REPEAT_DAYS)}"}
        if not (found := pick_today(s, now, recent)):
            return 0
        guion = script(s, now, told(now), found)
        httpx.post(f"https://api.github.com/repos/{repo}/actions/workflows/tiktok.yml/dispatches", timeout=30,
                   headers={"Authorization": f"Bearer {os.environ['GH_TOKEN']}", "Accept": "application/vnd.github+json"},
                   json={"ref": "main", "inputs": {"action": "make", "guion": json.dumps(guion, ensure_ascii=False)}}).raise_for_status()  # fmt: skip
        alerts._store(s, "TIKTOK", [f"tiktok:{madrid.date()}:{guion['player']}:{guion['pick']}"])
    return 1

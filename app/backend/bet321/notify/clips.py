"""Los formatos de TikTok que salen de las estadísticas: la noche, un jugador, un dato o un juego.

Cada formato es una función que recibe la noche (`Night`) y devuelve un guion, o None si no hay nada que dé para ese vídeo: no se
fuerza. Cuál toca lo decide tiktok.py, que no repite formato ni jugador en varios días. Los datos salen de nuestra base y de ESPN.
Las frases con `options` son formas de decir lo mismo; se elige una al azar al montarlo. Nada de apuestas ni de burlas.
"""

import logging
import random
import re
from datetime import UTC, date, datetime, timedelta
from functools import cached_property

from sqlalchemy import select

from bet321.collectors import espn_nba
from bet321.models import Game, Player, PlayerGameStats, Team
from bet321.notify import card, images
from bet321.notify.x_replies import plain_name, short_name

log = logging.getLogger(__name__)

NIGHT = timedelta(hours=10)  # un partido de las 2:30 UTC es de la noche anterior
UNITS = {"pts": ("punto", "puntos"), "reb": ("rebote", "rebotes"), "ast": ("asistencia", "asistencias"), "fg3m": ("triple", "triples"),
         "stl": ("robo", "robos"), "blk": ("tapón", "tapones"), "tov": ("balón perdido", "balones perdidos"), "min": ("minuto", "minutos")}  # fmt: skip
DAYS = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]
ORDER = ("Uno.", "Dos.", "Y tres.")
# piel de los muñecos: la más parecida a la de su foto, para que no salga cualquiera
SKINS = ("#f3c9a0", "#c98f62", "#8d5a3b", "#6b4129")


def beat(text: str, bg: str, mood: str, viz: dict, style: str = "", fixed: bool = False) -> dict:
    return {"text": text, "bg": bg, "mood": mood, "viz": viz} | ({"style": style} if style else {}) | ({"fixed": True} if fixed else {})


def shout(options: list[tuple[str, list[str]]], bg: str, mood: str, style: str = "", **viz) -> dict:
    """Texto gigante: cada opción lleva lo que se oye y lo que se lee."""
    return beat("", bg, mood, {"kind": "shout", "lines": [], **viz}, style) | {"options": options}


def either(texts: list[str], bg: str, mood: str, viz: dict, style: str = "") -> dict:
    """Varias formas de decir lo mismo con la misma escena."""
    return beat("", bg, mood, viz, style) | {"options": [(t, None) for t in texts]}


def dolls(*who: dict, **kw) -> dict:
    return {"kind": "dolls", "who": list(who), **kw}


def qty(n: int, key: str) -> str:
    return f"{n} {UNITS[key][n != 1]}"


def whole(x: float) -> int:
    return int(x + 0.5)


def dec(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def nick(team: Team) -> str:
    """Como se dice hablando: "Spurs", "Blazers", "Sixers"."""
    last = team.name.split()[-1]
    return "Sixers" if last == "76ers" else last


def tags(*words: str) -> str:
    return " ".join(f"#{re.sub(r'[^A-Za-z0-9]', '', w)}" for w in ("NBA", *words, "baloncesto"))


def game_score(r: dict) -> float:
    """Nota de un partido (fórmula de Hollinger): puntos, pero también cómo los metió y todo lo demás."""
    return (r["pts"] + 0.4 * r["fgm"] - 0.7 * r["fga"] - 0.4 * (r["fta"] - r["ftm"]) + 0.7 * r["oreb"] + 0.3 * r["dreb"] + r["stl"]
            + 0.7 * r["ast"] + 0.7 * r["blk"] - 0.4 * r["pf"] - r["tov"])  # fmt: skip


def mean(rows: list[dict], key: str = "pts") -> float:
    return sum(r[key] for r in rows) / len(rows) if rows else 0.0


def _night(start: datetime) -> date:
    return (start - NIGHT).date()


def skin(photo) -> str | None:
    """El tono de la paleta más parecido al de las mejillas de la foto de ESPN (fondo transparente, cara centrada)."""
    if photo is None:
        return None
    photo = photo.convert("RGBA")
    top = (photo.getchannel("A").getbbox() or (0, 0))[1]
    w, h = photo.size
    spots = [photo.getpixel((int(w * x), int(top + (h - top) * y))) for x in (0.44, 0.46, 0.54, 0.56) for y in (0.42, 0.45, 0.48)]
    spots = sorted((p[:3] for p in spots if p[3] > 200), key=sum)
    if not spots:
        return None
    mid = spots[len(spots) // 2]
    rgb = lambda c: [int(c[i : i + 2], 16) for i in (1, 3, 5)]
    return min(SKINS, key=lambda c: sum((a - b) ** 2 for a, b in zip(rgb(c), mid)))


class Night:
    """Lo que hace falta para escribir los vídeos de hoy. `skip`: jugadores que ya han salido hace poco."""

    def __init__(self, s, now: datetime, skip: set[int] = frozenset()):
        self.s, self.now, self.skip = s, now, skip
        self.day = now.astimezone(card.MADRID).date()
        self.teams = {t.id: t for t in s.scalars(select(Team).where(Team.sport == "nba"))}
        self._summaries, self._rosters, self._skins = {}, {}, {}

    @cached_property
    def games(self) -> list[Game]:
        """Todos los partidos acabados hasta anoche, del más nuevo al más viejo. Los de esta tarde no: los vídeos cuentan «anoche»."""
        return [g for g in self.s.scalars(select(Game).where(Game.sport == "nba", Game.home_score.is_not(None), Game.start_time < self.now.astimezone(UTC).replace(tzinfo=None))
                                   .order_by(Game.start_time.desc())) if _night(g.start_time) < self.day]  # fmt: skip

    @cached_property
    def season(self) -> date:
        year = self.day.year - (self.day.month < 8)
        return date(year, 8, 1)

    @cached_property
    def last(self) -> list[Game]:
        return [g for g in self.games if _night(g.start_time) == self.day - timedelta(days=1)]

    @cached_property
    def _logs(self) -> tuple[dict, dict]:
        """({jugador: sus partidos de esta temporada, el más nuevo primero}, {jugador: los de la pasada})."""
        games, now, before = {g.id: g for g in self.games}, {}, {}
        rows = self.s.execute(select(PlayerGameStats.player_id, PlayerGameStats.team_id, PlayerGameStats.minutes, PlayerGameStats.stats, PlayerGameStats.game_id)
                              .where(PlayerGameStats.minutes > 0, PlayerGameStats.game_id.in_(select(Game.id).where(Game.sport == "nba"))))  # fmt: skip
        for pid, team, minutes, stats, gid in rows:
            if (g := games.get(gid)) is None:
                continue
            home = g.home_team_id == team
            row = {**stats, "pid": pid, "team": team, "min": whole(minutes), "game": g, "home": home, "rival": g.away_team_id if home else g.home_team_id,
                   "won": (g.home_score > g.away_score) == home, "night": _night(g.start_time)}  # fmt: skip
            (now if row["night"] >= self.season else before).setdefault(pid, []).append(row)
        for logs in (now, before):
            for r in logs.values():
                r.sort(key=lambda r: r["game"].start_time, reverse=True)
        return now, before

    @property
    def logs(self) -> dict[int, list[dict]]:
        return self._logs[0]

    @property
    def past(self) -> dict[int, list[dict]]:
        return self._logs[1]

    @cached_property
    def rows(self) -> list[dict]:
        """Lo que hizo cada jugador anoche, el mejor partido primero."""
        ids = {g.id for g in self.last}
        return sorted((r for logs in self.logs.values() for r in logs[:2] if r["game"].id in ids), key=game_score, reverse=True)

    def fresh(self, rows: list[dict]) -> list[dict]:
        return [r for r in rows if r["pid"] not in self.skip]

    def active(self, least: int = 12) -> list[int]:
        """Los que siguen jugando: han jugado en los últimos 5 días y llevan `least` partidos esta temporada."""
        return [pid for pid, logs in self.logs.items() if len(logs) >= least and pid not in self.skip and logs[0]["night"] >= self.day - timedelta(days=5)]

    def summary(self, g: Game) -> dict:
        if g.id not in self._summaries:
            try:
                self._summaries[g.id] = espn_nba._get("summary", event=g.external_ids["espn"])
            except Exception:  # sin el detalle de ESPN, los formatos que lo piden se saltan
                log.exception("ESPN summary failed")
                self._summaries[g.id] = {}
        return self._summaries[g.id]

    def player(self, pid: int) -> Player:
        return self.s.get(Player, pid)

    def name(self, pid: int) -> str:
        return plain_name(self.player(pid).name)

    def short(self, pid: int) -> str:
        return short_name(self.player(pid).name)

    def roster(self, team: Team) -> dict:
        """{id de ESPN o nombre: ficha} de la plantilla, para el dorsal."""
        if team.id not in self._rosters:
            try:
                people = espn_nba._get(f"teams/{espn_nba.ESPN_ABBR.get(team.short_name, team.short_name)}/roster")["athletes"]
            except Exception:  # sin plantilla, la camiseta sale sin número
                log.exception("ESPN roster failed")
                people = []
            self._rosters[team.id] = {k: p for p in people for k in (p["id"], espn_nba._key(p["displayName"]))}
        return self._rosters[team.id]

    def _team(self, pid: int) -> Team:
        return self.teams[self.logs[pid][0]["team"] if pid in self.logs else self.player(pid).team_id]

    @cached_property
    def league(self) -> list[dict]:
        """Las fichas de ESPN de todos los equipos (30 peticiones: solo lo piden los de adivinar)."""
        return list({c["id"]: c for team in self.teams.values() for c in self.roster(team).values()}.values())

    def card(self, pid: int) -> dict:
        """Su ficha de ESPN: dorsal, altura, dónde nació… Vacía si no lo encuentra."""
        p, roster = self.player(pid), self.roster(self._team(pid))
        return roster.get((p.external_ids or {}).get("espn")) or roster.get(espn_nba._key(p.name)) or {}

    def who(self, pid: int, **kw) -> dict:
        """Su muñeco: camiseta, dorsal y tono de piel."""
        p, team, found = self.player(pid), self._team(pid), self.card(pid)
        if pid not in self._skins:
            self._skins[pid] = skin(images._fetch(images.nba_photo_url(found["id"]))) if found else None
        return {"name": plain_name(p.name), "team": team.short_name, "num": found.get("jersey", "")} | ({"skin": self._skins[pid]} if self._skins[pid] else {}) | kw

    def record(self, g: Game, team: int) -> tuple[int, int]:
        """Victorias y derrotas con las que llegaba al partido (ESPN las da con él ya sumado)."""
        home = g.home_team_id == team
        won = (g.home_score > g.away_score) == home
        for c in self.summary(g).get("header", {}).get("competitions", [{}])[0].get("competitors", []):
            if c["homeAway"] == ("home" if home else "away") and c.get("record"):
                w, l = map(int, c["record"][0]["summary"].split("-"))
                return w - won, l - (not won)
        before = [(x.home_score > x.away_score) == (x.home_team_id == team) for x in self.games
                  if team in (x.home_team_id, x.away_team_id) and self.season <= _night(x.start_time) and x.start_time < g.start_time]  # fmt: skip
        return sum(before), len(before) - sum(before)

    def streak(self, team: int, before: Game | None = None) -> int:
        """Partidos seguidos ganados (positivo) o perdidos (negativo), hasta ahora o hasta antes de ese partido."""
        n = 0
        for g in self.games:
            if team not in (g.home_team_id, g.away_team_id) or _night(g.start_time) < self.season or (before and g.start_time >= before.start_time):
                continue
            won = (g.home_score > g.away_score) == (g.home_team_id == team)
            if n and won != (n > 0):
                break
            n += 1 if won else -1
        return n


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


def _points_by(n: Night, r: dict) -> dict[int, int]:
    """Puntos en cada cuarto, si las jugadas cuadran con su total."""
    steps, out, had = moments(n.summary(r["game"]), str((n.player(r["pid"]).external_ids or {}).get("espn")), "pts"), {}, 0
    for m in steps:
        out[m["period"]] = out.get(m["period"], 0) + m["total"] - had
        had = m["total"]
    return out if had == r["pts"] else {}


def _seconds(clock: str) -> float:
    left = clock.split(":")
    return int(left[0]) * 60 + float(left[1]) if len(left) == 2 else float(left[0])


def feat(n: Night, r: dict) -> tuple[str | int, str, str]:
    """Lo mejor que hizo: la cifra, su rótulo y cómo se dice ("con triple doble de Josh Giddey")."""
    name = n.name(r["pid"])
    if min(r["pts"], r["reb"], r["ast"]) >= 10:
        return f"{r['pts']}-{r['reb']}-{r['ast']}", "TRIPLE DOBLE", f"con triple doble de {name}"
    key = "reb" if r["reb"] >= 18 and r["pts"] < 35 else "ast" if r["ast"] >= 15 and r["pts"] < 35 else "pts"
    return r[key], UNITS[key][1].upper(), f"con {qty(r[key], key)} de {name}"


def _guion(n: Night, kind: str, title: str, about: str, caption: str, beats: list[dict], players: list[int] = (), **look) -> dict:
    return {"slug": f"{n.day}-{kind}", "kind": kind, "title": title, "about": about, "caption": caption, "players": list(players),
            "names": sorted({n.name(p) for p in players}), "beats": beats, **look}  # fmt: skip


# ——— La noche ———


def _sides(n: Night, g: Game) -> tuple[Team, Team, int, int]:
    """(ganador, perdedor, puntos, puntos)."""
    home, away = n.teams[g.home_team_id], n.teams[g.away_team_id]
    return (home, away, g.home_score, g.away_score) if g.home_score > g.away_score else (away, home, g.away_score, g.home_score)


def _favourite_by(n: Night, g: Game) -> float:
    """Por cuántos puntos era favorito el que perdió (0 si no lo era o si no iba claramente mejor)."""
    win, lose, *_ = _sides(n, g)
    (w1, l1), (w2, l2) = n.record(g, lose.id), n.record(g, win.id)
    if w1 + l1 < 5 or w2 + l2 < 5 or w1 / (w1 + l1) < w2 / (w2 + l2) + 0.1:
        return 0
    line = next((p["spread"] for p in n.summary(g).get("pickcenter") or [] if p.get("spread")), None)
    if line is None:
        return (w1 / (w1 + l1) - w2 / (w2 + l2)) * 25
    return max(0, -line if g.home_team_id == lose.id else line)


def _worst_gap(n: Night, g: Game) -> int:
    """De cuánto llegó a perder el que ganó."""
    sign = 1 if g.home_score > g.away_score else -1
    return max((sign * (p["awayScore"] - p["homeScore"]) for p in n.summary(g).get("plays") or []), default=0)


def _headlines(n: Night, star: dict) -> list[tuple[float, str, Game, list[dict]]]:
    """Lo que merece contarse de cada partido: (nota, tipo, partido, escenas)."""
    out = []
    for g in n.last:
        win, lose, a, b = _sides(n, g)
        W, L = nick(win), nick(lose)
        best = max((r for r in n.rows if r["game"].id == g.id and r["team"] == win.id), key=lambda r: (min(r["pts"], r["reb"], r["ast"]) >= 10, r["pts"]), default=None)
        hero = []
        if best and best["pid"] != star["pid"]:
            value, label, said = feat(n, best)
            hero = [beat(f"{said}.", "", "hopeful", dolls(n.who(best["pid"], pose="cheer", value=value, label=label)))]
        if (size := _favourite_by(n, g)) >= 5:
            (w1, l1), (w2, l2) = n.record(g, lose.id), n.record(g, win.id)
            sides = {"kind": "upset", "big": {"team": lose.short_name, "pts": b, "rec": f"{w1}-{l1}"}, "small": {"team": win.short_name, "pts": a, "rec": f"{w2}-{l2}"}}
            run = n.streak(lose.id, g)
            first = f"Los {L} venían de ganar {run} seguidos…" if run >= 3 else f"Los {L} eran los favoritos…"
            out.append((10 + size, "upset", g, [beat(first, "", "calm", sides), beat(f"y los tumban los {W}{',' if hero else '.'}", "", "hopeful", sides | {"fall": True}), *hero]))
        threes = {t: sum(r["fg3m"] for r in n.rows if r["game"].id == g.id and r["team"] == t) for t in (win.id, lose.id)}
        if (top := max(threes.values())) >= 20:
            who, other = (W, L) if threes[win.id] == top else (L, W)
            out.append((top - 8, "rain", g, [beat(f"A los {other} les caen {top} triples de los {who}. ¡{top}!", "", "hopeful", {"kind": "rain", "n": top, "label": f"TRIPLES DE LOS {who.upper()}"})]))
        score = {"kind": "score", "rows": [[W.upper(), a], [L.upper(), b]]}
        extra = len({p["period"]["number"] for p in n.summary(g).get("plays") or []}) - 4
        if a - b <= 2 or extra > 0:
            how = "en la prórroga" if extra > 0 else f"por {'uno' if a - b == 1 else 'dos'}"
            out.append((11 + 4 * max(0, extra) + (3 - min(3, a - b)), "thriller", g, [
                beat(f"Los {W} ganan {how} a los {L}{',' if hero else '.'}", "", "worried", score | {"note": how.upper()}), *hero]))  # fmt: skip
        if a - b >= 25:
            out.append((a - b - 13, "blowout", g, [beat(f"Paliza de los {W}. Ganan de {a - b} a los {L}.", "", "hopeful", {"kind": "count", "from": 0, "to": a - b, "label": "PUNTOS DE DIFERENCIA"})]))
        if (gap := _worst_gap(n, g)) >= 16:
            out.append((gap - 2, "comeback", g, [beat(f"Los {W} perdían de {gap}…", "", "worried", {"kind": "count", "from": 0, "to": gap, "label": "PUNTOS ABAJO"}),
                                                 beat(f"y le dan la vuelta a los {L}{',' if hero else '.'}", "", "hopeful", score | {"note": "¡REMONTADA!"}), *hero]))  # fmt: skip
        if hero:  # lo mínimo que se puede contar de un partido: quién ganó y con quién. Solo destaca si el partido fue muy grande
            out.append((game_score(best) - 16, f"player{best['pid']}", g, [beat(f"Ganan los {W}, {feat(n, best)[2]}.", "", "hopeful", hero[0]["viz"])]))
    return sorted(out, key=lambda h: h[0], reverse=True)


def _ticker(n: Night) -> str:
    return "  ·  ".join(f"{nick(w).upper()} {a}-{b} {nick(l).upper()}" for w, l, a, b in (_sides(n, g) for g in n.last))


def recap(n: Night) -> dict | None:
    if len(n.last) < 3:
        return None
    star, picked = n.rows[0], []
    for h in _headlines(n, star):  # tres, de partidos distintos; las sorpresas pueden repetirse, lo demás no
        if len(picked) < 3 and h[2].id not in {p[2].id for p in picked} and (h[1] == "upset" or h[1] not in {p[1] for p in picked}):
            picked.append(h)
    if len(picked) < 3:
        return None
    falls = sum(h[1] == "upset" for h in picked)
    hook = [("Anoche en la NBA se cayeron los gigantes.", ["SE CAYERON", "LOS GIGANTES"]), ("Anoche en la NBA ganó quien no tenía que ganar.", ["GANÓ QUIEN", "NO DEBÍA"])] if falls > 1 else [
        ("Tres cosas que te has perdido esta noche en la NBA.", ["TRES COSAS", "QUE TE HAS PERDIDO"]),
        ("Mientras dormías, en la NBA ha pasado de todo.", ["MIENTRAS", "DORMÍAS"]),
        ("La noche de la NBA, en medio minuto.", ["LA NOCHE", "EN MEDIO MINUTO"])]  # fmt: skip
    beats = [shout(hook, "navy", "wink", "presentador de informativos joven, rápido, claro y con chispa")]
    for (_, _, _, scenes), first, bg in zip(picked, ORDER, ("blue", "red", "purple")):
        beats += [b | {"bg": bg, "text": f"{first} {b['text']}" if i == 0 else b["text"]} for i, b in enumerate(scenes)]
    value, label, said = feat(n, star)
    beats.append(beat(f"¿El jugador de la noche? {n.name(star['pid'])}, {said.rsplit(' de ', 1)[0]}.", "green", "hopeful",
                      dolls(n.who(star["pid"], pose="cheer", value=value, label=label), title="JUGADOR DE LA NOCHE")))  # fmt: skip
    beats.append(shout([("¿Con qué te quedas tú? Te leo.", ["¿CON QUÉ", "TE QUEDAS?"]), ("¿Qué partido viste tú? Cuéntame.", ["¿QUÉ PARTIDO", "VISTE TÚ?"]),
                        ("¿Qué es lo que más te sorprende? Te leo.", ["¿QUÉ TE", "SORPRENDE MÁS?"])], "navy", "wink"))  # fmt: skip
    teams = [nick(_sides(n, h[2])[0]) for h in picked]
    return _guion(n, "resumen", "RESUMEN DE LA NOCHE", f"{', '.join(teams)} y {n.name(star['pid'])}",
                  f"{'Se cayeron los favoritos 🤯' if falls > 1 else 'Lo que te has perdido esta noche en la NBA 🌙'} Ganan {', '.join(teams[:2])} y {teams[2]}, y {n.name(star['pid'])} se sale. ¿Con qué te quedas? 🏀 {tags(*teams)}",
                  beats, set="news", cut="slice", wear="tie", tempo=1.1, ticker=_ticker(n))  # fmt: skip


# (estadística, mínimo para dar premio, rótulo, cómo se anuncia, por qué, postura)
AWARDS = [("ast", 11, "EL MÁS GENEROSO", "Premio al más generoso.", "Balón que le llega, balón que regala.", "cheer"),
          ("tov", 6, "MANOS DE MANTEQUILLA", "Premio manos de mantequilla.", "Nos puede pasar a todos.", "shrug"),
          ("reb", 15, "EL IMÁN", "Premio al imán.", "Todo lo que caía era suyo.", "cheer"),
          ("blk", 4, "EL PORTERO", "Premio al portero.", "Por ahí no se pasa.", "cheer"),
          ("fg3m", 6, "EL FRANCOTIRADOR", "Premio al francotirador.", "Desde lejos, todo dentro.", "shoot"),
          ("min", 40, "EL INCANSABLE", "Premio al incansable.", "No se sentó ni para beber agua.", "shrug"),
          ("stl", 4, "MANOS RÁPIDAS", "Premio manos rápidas.", "Balón que veía, balón que era suyo.", "cheer")]  # fmt: skip


def awards(n: Night) -> dict | None:
    if len(n.last) < 2:
        return None
    found, easy = [], 1 if len(n.last) > 4 else 0.7  # con pocos partidos se pide menos
    for key, least, title, said, why, pose in AWARDS:
        top = max(n.rows, key=lambda r: (r[key], game_score(r)))
        if top[key] >= least * easy and top["pid"] not in {r["pid"] for *_, r in found}:
            found.append((top[key] / least, key, title, said, why, pose, top))
    found = sorted(found, key=lambda f: f[0], reverse=True)[:4]
    if len(found) < 3:
        return None
    beats = [shout([("Los premios de la noche en la NBA. Pero los de verdad, los absurdos.", ["LOS PREMIOS", "ABSURDOS"]),
                    ("Anoche hubo NBA, y toca repartir premios. Muy poco serios.", ["PREMIOS", "POCO SERIOS"])], "purple", "wink", "presentador de una gala, divertido y con guasa")]  # fmt: skip
    for (_, key, title, said, why, pose, r), bg in zip(found, ("blue", "red", "green", "orange")):
        beats.append(beat(said, bg, "wink", {"kind": "shout", "lines": ["PREMIO:", title]}, fixed=True))
        beats.append(beat(f"{n.name(r['pid'])}, {qty(r[key], key)}. {why}", bg, "hopeful", dolls(n.who(r["pid"], pose=pose, value=r[key], label=UNITS[key][1].upper()), title=title)))
    beats.append(shout([("¿Y tú a quién le das un premio?", ["¿Y TÚ A QUIÉN", "SE LO DAS?"]), ("¿Cuál te parece el más merecido?", ["¿EL MÁS", "MERECIDO?"])], "purple", "wink"))
    names = [n.name(f[-1]["pid"]) for f in found]
    return _guion(n, "premios", "PREMIOS ABSURDOS", ", ".join(names), f"Los premios absurdos de la noche 🏆 {found[0][2].capitalize()}: {names[0]}. {found[1][2].capitalize()}: {names[1]}. ¿A quién le das tú uno? 🏀 {tags(*names[:2])}",
                  beats, [], set="quiz", cut="push", wear="bow", tempo=1.15) | {"names": names}  # fmt: skip


def top_five(n: Night) -> dict | None:
    if len(n.last) < 2:
        return None
    best = n.rows[:5]
    beats = [shout([("Los cinco mejores de anoche en la NBA. Y el uno es una locura.", ["LOS CINCO", "DE LA NOCHE"]), ("Mi top cinco de anoche. Seguro que no estás de acuerdo.", ["MI TOP 5", "DE ANOCHE"])],
                   "navy", "wink", "animado, con ritmo, subiendo la emoción hasta el número uno")]  # fmt: skip
    for i, (r, bg) in enumerate(zip(reversed(best), ("blue", "purple", "orange", "red", "green"))):
        value, label, said = feat(n, r)
        place = ("Cinco.", "Cuatro.", "Tres.", "Dos.", "¿Y el uno?")[i]
        extra = f" Y {qty(r['reb'], 'reb')}." if label == "PUNTOS" and r["reb"] >= 10 else f" Y {qty(r['ast'], 'ast')}." if label == "PUNTOS" and r["ast"] >= 9 else ""
        beats.append(beat(f"{place} {n.name(r['pid'])}, {said.rsplit(' de ', 1)[0]}.{extra}", bg, "hopeful", dolls(n.who(r["pid"], pose="cheer", value=value, label=label), title=f"NÚMERO {5 - i}")))
    beats.append(shout([("¿A quién he dejado fuera?", ["¿A QUIÉN HE", "DEJADO FUERA?"]), ("¿Cambiarías el orden?", ["¿CAMBIARÍAS", "EL ORDEN?"])], "navy", "wink"))
    names = [n.name(r["pid"]) for r in best]
    return _guion(n, "top5", "TOP 5 DE LA NOCHE", ", ".join(names), f"El top 5 de la noche, con {names[0]} en lo más alto 👑 ¿A quién he dejado fuera? 🏀 {tags(*names[:3])}", beats,
                  set="court", cut="zoom", wear="band", tempo=1.2) | {"names": names}  # fmt: skip


def thriller(n: Night) -> dict | None:
    """El partido que se decidió en el último minuto: la canasta con la que el ganador se puso por delante para siempre."""
    for g in sorted(n.last, key=lambda g: abs(g.home_score - g.away_score)):
        win, lose, a, b = _sides(n, g)
        if a - b > 4:
            return None
        sign, before, play = 1 if win.id == g.home_team_id else -1, None, None
        for p in n.summary(g).get("plays") or []:
            lead = sign * (p["homeScore"] - p["awayScore"])
            if p.get("scoringPlay") and lead > 0 and before is not None and sign * (before["homeScore"] - before["awayScore"]) <= 0:
                play = (p, before)
            before = p
        if not play or play[0]["period"]["number"] < 4 or _seconds(play[0]["clock"]["displayValue"]) > 40 or "Free Throw" in play[0]["type"]["text"]:
            continue
        p, had = play
        espn = p["participants"][0]["athlete"]["id"]
        hero = next((r for r in n.rows if r["game"].id == g.id and str((n.player(r["pid"]).external_ids or {}).get("espn")) == espn), None)
        left = int(_seconds(p["clock"]["displayValue"]))
        if not hero or left < 1:
            continue
        W, L, name = nick(win), nick(lose), n.name(hero["pid"])
        mine, theirs = (had["homeScore"], had["awayScore"]) if sign == 1 else (had["awayScore"], had["homeScore"])
        tie = mine == theirs
        rows = [[W.upper(), mine], [L.upper(), theirs]]
        how = "el triple" if p["scoreValue"] == 3 else "la canasta"
        beats = [
            shout([("Este partido se decidió al final del todo.", ["SE DECIDIÓ", "AL FINAL"]), ("Anoche, un final de infarto en la NBA.", ["UN FINAL", "DE INFARTO"])], "red", "shocked", "contando una historia que va a más, con tensión y emoción"),
            beat(f"{W} contra {L}. {'Empate a ' + str(mine) if tie else f'Los {W} pierden de {theirs - mine}'}.", "navy", "worried", {"kind": "score", "rows": sorted(rows, key=lambda r: -r[1]), "note": "EMPATE" if tie else "SE ACABA EL PARTIDO"}),
            beat(f"{'Queda' if left == 1 else 'Quedan'} {left} segundo{'s' * (left != 1)}…", "navy", "worried", {"kind": "clock", "from": left + 15, "to": left, "label": "ÚLTIMO CUARTO" if p["period"]["number"] == 4 else "PRÓRROGA"}, "susurrando, con el corazón a mil"),
            beat(f"La tiene {name}, se la juega él, tira, y…", "navy", "worried", {"kind": "last", "who": n.who(hero["pid"])}, "casi sin respirar, cada vez más rápido") | {"hold": 0.8},
            beat("¡DENTRO! ¡DENTRO! ¡Toma ya!", "green", "hopeful", {"kind": "last", "who": n.who(hero["pid"]), "end": "in"}, "gritando con todas sus fuerzas, la voz rota") | {"hold": 1.0},
            beat(f"¡Ganan los {W}, {a} a {b}!", "red", "hopeful", {"kind": "score", "rows": [[W.upper(), a], [L.upper(), b]], "note": "FINAL"}, "sin aliento, todavía sin creérselo"),
            beat(f"{name} acabó con {qty(hero['pts'], 'pts')}. Pero nadie se va a olvidar de {'ese' if p['scoreValue'] == 3 else 'esa'}.", "blue", "wink", dolls(n.who(hero["pid"], pose="cheer", value=hero["pts"], label="PUNTOS"))),
            shout([("¿Tú se la habrías dado?", ["¿SE LA", "HABRÍAS DADO?"]), ("¿A quién le das tú la última bola?", ["¿A QUIÉN LE DAS", "LA ÚLTIMA?"])], "navy", "wink"),
        ]  # fmt: skip
        return _guion(n, "final", "FINAL DE INFARTO", f"{W}-{L}, {how} de {name}", f"{left} segundos, y {name} mete {how} que decide el partido 🥶 ¿A quién le darías tú la última? 🏀 {tags(name, W, L)}", beats, [hero["pid"]],
                      set="court", cut="zoom", wear="band", tempo=1.15)  # fmt: skip
    return None


def _hero(n: Night, g: Game) -> dict | None:
    """El mejor del equipo que ganó."""
    win = _sides(n, g)[0]
    return next((r for r in n.fresh(n.rows) if r["game"].id == g.id and r["team"] == win.id), None)


def comeback(n: Night) -> dict | None:
    """El que iba perdiendo de mucho y acabó ganando."""
    for g in sorted(n.last, key=lambda g: -_worst_gap(n, g)):
        if (gap := _worst_gap(n, g)) < 14:
            return None
        if not (hero := _hero(n, g)):
            continue
        W, L, name = *(nick(t) for t in _sides(n, g)[:2]), n.name(hero["pid"])
        beats = [beat(f"Los {W} perdían de {gap}.", "navy", "worried", {"kind": "count", "from": 0, "to": gap, "label": "PUNTOS ABAJO"}),
                 beat(f"Y le dieron la vuelta a los {L}.", "green", "hopeful", _final(n, hero))]  # fmt: skip
        return _guion(n, "remontada", "LA REMONTADA", f"los {W} perdían de {gap} y ganaron a los {L}", f"Perdían de {gap} 😳 🏀 {tags(name, W, L)}", beats, [hero["pid"]], set="court", cut="zoom", wear="band", tempo=1.1)
    return None


def upset(n: Night) -> dict | None:
    """El favorito que cae contra quien no debía."""
    for g in sorted(n.last, key=lambda g: -_favourite_by(n, g)):
        if _favourite_by(n, g) < 6:
            return None
        if not (hero := _hero(n, g)):
            continue
        win, lose, a, b = _sides(n, g)
        (w1, l1), (w2, l2), W, L, name = n.record(g, lose.id), n.record(g, win.id), nick(win), nick(lose), n.name(hero["pid"])
        sides = {"kind": "upset", "big": {"team": lose.short_name, "pts": b, "rec": f"{w1}-{l1}"}, "small": {"team": win.short_name, "pts": a, "rec": f"{w2}-{l2}"}}
        beats = [beat(f"Los {L} eran los favoritos contra los {W}.", "navy", "calm", sides), beat(f"Y ganaron los {W}.", "red", "hopeful", sides | {"fall": True})]
        return _guion(n, "sorpresa", "NADIE LO ESPERABA", f"los {W} ganan a los {L}, que eran favoritos", f"Esto no estaba en el guion 😳 🏀 {tags(name, W, L)}", beats, [hero["pid"]], set="court", cut="slice", wear="band", tempo=1.1)
    return None


def rematch(n: Night) -> dict | None:
    """La revancha: lo pasó mal en su último partido, o la última vez contra este rival, y anoche se desquitó."""
    for r in sorted(n.fresh(n.rows), key=lambda r: -r["pts"]):
        logs = n.logs[r["pid"]]
        usual = mean(logs[1:])
        if r["pts"] < 20 or len(logs) < 8 or r["pts"] < 1.25 * usual:
            continue
        bad = next((x for x in logs[1:] if x["rival"] == r["rival"] and x["pts"] <= 0.65 * usual), None) or (logs[1] if logs[1]["pts"] <= 0.5 * usual else None)
        if not bad:
            continue
        name, days = n.name(r["pid"]), (r["night"] - bad["night"]).days
        whom = "contra el mismo rival" if bad["rival"] == r["rival"] else f"contra los {nick(n.teams[bad['rival']])}"
        beats = [beat(f"{days} {'día' if days == 1 else 'días'} antes, {whom}, {name} se quedó en {qty(bad['pts'], 'pts')}.", "navy", "worried", dolls(n.who(r["pid"], pose="sad", value=bad["pts"], label="PUNTOS"))),
                 beat(f"Anoche metió {r['pts']}.", "green", "hopeful", dolls(n.who(r["pid"], pose="cheer", value=r["pts"], label="PUNTOS")))]  # fmt: skip
        return _guion(n, "revancha", "LA REVANCHA", f"{name}, de {bad['pts']} a {qty(r['pts'], 'pts')}", f"De {bad['pts']} a {r['pts']} 🔥 🏀 {tags(name, nick(n.teams[r['team']]))}", beats, [r["pid"]], set="court", cut="zoom", wear="band", tempo=1.1)
    return None


# ——— Un jugador ———


def _ask(bg: str = "blue") -> dict:
    return shout([("¿Una noche loca, o el principio de algo?", ["¿NOCHE LOCA", "O ALGO MÁS?"]), ("¿Tú te lo esperabas?", ["¿TÚ TE LO", "ESPERABAS?"]),
                  ("¿Cuánto mete en el próximo?", ["¿CUÁNTO METE", "EN EL PRÓXIMO?"])], bg, "wink", "más tranquilo, con intriga")  # fmt: skip


def burst(n: Night) -> dict | None:
    """Uno que mete mucho más de lo que suele."""
    for r in sorted(n.fresh(n.rows), key=lambda r: -r["pts"]):
        logs = n.logs[r["pid"]]
        usual = mean(logs[1:])
        if r["pts"] < 27 or len(logs) < 9 or r["pts"] < 1.8 * usual:
            continue
        pid, name, short = r["pid"], n.name(r["pid"]), n.short(r["pid"])
        quarter = max(_points_by(n, r).values(), default=0)
        best = r["pts"] > max(x["pts"] for x in logs[1:])
        beats = [
            either([f"Este tío mete unos {whole(usual)} puntos por partido.", f"¿Conoces a {name}? Suele meter unos {whole(usual)} puntos."], "blue", "calm",
                   dolls(n.who(pid, value=dec(usual), label="PUNTOS DE MEDIA")), "contando una historia que va a más, con emoción, como un aficionado que no se lo cree"),
            either([f"Pero anoche, contra los {nick(n.teams[r['rival']])}, {short} se levantó distinto.", f"Anoche jugaba contra los {nick(n.teams[r['rival']])}. Y {short}…"], "blue", "wink", dolls(n.who(pid, pose="shrug"))),
        ]  # fmt: skip
        if 12 <= quarter < r["pts"]:
            beats.append(beat(f"mete {quarter} en un solo cuarto.", "purple", "hopeful", {"kind": "count", "from": 0, "to": quarter, "label": "EN UN SOLO CUARTO"}))
        if r["fg3m"] >= 5:
            beats.append(beat(f"Clava {r['fg3m']} triples.", "green", "hopeful", {"kind": "rain", "n": r["fg3m"], "label": "TRIPLES"}))
        beats.append(beat(f"¡Y acaba con {r['pts']} puntos!", "red", "hopeful", {"kind": "count", "from": 0, "to": r["pts"], "label": "PUNTOS", "fx": "confetti"}))
        if best:
            beats.append(beat("Su mejor partido de la temporada.", "red", "shocked", dolls(n.who(pid, pose="cheer", value=r["pts"], label="PUNTOS"))))
        beats.append(_ask())
        return _guion(n, "explosion", "JUGADOR DE LA NOCHE", f"{name}, {r['pts']} puntos (suele meter {dec(usual)})",
                      f"De {whole(usual)} puntos por partido… a {r['pts']} en una noche 🔥 {name} se salió. ¿Noche loca o el principio de algo? 🏀 {tags(name, nick(n.teams[r['team']]))}", beats, [pid], set="court", cut="zoom", wear="band", tempo=1.15)  # fmt: skip
    return None


def back(n: Night) -> dict | None:
    """Vuelve después de perderse partidos y lo hace bien. Solo se dice que no jugaba: el motivo no lo sabemos seguro."""
    for r in n.fresh(n.rows):
        logs = n.logs[r["pid"]]
        before = logs[1:] or n.past.get(r["pid"], [])
        if len(before) < 5 or before[0]["team"] != r["team"] or mean(before) < 12 or r["pts"] < max(14, 0.85 * mean(before)):
            continue
        since = max(before[0]["game"].start_time, datetime(n.season.year, 10, 1))
        missed = sum(r["team"] in (g.home_team_id, g.away_team_id) and since < g.start_time < r["game"].start_time for g in n.games)
        if missed < 5:
            continue
        pid, name, short = r["pid"], n.name(r["pid"]), n.short(r["pid"])
        beats = [
            either([f"{missed} partidos. {missed} partidos sin ver a {name}.", f"A {name} no lo veíamos desde hace {missed} partidos."], "navy", "worried", dolls(n.who(pid, pose="sad", out=True, value=missed, label="PARTIDOS FUERA")),
                   "con emoción contenida, como quien cuenta una vuelta muy esperada"),
            either(["Y anoche, por fin, volvió.", "Anoche se acabó la espera."], "blue", "hopeful", dolls(n.who(pid, pose="stand"))),
            beat(f"En {r['min']} minutos en pista…", "blue", "calm", {"kind": "count", "from": 0, "to": r["min"], "label": "MINUTOS"}),
            beat(f"¡{qty(r['pts'], 'pts')}!", "green", "hopeful", {"kind": "count", "from": 0, "to": r["pts"], "label": "PUNTOS", "fx": "confetti"}),
            beat(f"Antes de parar metía unos {whole(mean(before[:20]))}. O sea, que no se le ha olvidado.", "blue", "wink", dolls(n.who(pid, pose="cheer", value=r["pts"], label="PUNTOS"))),
            beat(f"Y {'encima ganaron' if r['won'] else 'eso que perdieron'}.", "red" if not r["won"] else "green", "hopeful", _final(n, r)),
            shout([(f"Bienvenido de vuelta, {short}.", ["BIENVENIDO", f"{short.upper()}"]), ("¿Lo echabas de menos?", ["¿LO ECHABAS", "DE MENOS?"])], "navy", "wink"),
        ]  # fmt: skip
        return _guion(n, "vuelve", "HA VUELTO", f"{name}, {missed} partidos fuera y {r['pts']} puntos", f"{missed} partidos después… {name} ha vuelto, y con {r['pts']} puntos 🙌 ¿Lo echabas de menos? 🏀 {tags(name, nick(n.teams[r['team']]))}", beats, [pid],
                      set="court", cut="iris", wear="band", tempo=1.0)  # fmt: skip
    return None


def _final(n: Night, r: dict) -> dict:
    win, lose, a, b = _sides(n, r["game"])
    return {"kind": "score", "rows": [[nick(win).upper(), a], [nick(lose).upper(), b]], "note": "FINAL"}


def sidekick(n: Night) -> dict | None:
    """La estrella hizo lo de siempre; el que se salió fue su compañero."""
    for star in n.rows:
        if mean(n.logs[star["pid"]]) < 24 or star["pts"] < 20:
            continue
        for r in n.fresh(n.rows):
            usual = mean(n.logs[r["pid"]][1:])
            if r["game"].id != star["game"].id or r["team"] != star["team"] or r["pid"] == star["pid"] or r["pts"] < max(24, 1.4 * usual) or usual > 20 or len(n.logs[r["pid"]]) < 8:
                continue
            a, b, A, B = star["pid"], r["pid"], n.name(star["pid"]), n.name(r["pid"])
            beats = [
                either([f"Anoche todo el mundo miraba a {A}.", f"De {A} ya lo sabes todo."], "blue", "calm", dolls(n.who(a)), "como quien te cuenta un secreto, cercano y con chispa"),
                beat(f"Metió {star['pts']}. Vale, muy bien. Lo de siempre.", "blue", "wink", dolls(n.who(a, pose="shrug", value=star["pts"], label="PUNTOS"), still=True)),
                either(["Pero estabas mirando al que no era.", "Pero el partido lo tenía otro."], "navy", "worried", dolls(n.who(b, hidden=True), title="¿Y ESTE?")),
                beat(f"{B}. ¡{r['pts']} puntos!", "green", "hopeful", dolls(n.who(b, pose="cheer", value=r["pts"], label="PUNTOS"))),
                beat(f"Y suele meter unos {whole(usual)}.", "green", "shocked", {"kind": "count", "from": whole(usual), "to": r["pts"], "label": "DE SU MEDIA A ANOCHE"}),
                beat(f"Entre los dos, {star['pts'] + r['pts']}.", "red", "hopeful", dolls(n.who(a, pose="cheer", value=star["pts"]), n.who(b, pose="cheer", value=r["pts"]))),
                shout([("¿Quién fue el mejor para ti?", ["¿QUIÉN FUE", "EL MEJOR?"]), ("¿Se habla poco de él?", ["¿SE HABLA", "POCO DE ÉL?"])], "navy", "wink"),
            ]  # fmt: skip
            return _guion(n, "otro", "MIRABAS AL OTRO", f"{B} ({r['pts']}) junto a {A} ({star['pts']})", f"Todos mirando a {A}… y el que se salió fue {B}: {r['pts']} puntos 👀 ¿Se habla poco de él? 🏀 {tags(B, A, nick(n.teams[r['team']]))}", beats, [b, a],
                          set="rays", cut="push", wear="band", tempo=1.1)  # fmt: skip
    return None


def bench(n: Night) -> dict | None:
    """El suplente que más metió."""
    subs = {str(a["athlete"]["id"]) for g in n.last for t in n.summary(g).get("boxscore", {}).get("players", []) for a in t["statistics"][0]["athletes"] if not a.get("starter")}
    for r in sorted(n.fresh(n.rows), key=lambda r: -r["pts"]):
        if r["pts"] < 20:
            return None
        if str((n.player(r["pid"]).external_ids or {}).get("espn")) not in subs:
            continue
        pid, name, team = r["pid"], n.name(r["pid"]), nick(n.teams[r["team"]])
        beats = [
            either(["Anoche empezó el partido sentado.", "Cuando empezó el partido, este estaba en el banquillo."], "navy", "calm", dolls(n.who(pid, hidden=True), title="EN EL BANQUILLO"), "contando una historia que va a más, con intriga y emoción"),
            beat(f"Salió a jugar con los {team}. Jugó {r['min']} minutos.", "blue", "wink", {"kind": "count", "from": 0, "to": r["min"], "label": "MINUTOS"}),
            beat(f"¿Y cuántos metió? ¡{r['pts']}!", "green", "hopeful", {"kind": "count", "from": 0, "to": r["pts"], "label": "PUNTOS", "fx": "confetti"}),
            beat(f"Se llama {name}.", "green", "hopeful", dolls(n.who(pid, pose="cheer", value=r["pts"], label="PUNTOS"))),
            beat(f"{'Y su equipo ganó' if r['won'] else 'Y aun así, su equipo perdió'}.", "red", "hopeful" if r["won"] else "worried", _final(n, r)),
            shout([("¿Lo pondrías de titular?", ["¿LO PONDRÍAS", "DE TITULAR?"]), ("¿Tú lo sacarías desde el principio?", ["¿DESDE EL", "PRINCIPIO?"])], "navy", "wink"),
        ]  # fmt: skip
        return _guion(n, "suplente", "DESDE EL BANQUILLO", f"{name}, {r['pts']} puntos saliendo del banquillo", f"Empezó sentado… y acabó con {r['pts']} puntos en {r['min']} minutos 😳 {name}. ¿Lo pondrías de titular? 🏀 {tags(name, team)}", beats, [pid],
                      set="court", cut="slice", wear="band", tempo=1.1)  # fmt: skip
    return None


def cold(n: Night) -> dict | None:
    """Una estrella a la que no le entró nada. Sin burla."""
    for r in n.fresh(n.rows)[::-1]:
        usual = mean(n.logs[r["pid"]][1:])
        if usual < 21 or r["fga"] < 13 or r["fgm"] / r["fga"] > 0.3 or r["pts"] > 0.75 * usual:
            continue
        pid, name, miss = r["pid"], n.name(r["pid"]), r["fga"] - r["fgm"]
        beats = [
            shout([("Hasta los mejores tienen una noche así.", ["HASTA", "LOS MEJORES"]), ("Hay noches en las que no entra nada.", ["NO ENTRA", "NADA"])], "navy", "worried", "cercano, comprensivo, con un punto de humor"),
            beat(f"{name} tiró {r['fga']} veces anoche.", "blue", "calm", {"kind": "count", "from": 0, "to": r["fga"], "label": "TIROS"}),
            beat(f"Y de todos esos tiros, falló {miss}.", "red", "shocked", {"kind": "count", "from": 0, "to": miss, "label": "TIROS FALLADOS"}),
            beat(f"Él suele meter unos {whole(usual)} puntos. Anoche, {r['pts']}.", "navy", "worried", dolls(n.who(pid, pose="sad", value=r["pts"], label="PUNTOS"))),
            beat(f"{'Y aun así, ganaron' if r['won'] else 'Y su equipo lo notó'}.", "green" if r["won"] else "red", "hopeful" if r["won"] else "worried", _final(n, r)),
            beat("Pero ojo: una mala noche la tiene cualquiera.", "blue", "wink", dolls(n.who(pid, pose="shrug"))),
            shout([("¿Se desquita en el próximo?", ["¿SE DESQUITA", "EN EL PRÓXIMO?"]), ("¿Cuántos mete en el siguiente?", ["¿CUÁNTOS METE", "EN EL SIGUIENTE?"])], "navy", "wink"),
        ]  # fmt: skip
        return _guion(n, "olvidar", "UNA NOCHE PARA OLVIDAR", f"{name}, {r['fgm']} de {r['fga']} en tiros", f"{r['fgm']} de {r['fga']} en tiros. Hasta {name} tiene una noche así 😅 ¿Se desquita en el próximo? 🏀 {tags(name, nick(n.teams[r['team']]))}", beats, [pid],
                      set="dark", cut="iris", tempo=0.95)  # fmt: skip
    return None


def hot(n: Night) -> dict | None:
    """El que más ha subido en sus últimos 5 partidos."""
    found = []
    for pid in n.active(14):
        logs = n.logs[pid]
        now, before = mean(logs[:5]), mean(logs[5:])
        if now >= max(19, before + 5) and min(r["pts"] for r in logs[:5]) >= before * 1.15:
            found.append((now - before, pid, now, before))
    if not found:
        return None
    _, pid, now, before = max(found)
    logs, name, short = n.logs[pid], n.name(pid), n.short(pid)
    bars = lambda k, title: {"kind": "games", "title": title, "values": [r["pts"] for r in reversed(logs[:k])], "hot": True, "note": "PUNTOS EN CADA PARTIDO"}
    beats = [
        either([f"Apúntate este nombre. {name}.", f"Alguien tiene que parar a {name}."], "red", "hopeful", dolls(n.who(pid, pose="cheer"), title="EN RACHA"), "acelerado, como un aficionado que acaba de descubrir algo"),
        beat(f"Hasta hace cinco partidos metía unos {whole(before)} puntos.", "blue", "calm", dolls(n.who(pid, value=dec(before), label="PUNTOS ANTES"))),
        beat(f"¿Los últimos cinco? {', '.join(str(r['pts']) for r in reversed(logs[1:5]))}…", "purple", "hopeful", bars(5, "SUS ÚLTIMOS 5")),
        beat(f"y {logs[0]['pts']} en el último.", "purple", "shocked", {"kind": "count", "from": 0, "to": logs[0]["pts"], "label": "PUNTOS EN EL ÚLTIMO"}),
        beat(f"O sea, {whole(now)} de media. {short} está que se sale.", "green", "hopeful", dolls(n.who(pid, pose="cheer", value=dec(now), label="PUNTOS AHORA"))),
        shout([("¿Cuánto le dura la racha?", ["¿CUÁNTO", "LE DURA?"]), ("¿Racha, o es que es así de bueno?", ["¿RACHA,", "O ES ASÍ?"])], "navy", "wink"),
    ]  # fmt: skip
    return _guion(n, "racha", "JUGADOR EN RACHA", f"{name}, de {dec(before)} a {dec(now)} puntos en los últimos 5", f"{name} metía {whole(before)}. En los últimos 5 partidos va por {whole(now)} 🔥 ¿Cuánto le dura? 🏀 {tags(name, nick(n.teams[logs[0]['team']]))}", beats, [pid],
                  set="rays", cut="zoom", wear="band", tempo=1.2)  # fmt: skip


def _year_change(n: Night, sign: int) -> tuple | None:
    found = []
    for pid in n.active(15):
        old, new = mean(n.past.get(pid, [])), mean(n.logs[pid])
        if len(n.past.get(pid, [])) >= 30 and sign * (new - old) >= 5 and max(old, new) >= 16:
            found.append((sign * (new - old), pid, old, new))
    return max(found)[1:] if found else None


def leap(n: Night) -> dict | None:
    """La revelación: el que más ha mejorado respecto al año pasado."""
    if not (found := _year_change(n, 1)):
        return None
    pid, old, new = found
    name, short, team = n.name(pid), n.short(pid), nick(n.teams[n.logs[pid][0]["team"]])
    a, b = {"title": "AÑO PASADO"}, {"title": "ESTE AÑO"}
    split = lambda on, left=None, right=None: {"kind": "split", "who": n.who(pid), "left": a | ({"value": left} if left else {}), "right": b | ({"value": right} if right else {}), "on": on, "note": "PUNTOS POR PARTIDO"}
    more = whole(mean(n.logs[pid], "min") - mean(n.past[pid], "min"))
    beats = [
        either(["¿Quién es este, y qué ha hecho con el del año pasado?", "El mismo jugador. Un año después."], "navy", "wink", split(["left", "right"]), "sorprendido y divertido, como si se lo contara a un amigo"),
        beat(f"El año pasado, {name} metía unos {whole(old)} puntos.", "navy", "calm", split(["left"], dec(old))),
        beat(f"¿Este año? ¡{whole(new)}!", "navy", "hopeful", split(["left", "right"], dec(old), dec(new))),
        *([beat(f"Juega {more} minutos más por partido. Y vaya si los aprovecha.", "blue", "hopeful", {"kind": "count", "from": 0, "to": more, "label": "MINUTOS MÁS"})] if more >= 4 else []),
        beat(f"Los {team} tienen a un jugador nuevo, y es el mismo.", "green", "hopeful", dolls(n.who(pid, pose="cheer", value=f"+{dec(new - old)}", label="PUNTOS"))),
        shout([("¿Es la revelación del año?", ["¿LA REVELACIÓN", "DEL AÑO?"]), (f"¿Tú te esperabas a este {short}?", ["¿TÚ TE LO", "ESPERABAS?"])], "blue", "wink"),
    ]  # fmt: skip
    return _guion(n, "revelacion", "LA REVELACIÓN", f"{name}, de {dec(old)} a {dec(new)} puntos", f"De {whole(old)} puntos por partido a {whole(new)} en un año 📈 {name}. ¿Es la revelación de la temporada? 🏀 {tags(name, team)}", beats, [pid], cut="slice", tempo=1.1)  # fmt: skip


def drop(n: Night) -> dict | None:
    """El que más ha bajado. Con datos y sin burla."""
    if not (found := _year_change(n, -1)):
        return None
    pid, old, new = found
    name, team = n.name(pid), nick(n.teams[n.logs[pid][0]["team"]])
    a, b = {"title": "ESTE AÑO"}, {"title": "AÑO PASADO"}
    split = lambda on, left=None, right=None: {"kind": "split", "who": n.who(pid), "left": a | ({"value": left} if left else {}), "right": b | ({"value": right} if right else {}), "on": on, "note": "PUNTOS POR PARTIDO"}
    less = whole(mean(n.past[pid], "min") - mean(n.logs[pid], "min"))
    beats = [
        either([f"¿Qué le está pasando a {name}?", f"Hay que hablar de {name}."], "navy", "worried", split(["left", "right"]), "serio pero cercano, con curiosidad, sin reírse de nadie"),
        beat(f"El año pasado metía unos {whole(old)} puntos por partido.", "navy", "calm", split(["right"], None, dec(old))),
        beat(f"Este año, {whole(new)}.", "navy", "worried", split(["left", "right"], dec(new), dec(old))),
        *([beat(f"Ojo, que también juega {less} minutos menos.", "blue", "calm", {"kind": "count", "from": 0, "to": less, "label": "MINUTOS MENOS"})] if less >= 3 else
          [beat("Y juega casi los mismos minutos.", "blue", "worried", dolls(n.who(pid, pose="shrug")))]),
        beat("Queda mucha temporada. Y calidad le sobra.", "green", "hopeful", dolls(n.who(pid, value=dec(new), label="PUNTOS"))),
        shout([("¿Lo arregla, o no?", ["¿LO ARREGLA,", "O NO?"]), ("¿Tú a qué crees que se debe?", ["¿A QUÉ", "SE DEBE?"])], "navy", "wink"),
    ]  # fmt: skip
    return _guion(n, "bajon", "¿QUÉ LE PASA?", f"{name}, de {dec(old)} a {dec(new)} puntos", f"{name}: {whole(old)} puntos el año pasado, {whole(new)} este año 🤔 ¿Lo arregla? Te leo 👇 🏀 {tags(name, team)}", beats, [pid], cut="slice", tempo=0.95)  # fmt: skip


def home_away(n: Night) -> dict | None:
    """Dos jugadores en uno: en casa y fuera."""
    found = []
    for pid in n.active(16):
        home, away = ([r for r in n.logs[pid] if r["home"] is h] for h in (True, False))
        gap = mean(home) - mean(away)
        if min(len(home), len(away)) >= 7 and abs(gap) >= 5 and max(mean(home), mean(away)) >= 17:
            found.append((abs(gap), pid, home, away))
    if not found:
        return None
    _, pid, home, away = max(found, key=lambda f: f[0])
    name, better = n.name(pid), mean(home) > mean(away)
    (low, low_at), (high, high_at) = ((away, "fuera"), (home, "en casa")) if better else ((home, "en casa"), (away, "fuera"))
    split = lambda on, v1=None, v2=None: {"kind": "split", "who": n.who(pid), "left": {"title": low_at.upper()} | ({"value": v1} if v1 else {}), "right": {"title": high_at.upper()} | ({"value": v2} if v2 else {}), "on": on, "note": "PUNTOS POR PARTIDO"}
    over = sum(r["pts"] >= 20 for r in high)
    beats = [
        either(["Este jugador es dos personas distintas.", "Aquí hay dos jugadores con la misma camiseta."], "navy", "wink", split(["left", "right"]), "cercano y con chispa, como si se lo contara a un amigo"),
        beat(f"Cuando juega {high_at}, {name} mete unos {whole(mean(high))}.", "navy", "hopeful", split(["right"], None, dec(mean(high)))),
        beat(f"¿Y {low_at}? Se queda en {whole(mean(low))}.", "navy", "worried", split(["left", "right"], dec(mean(low)), dec(mean(high)))),
        beat(f"Estos son sus últimos partidos {high_at}.", "green", "hopeful", {"kind": "games", "title": high_at.upper(), "values": [r["pts"] for r in reversed(high[:8])], "note": f"PUNTOS · 20 O MÁS EN {over} DE {len(high)}"}),
        beat(f"Y estos, {low_at}.", "red", "worried", {"kind": "games", "title": low_at.upper(), "values": [r["pts"] for r in reversed(low[:8])], "note": f"PUNTOS · 20 O MÁS EN {sum(r['pts'] >= 20 for r in low)} DE {len(low)}"}),
        shout([("¿El público, la cama, el viaje? ¿Tú qué crees?", ["¿POR QUÉ", "LE PASA?"]), ("¿A qué crees que se debe?", ["¿A QUÉ", "SE DEBE?"])], "navy", "wink"),
    ]  # fmt: skip
    return _guion(n, "casa-fuera", "EN CASA Y FUERA", f"{name}, {dec(mean(high))} {high_at} y {dec(mean(low))} {low_at}", f"{name}: {whole(mean(high))} puntos {high_at}, {whole(mean(low))} {low_at} 👀 ¿A qué se debe? 🏀 {tags(name, nick(n.teams[n.logs[pid][0]['team']]))}", beats, [pid], cut="slice", tempo=1.0)  # fmt: skip


# ——— Un dato o un juego ———

DETECTIVE = "en voz baja, misterioso, como un detective que cuenta un caso"


def carbon(n: Night) -> dict | None:
    """Dos partidos seguidos con las mismas cifras, contado como un caso de detective."""
    for pid in sorted((p for p in n.active(5) if n.logs[p][0]["night"] >= n.day - timedelta(days=2)), key=lambda p: -n.logs[p][0]["pts"]):
        new, old = n.logs[pid][:2]
        same = [k for k in ("pts", "reb", "ast") if new[k] == old[k]]
        if new["pts"] < 15 or "pts" not in same or len(same) < 2 or new[same[1]] < 4 or (new["night"] - old["night"]).days > 6:
            continue
        a, b = same[:2]
        name, short = n.name(pid), n.short(pid)
        rows = lambda *v: [[UNITS[a][1].upper(), v[0]], [UNITS[b][1].upper(), v[1]]]
        cards = lambda *vs: [{"day": DAYS[r["night"].weekday()].upper(), "rows": rows(*v)} for r, v in zip((old, new), vs)]
        x, y = new[a], new[b]
        beats = [
            shout([("Aquí pasa algo muy raro. Mira esto.", ["AQUÍ PASA", "ALGO RARO"]), ("Tengo un caso para ti. Mira esto.", ["TENGO", "UN CASO"])], "navy", "worried", DETECTIVE),
            beat(f"{DAYS[old['night'].weekday()].capitalize()}. {name}, contra los {nick(n.teams[old['rival']])}.", "navy", "calm", {"kind": "board", "cards": cards((None, None))}),
            beat(f"Mete {qty(x, a)}.", "navy", "calm", {"kind": "board", "fresh": 0, "cards": cards((x, None))}),
            beat(f"{'Coge' if b == 'reb' else 'Da'} {qty(y, b)}.", "navy", "calm", {"kind": "board", "fresh": 1, "cards": cards((x, y))}),
            beat(f"{DAYS[new['night'].weekday()].capitalize()}. Otro partido{'' if old['rival'] == new['rival'] else ', otro rival'}.", "navy", "calm", {"kind": "board", "cards": cards((x, y), (None, None))}),
            beat(f"{x} {UNITS[a][1]}.", "navy", "worried", {"kind": "board", "fresh": 0, "cards": cards((x, y), (x, None))}),
            beat(f"Y… {qty(y, b)}.", "navy", "worried", {"kind": "board", "fresh": 1, "cards": cards((x, y), (x, y))}),
            either(["Exactamente lo mismo. Dos partidos seguidos.", "Calcado. Punto por punto."], "navy", "worried", {"kind": "board", "link": True, "cards": cards((x, y), (x, y))}),
            *([beat("Y espera, que las asistencias también son las mismas.", "navy", "shocked", dolls(n.who(pid, value=new["ast"], label="ASISTENCIAS")))] if len(same) == 3 and new["ast"] > 1 else []),
            shout([("Yo no creo en las casualidades. ¿Y tú?", ["¿CASUALIDAD?", "NO ME LO CREO"]), ("¿Casualidad, o copia y pega?", ["¿CASUALIDAD", "O COPIA Y PEGA?"])], "navy", "wink"),
        ]  # fmt: skip
        return _guion(n, "calcado", "DATO CURIOSO", f"{name} repite {qty(x, a)} y {qty(y, b)}", f"{qty(x, a)} y {qty(y, b)}… dos partidos seguidos 👀 ¿{short} tiene el copia y pega? 🏀 {tags(name, nick(n.teams[new['team']]), 'datoscuriosos')}", beats, [pid],
                      set="dark", cut="iris", wear="hat", tempo=0.85)  # fmt: skip
    return None


def always(n: Night) -> dict | None:
    """Cuando él llega a tanto, su equipo no pierde (o no gana) nunca."""
    found = []
    for pid in n.active(12):
        logs = n.logs[pid]
        rate = sum(r["won"] for r in logs) / len(logs)
        for key, marks in (("pts", (30, 25, 20)), ("ast", (10, 8)), ("reb", (12, 10))):
            for mark in marks:
                cases = [r["won"] for r in logs if r[key] >= mark]
                if len(cases) >= 5 and len(cases) < len(logs) - 3 and len(set(cases)) == 1 and mean(logs) >= 12:
                    odds = rate if cases[0] else 1 - rate
                    found.append((len(cases) * (1 - odds), pid, key, mark, len(cases), cases[0]))
    if not found:
        return None
    _, pid, key, mark, k, won = max(found)
    name, team, verb = n.name(pid), nick(n.teams[n.logs[pid][0]["team"]]), {"pts": "mete", "ast": "da", "reb": "coge"}[key]
    did = {"pts": "ha metido", "ast": "ha dado", "reb": "ha cogido"}[key]
    what = f"{mark} {UNITS[key][1]} o más"
    beats = [
        shout([("He encontrado una cosa, y no se la he contado a nadie.", ["HE ENCONTRADO", "UNA COSA"]), ("Este dato parece mentira.", ["PARECE", "MENTIRA"])], "navy", "worried", DETECTIVE),
        beat(f"Fíjate en {name}.", "navy", "calm", dolls(n.who(pid), title="EL SOSPECHOSO")),
        beat(f"Este año {did} {what} en {k} partidos.", "navy", "calm", {"kind": "count", "from": 0, "to": k, "label": f"CON {what.upper()}"}),
        beat(f"¿Sabes cuántos han {'perdido' if won else 'ganado'} los {team}?", "navy", "wink", dolls(n.who(pid, hidden=True), title="¿CUÁNTOS?")),
        beat(f"Cero. {'Los han ganado' if won else 'Los han perdido'} todos.", "green" if won else "red", "shocked", {"kind": "score", "rows": [["GANADOS", k if won else 0], ["PERDIDOS", 0 if won else k]], "note": f"CUANDO {verb.upper()} {what.upper()}"}),
        beat(f"Así que ya sabes. Si {name} {verb} {mark}…", "navy", "wink", dolls(n.who(pid, pose="cheer" if won else "shrug", value=f"{k} DE {k}", label="GANADOS" if won else "PERDIDOS"))),
        shout([("¿Casualidad? No me lo creo.", ["¿CASUALIDAD?", "NO ME LO CREO"]), ("¿Tú te lo crees?", ["¿TÚ TE", "LO CREES?"])], "navy", "wink"),
    ]  # fmt: skip
    return _guion(n, "siempre", "DATO CURIOSO", f"con {what} de {name}, {k} de {k} {'ganados' if won else 'perdidos'}", f"Cuando {name} {verb} {what}, los {team} {'no pierden' if won else 'no ganan'} nunca: {k} de {k} 👀 ¿Casualidad? 🏀 {tags(name, team, 'datoscuriosos')}", beats, [pid],
                  set="dark", cut="iris", wear="hat", tempo=0.85)  # fmt: skip


# dónde nació, para las pistas (ESPN lo da en inglés); los de Estados Unidos no lo llevan: no ayuda nada
COUNTRIES = {"France": "Francia", "Canada": "Canadá", "Australia": "Australia", "Germany": "Alemania", "Spain": "España", "Nigeria": "Nigeria", "Senegal": "Senegal", "England": "Inglaterra",
             "Bahamas": "Bahamas", "Bosnia & Herzegovina": "Bosnia", "Switzerland": "Suiza", "Cameroon": "Camerún", "Russia": "Rusia", "Serbia": "Serbia", "Dominican Republic": "República Dominicana",
             "Netherlands": "Países Bajos", "Georgia": "Georgia", "Italy": "Italia", "Lithuania": "Lituania", "Belgium": "Bélgica", "Israel": "Israel", "Portugal": "Portugal", "Croatia": "Croacia",
             "Japan": "Japón", "Latvia": "Letonia", "Brazil": "Brasil", "Türkiye": "Turquía", "Slovenia": "Eslovenia", "Mexico": "México", "Greece": "Grecia", "Finland": "Finlandia", "Ukraine": "Ucrania"}  # fmt: skip
EAST = {"ATL", "BOS", "BKN", "CHA", "CHI", "CLE", "DET", "IND", "MIA", "MIL", "NYK", "ORL", "PHI", "TOR", "WAS"}


def _quiz(clues: list[tuple[str, list[str]]]) -> list[dict]:
    """Las pistas, de la más difícil a la más fácil. Nada de «anoche»: el vídeo tiene que servir también dentro de un mes."""
    order = ("Primera pista.", "Segunda.", "Tercera.", "Cuarta.", "Y la última.")
    return [beat(f"{order[i]} {text}", "orange" if i == len(clues) - 1 else "blue", ("calm", "hopeful", "calm", "hopeful", "wink")[i], {"kind": "clue", "n": i + 1, "total": len(clues), "lines": lines}, fixed=True)
            for i, (text, lines) in enumerate(clues)]  # fmt: skip


def _tall(card: dict) -> str:
    cm = whole(card["height"] * 2.54)
    return f"{cm // 100} metro{'s' * (cm >= 200)}" + (f" y {cm % 100}" + " centímetros" * (cm % 100 < 10) if cm % 100 else " justos")


LEADS = {"pts": "más puntos meten", "reb": "más rebotes cogen", "ast": "más asistencias dan", "fg3m": "más triples meten", "blk": "más tapones ponen", "stl": "más balones roban"}


def _clues(n: Night, pid: int) -> list[tuple[str, list[str]]]:
    """Cinco pistas a su medida, de la que menos delata a la que más. Delata más lo que comparten menos jugadores de la liga:
    Eslovenia o el 77 dicen Luka antes que los Lakers. Los números de la estadística casi nadie se los sabe: van delante."""
    info, logs, league = n.card(pid), n.logs[pid], n.league
    same = lambda f: sum(f(c) == f(info) for c in league)
    pts, reb, ast, best = mean(logs), mean(logs, "reb"), mean(logs, "ast"), max(r["pts"] for r in logs)
    cm, year, num, years = whole(info["height"] * 2.54), info["dateOfBirth"][:4], info["jersey"], (info.get("experience") or {}).get("years")
    born = lambda c: (c.get("birthPlace") or {}).get("country")
    height = [f"{cm // 100},{cm % 100:02}", "DE ALTURA"]
    pool = [(60, f"Nací en {year}.", ["NACÍ EN", year]), (50, f"Esta temporada meto unos {whole(pts)} puntos por partido.", [f"{dec(pts)} PUNTOS", "POR PARTIDO"]),
            (45, f"Mi mejor partido de la temporada: {best} puntos.", [f"{best} PUNTOS", "MI MEJOR PARTIDO"])]  # fmt: skip
    if min(reb, ast) >= 3:
        pool.append((55, f"Cojo unos {whole(reb)} rebotes y doy unas {whole(ast)} asistencias por partido.", [f"{whole(reb)} REBOTES", f"{whole(ast)} ASISTENCIAS"]))
    if years and years >= 15:
        pool.append((3 + same(lambda c: (c.get("experience") or {}).get("years")), f"Esta es mi temporada número {years} en la NBA.", [f"{years} TEMPORADAS", "EN LA NBA"]))
    if (info.get("college") or {}).get("name"):
        college = info["college"]["name"]
        pool.append((35, f"Fui a la universidad de {college}.", ["UNIVERSIDAD:", college.upper()]))
    regular = [p for p in n.logs if len(n.logs[p]) >= 0.7 * max(map(len, n.logs.values()))]
    dice = random.Random(f"{n.day}{pid}")
    if lead := [what for key, what in LEADS.items() if pid in sorted(regular, key=lambda p: -mean(n.logs[p], key))[:5]]:
        what = dice.choice(lead)
        pool.append((28, f"Soy de los que {what} de toda la liga.", ["DE LOS QUE", what.upper()]))
    rare = same(lambda c: whole(c["height"] * 2.54) if c.get("height") else 0)
    pool.append((3 + rare if cm >= 216 and rare <= 5 else 58, f"Mido {_tall(info)}.", height))
    sure = [(min(40, 6 * (number := same(lambda c: c.get("jersey"))) // 5), f"Llevo el número {num}{', que casi nadie lleva' if number <= 6 else ''}.", ["LLEVO EL", num])]
    if country := COUNTRIES.get(born(info)):
        few = same(born)
        sure.append((6 + few, f"{'Soy de los poquísimos de la NBA que nacieron' if few <= 3 else 'Nací'} en {country}.", ["NACÍ EN", country.upper()]))
        pool.append((90, "No nací en Estados Unidos.", ["NO NACÍ EN", "ESTADOS UNIDOS"]))
    giveaway = [c for c in pool if c[0] <= 9]
    pool = [c for c in pool if c not in giveaway]
    sure += giveaway
    if min([*giveaway, *sure[1:]], default=(99,))[0] > 9:  # si ya hay algo que solo puede ser él, el equipo sobra
        team = nick(n.teams[logs[0]["team"]])
        sure.append((1, f"Juego en los {team}.", ["JUEGO EN LOS", team.upper()]))
    sure = sorted(sure)[:4]
    return [c[1:] for c in sorted(sure + dice.sample(pool, 5 - len(sure)), reverse=True)]


def who_am_i(n: Night) -> dict | None:
    """Cinco pistas y un muñeco en sombra."""
    stars = sorted((p for p in n.active(8) if mean(n.logs[p]) >= 22), key=lambda p: -mean(n.logs[p]))
    for i in range(len(stars)):  # cada vez uno, no siempre el que más mete
        pid = stars[(n.day.toordinal() + i) % len(stars)]
        info = n.card(pid)
        if info.get("jersey") and info.get("height") and info.get("dateOfBirth"):
            break
    else:
        return None
    name, pts = n.name(pid), mean(n.logs[pid])
    hidden = n.who(pid, hidden=True)
    beats = [
        either(["¿Quién soy? Cinco pistas. A ver si lo sacas antes de la última.", "Adivina el jugador. Cinco pistas, y cada una es más fácil."], "purple", "wink", dolls(hidden, title="¿QUIÉN SOY?"),
               "presentador de concurso, alegre y con mucha energía"),
        *_quiz(_clues(n, pid)),
        beat("¿Lo tienes? Tres… dos… uno…", "purple", "wink", dolls(hidden, title="3… 2… 1…", still=True), fixed=True),
        beat(f"¡{name}! ¿Lo tenías?", "green", "hopeful", dolls(n.who(pid, pose="cheer", value=dec(pts), label="PUNTOS DE MEDIA"), title=f"¡{name.upper()}!"), fixed=True),
        shout([("¿Con qué pista lo has sacado? Dímelo en los comentarios.", ["¿CON QUÉ PISTA", "LO HAS SACADO?"]), ("¿Lo has sacado antes de la última? Sé sincero.", ["¿ANTES DE", "LA ÚLTIMA?"])], "purple", "wink"),
    ]  # fmt: skip
    return _guion(n, "quien-soy", "¿QUIÉN SOY?", name, "¿Adivinas el jugador? 🤔 Cinco pistas, de difícil a fácil. Dime con cuál lo has sacado 👇 #NBA #adivinaeljugador #quiz #baloncesto", beats, [pid], set="quiz", cut="push", wear="bow", tempo=1.2)  # fmt: skip


def more_or_less(n: Night) -> dict | None:
    """Quién metió más anoche, la estrella o el que nadie espera: dos rondas."""
    rounds, seen = [], set()
    for star in sorted(n.fresh(n.rows), key=lambda r: -mean(n.logs[r["pid"]])):
        if mean(n.logs[star["pid"]]) < 21 or star["pid"] in seen:
            continue
        other = next((r for r in n.fresh(n.rows) if r["pid"] not in seen and mean(n.logs[r["pid"]][1:]) <= 16 and 3 <= r["pts"] - star["pts"] <= 14 and star["pts"] >= 10), None)
        if other:
            rounds.append((star, other))
            seen |= {star["pid"], other["pid"]}
        if len(rounds) == 2:
            break
    if len(rounds) < 2:
        return None
    beats = [shout([("¿Quién metió más puntos anoche? Dos rondas. A ver si aciertas.", ["¿QUIÉN METIÓ", "MÁS ANOCHE?"]), ("Te enseño a dos jugadores. Tú me dices quién metió más anoche.", ["¿QUIÉN METIÓ", "MÁS?"])],
                   "purple", "wink", "presentador de concurso, alegre y con mucha energía")]  # fmt: skip
    for i, ((star, other), bg) in enumerate(zip(rounds, ("blue", "orange"))):
        pair = (star, other) if i == 0 else (other, star)
        A, B = (n.name(r["pid"]) for r in pair)
        beats.append(beat(f"{'Ronda uno' if i == 0 else 'Ronda dos'}. ¿{A} o {B}?", bg, "wink", dolls(*(n.who(r["pid"]) for r in pair), title=f"RONDA {i + 1}")))
        beats.append(beat("Tres… dos… uno…", bg, "wink", dolls(*(n.who(r["pid"], pose="shrug") for r in pair), title="3… 2… 1…", still=True), fixed=True))
        beats.append(beat(f"¡{n.name(other['pid'])}! {other['pts']} a {star['pts']}.", "green", "shocked", dolls(*(n.who(r["pid"], pose="cheer" if r is other else "shrug", value=r["pts"]) for r in pair), still=True)))
    beats.append(shout([("¿Cuántas has acertado? Sin mentir.", ["¿CUÁNTAS", "HAS ACERTADO?"]), ("Si has sacado las dos, ya puedes presumir.", ["¿HAS SACADO", "LAS DOS?"])], "purple", "wink"))
    ids = [r["pid"] for pair in rounds for r in pair[::-1]]
    return _guion(n, "mas-o-menos", "¿QUIÉN METIÓ MÁS?", " · ".join(f"{n.name(o['pid'])} ({o['pts']}) o {n.name(st['pid'])} ({st['pts']})" for st, o in rounds), f"¿Quién metió más anoche? 🤔 Dos rondas, y las dos tienen trampa. ¿Cuántas has acertado? 👇 {tags('quiz', *(n.name(i) for i in ids[:2]))}", beats, ids,
                  set="quiz", cut="push", wear="bow", tempo=1.2)  # fmt: skip


def a_or_b(n: Night) -> dict | None:
    """Los mismos números y fama muy distinta, sin decir quién es quién hasta el final."""
    avg = {p: tuple(mean(n.logs[p], k) for k in ("pts", "reb", "ast")) for p in n.active(14)}
    fame = {p: mean(n.past.get(p, [])) for p in avg}
    found = []
    for star in (p for p in avg if fame[p] >= 23 and avg[p][0] >= 18):
        for other in (p for p in avg if 0 < fame[p] <= 17):
            gaps = [abs(x - y) for x, y in zip(avg[star], avg[other])]
            if gaps[0] <= 2 and gaps[1] <= 2.5 and gaps[2] <= 2.5:
                found.append((avg[other][0] - sum(gaps), star, other))
    if not found:
        return None
    _, star, other = max(found)
    line = lambda p: "-".join(str(whole(x)) for x in avg[p])
    said = lambda p: "{} puntos, {} y {}".format(whole(avg[p][0]), qty(whole(avg[p][1]), "reb"), qty(whole(avg[p][2]), "ast"))
    a, b = n.who(other, hidden=True, value=line(other), label="JUGADOR A"), n.who(star, hidden=True, value=line(star), label="JUGADOR B")
    beats = [
        shout([("Dos jugadores. Sin nombres. Solo los números.", ["SIN NOMBRES.", "SOLO NÚMEROS"]), ("¿Con cuál te quedas? Pero sin saber quién es.", ["¿CON CUÁL", "TE QUEDAS?"])], "purple", "wink", "presentador de concurso, con intriga y buen rollo"),
        beat(f"Jugador A. {said(other)} por partido.", "blue", "calm", dolls(a, title="JUGADOR A")),
        beat(f"Jugador B. {said(star)}.", "orange", "calm", dolls(b, title="JUGADOR B")),
        beat("¿Con cuál te quedas? Piénsatelo.", "purple", "wink", dolls(a, b)),
        beat(f"El B es {n.name(star)}.", "orange", "hopeful", dolls(n.who(star, pose="cheer", value=line(star), label="JUGADOR B"))),
        beat(f"¿Y el A? ¡{n.name(other)}!", "green", "shocked", dolls(n.who(other, pose="cheer", value=line(other), label="JUGADOR A"))),
        beat(f"El año pasado metía {whole(fame[other])}. Este año, como una estrella.", "green", "hopeful", {"kind": "count", "from": whole(fame[other]), "to": whole(avg[other][0]), "label": "PUNTOS POR PARTIDO"}),
        shout([("¿Cuál habías elegido? Sé sincero.", ["¿CUÁL HABÍAS", "ELEGIDO?"]), ("¿Cambias de opinión?", ["¿CAMBIAS", "DE OPINIÓN?"])], "purple", "wink"),
    ]  # fmt: skip
    return _guion(n, "a-o-b", "¿JUGADOR A O B?", f"{n.name(other)} y {n.name(star)}", f"Jugador A: {said(other)}. Jugador B: {said(star)}. ¿Con cuál te quedas? 👀 Mira quiénes son. 🏀 {tags(n.name(other), n.name(star), 'quiz')}", beats, [other, star],
                  set="quiz", cut="push", wear="bow", tempo=1.1)  # fmt: skip


PODIUM = [("fg3m", "triples", "¿Quién mete más triples en la NBA?", "shoot"), ("blk", "tapones", "¿Quién pone más tapones en la NBA?", "cheer"), ("stl", "robos", "¿Quién roba más balones en la NBA?", "cheer"),
          ("ast", "asistencias", "¿Quién da más asistencias en la NBA?", "cheer"), ("reb", "rebotes", "¿Quién coge más rebotes en la NBA?", "cheer"), ("tov", "balones perdidos", "¿Quién pierde más balones en la NBA?", "shrug")]  # fmt: skip


def podium(n: Night) -> dict | None:
    """Los tres primeros de una estadística; cada semana, otra."""
    week, most = n.day.isocalendar().week, max((len(v) for v in n.logs.values()), default=0)
    regular = [p for p in n.logs if len(n.logs[p]) >= 0.7 * most]
    for i in range(len(PODIUM)):
        key, word, question, pose = PODIUM[(week + i) % len(PODIUM)]
        best = sorted(regular, key=lambda p: -mean(n.logs[p], key))[:3]
        val = {p: dec(mean(n.logs[p], key)) for p in best}
        if most >= 10 and len(set(val.values())) == 3:  # con dos iguales en pantalla, el orden no se entiende
            break
    else:
        return None
    label = f"{UNITS[key][1].upper()}"
    beats = [shout([(question, [*_halves(question.upper())])], "purple", "wink", "presentador de concurso, alegre y con ritmo")]
    for p, place, title, bg in zip(reversed(best), ("Tercero,", "Segundo,", "¿Y el primero?"), ("TERCERO", "SEGUNDO", "PRIMERO"), ("blue", "orange", "green")):
        beats.append(beat(f"{place} {n.name(p)}{f', con unos {whole(mean(n.logs[p], key))} por partido' if title == 'PRIMERO' else ''}.", bg, "hopeful", dolls(n.who(p, pose=pose, value=val[p], label=label), title=title)))
    beats.append(beat("Ahí tienes el podio.", "purple", "hopeful", dolls(*(n.who(best[i], pose=pose, value=val[best[i]]) for i in (1, 0, 2)))))
    beats.append(shout([("¿Te falta alguien?", ["¿TE FALTA", "ALGUIEN?"]), ("¿Cuántos habías acertado?", ["¿CUÁNTOS", "HABÍAS ACERTADO?"])], "purple", "wink"))
    names = [n.name(p) for p in best]
    return _guion(n, "podio", "EL PODIO", f"{word}: {', '.join(names)}", f"{question} 🏆 El primero es {names[0]}. ¿Cuántos habías acertado? 🏀 {tags(*names)}", beats, best, set="quiz", cut="zoom", wear="bow", tempo=1.15)  # fmt: skip


def _halves(text: str) -> list[str]:
    """La frase en dos líneas parecidas de largas."""
    words = text.split()
    cut = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(" ".join(words[i:]))))
    return [" ".join(words[:cut]), " ".join(words[cut:])]


def team_streak(n: Night) -> dict | None:
    """Un equipo que no pierde, o que no gana."""
    runs = {t: n.streak(t) for t in n.teams}
    team = max(runs, key=lambda t: abs(runs[t]) - (runs[t] < 0) * 1.5, default=None)
    if team is None or (run := runs[team]) > -7 and run < 6:
        return None
    k, T, won = abs(run), nick(n.teams[team]), run > 0
    games = [g for g in n.games if team in (g.home_team_id, g.away_team_id)]
    gap = [abs(g.home_score - g.away_score) for g in games[:k]]
    mine = [p for p in n.logs if n.logs[p][0]["team"] == team and len(n.logs[p]) >= 5]
    best = max(mine, key=lambda p: mean(n.logs[p][:k]))
    last = games[k]
    beats = [
        shout([(f"¿Alguien puede {'parar a' if won else 'ayudar a'} los {T}?", ["¿ALGUIEN PUEDE", f"{'PARAR' if won else 'AYUDAR'} A LOS {T.upper()}?"])], "red" if won else "navy", "hopeful" if won else "worried",
              "acelerado, flipando con lo que cuenta" if won else "preocupado pero con cariño, como el que sufre por un amigo"),
        beat(f"Llevan {k} {'victorias' if won else 'derrotas'} seguidas.", "green" if won else "red", "hopeful" if won else "worried", {"kind": "count", "from": 0, "to": k, "label": "VICTORIAS SEGUIDAS" if won else "DERROTAS SEGUIDAS"} | ({"fx": "confetti"} if won else {})),
        beat(f"La última vez que {'perdieron' if won else 'ganaron'} fue hace {(n.day - _night(last.start_time)).days} días.", "blue", "calm", {"kind": "count", "from": 0, "to": (n.day - _night(last.start_time)).days, "label": "DÍAS"}),
        beat(f"Y el partido más {'justo lo ganaron' if won else 'igualado lo perdieron'} por {min(gap)}.", "navy", "worried", {"kind": "games", "title": f"SUS ÚLTIMOS {min(k, 10)}", "values": [*reversed(gap[:10])], "note": f"DE CUÁNTO {'GANARON' if won else 'PERDIERON'} CADA UNO"}),
        beat(f"El que tira del carro es {n.name(best)}, con unos {whole(mean(n.logs[best][:k]))} puntos por partido.", "blue", "hopeful", dolls(n.who(best, pose="cheer" if won else "shrug", value=dec(mean(n.logs[best][:k])), label="PUNTOS"))),
        shout([("¿Cuándo se acaba la racha?", ["¿CUÁNDO", "SE ACABA?"]), (f"¿{'Pierden' if won else 'Ganan'} el próximo?", [f"¿{'PIERDEN' if won else 'GANAN'}", "EL PRÓXIMO?"])], "navy", "wink"),
    ]  # fmt: skip
    return _guion(n, "racha-equipo", "EQUIPO EN RACHA", f"{T}, {k} {'victorias' if won else 'derrotas'} seguidas", f"{k} {'victorias' if won else 'derrotas'} seguidas de los {T} {'🔥' if won else '😬'} ¿Cuándo se acaba? 🏀 {tags(T, n.name(best))}", beats, [best], set="court", cut="slice", wear="band", tempo=1.15)  # fmt: skip


def guess_team(n: Night) -> dict | None:
    """Adivina el equipo: cinco pistas y, al final, su máximo anotador con la camiseta."""
    teams = sorted({logs[0]["team"] for logs in n.logs.values()})
    for i in range(len(teams)):
        team = n.teams[teams[(n.day.toordinal() + i) % len(teams)]]
        best = sorted((p for p in n.logs if n.logs[p][0]["team"] == team.id and len(n.logs[p]) >= 8), key=lambda p: -mean(n.logs[p]))[:4]
        if len(best) == 4 and best[0] not in n.skip:
            break
    else:
        return None
    T, star, side = nick(team), best[0], "Este" if team.short_name in EAST else "Oeste"
    top = max(g.home_score if g.home_team_id == team.id else g.away_score for g in n.games if team.id in (g.home_team_id, g.away_team_id) and _night(g.start_time) >= n.season)
    who = n.who(star, hidden=True)
    mate = lambda p, text: (text.format(n.name(p)), ["JUEGA AQUÍ", n.short(p).upper()])
    clues = [(f"Esta temporada he llegado a meter {top} puntos en un partido.", [f"{top} PUNTOS", "EN UN PARTIDO"]), (f"Juego en la Conferencia {side}.", ["CONFERENCIA", side.upper()]),
             mate(best[3], "Conmigo juega {}."), mate(best[2], "También tengo a {}."), mate(best[1], "Y a {}.")]  # fmt: skip
    beats = [
        either(["¿Qué equipo soy? Cinco pistas. A ver si lo sacas antes de la última.", "Adivina el equipo. Cinco pistas, y cada una es más fácil."], "purple", "wink", dolls(who, title="¿QUÉ EQUIPO SOY?"), "presentador de concurso, alegre y con mucha energía"),
        *_quiz(clues),
        beat("¿Lo tienes? Tres… dos… uno…", "purple", "wink", dolls(who, title="3… 2… 1…", still=True), fixed=True),
        beat(f"¡Los {T}! Los de {n.name(star)}.", "green", "hopeful", dolls(n.who(star, pose="cheer", value=dec(mean(n.logs[star])), label="PUNTOS DE MEDIA"), title=f"¡LOS {T.upper()}!"), fixed=True),
        shout([("¿Con qué pista lo has sacado?", ["¿CON QUÉ PISTA", "LO HAS SACADO?"]), ("¿Lo has sacado antes de la última?", ["¿ANTES DE", "LA ÚLTIMA?"])], "purple", "wink"),
    ]  # fmt: skip
    return _guion(n, "que-equipo", "¿QUÉ EQUIPO SOY?", T, "¿Adivinas el equipo? 🤔 Cinco pistas, de difícil a fácil. Dime con cuál lo has sacado 👇 #NBA #adivinaelequipo #quiz #baloncesto", beats, best, set="quiz", cut="push", wear="bow", tempo=1.2)  # fmt: skip


def number(n: Night) -> dict | None:
    """Una cifra gigante y qué significa: los triples que entraron anoche en toda la NBA."""
    if len(n.last) < 4:
        return None
    total, shots = sum(r["fg3m"] for r in n.rows), sum(r["fg3a"] for r in n.rows)
    best = max(n.rows, key=lambda r: (r["fg3m"], r["pts"]))
    pid, every = best["pid"], whole(sum(48 for _ in n.last) / total * 60)
    beats = [
        beat(f"{total}. Quédate con este número.", "purple", "wink", {"kind": "count", "from": 0, "to": total, "label": "EL NÚMERO DEL DÍA"}, "con curiosidad y ritmo, como quien cuenta algo que te va a sorprender"),
        shout([("¿Puntos? No. ¿Partidos? Tampoco.", ["¿PUNTOS?", "NO"]), ("No, no son puntos. Ni minutos.", ["NO SON", "PUNTOS"])], "navy", "wink"),
        beat(f"Son los triples que entraron anoche en la NBA. En {len(n.last)} partidos.", "blue", "hopeful", {"kind": "rain", "n": 40, "total": total, "label": "TRIPLES EN UNA NOCHE"}),
        beat(f"Uno cada {every} segundos de juego.", "red", "shocked", {"kind": "clock", "from": every + 12, "to": every, "label": "UN TRIPLE CADA"}),
        beat(f"Y eso que tiraron {shots}. O sea, que fallaron {shots - total}.", "navy", "worried", {"kind": "count", "from": 0, "to": shots - total, "label": "TRIPLES FALLADOS"}),
        beat(f"El que más metió, {n.name(pid)}, con {best['fg3m']}.", "green", "hopeful", dolls(n.who(pid, pose="shoot", value=best["fg3m"], label="TRIPLES"))),
        shout([("¿Demasiados triples, o te gusta así?", ["¿DEMASIADOS", "TRIPLES?"]), ("¿Se tira demasiado de tres?", ["¿SE TIRA", "DEMASIADO?"])], "purple", "wink"),
    ]  # fmt: skip
    return _guion(n, "numero", "EL NÚMERO DEL DÍA", f"{total} triples en {len(n.last)} partidos", f"{total} triples en una noche. Uno cada {every} segundos de juego 🤯 ¿Se tira demasiado de tres? 🏀 {tags(n.name(pid), 'triples')}", beats, [pid], set="rays", cut="zoom", tempo=1.15)  # fmt: skip

"""El dosier de un vídeo: todo lo que la IA puede contar, sacado de nuestra base y de las jugadas de ESPN.

app/video/diario.py le da a la IA los datos (`facts`), los dibujos ya hechos (`scenes`) y los jugadores que puede sacar (`cast`),
y tira el guion que diga un número o un nombre que no esté aquí. Por eso cada dato lleva escrito de qué partido es.
"""

from datetime import timedelta

from sqlalchemy import select

from bet321.models import Game
from bet321.notify import clips
from bet321.notify.clips import DAYS, Night, dec, mean, nick, qty

LAST = 6  # partidos que se cuentan de cada jugador
CLUTCH = 150  # segundos finales de los que se cuentan todas las canastas
LAST = 24  # y en estos, también los tiros fallados: el que pudo ganar el partido


def _espn(n: Night, pid: int) -> str:
    return str((n.player(pid).external_ids or {}).get("espn"))


def _when(n: Night, night) -> str:
    ago = (n.day - night).days
    return "hoy" if ago == 0 else "anoche" if ago == 1 else f"el {DAYS[night.weekday()]}, hace {ago} días"


def _line(n: Night, r: dict) -> str:
    """Un partido de un jugador, en una frase."""
    a, b = max(r["game"].home_score, r["game"].away_score), min(r["game"].home_score, r["game"].away_score)
    return (f"{_when(n, r['night'])}, {'en casa' if r['home'] else 'fuera'} contra los {nick(n.teams[r['rival']])}: {qty(r['pts'], 'pts')}, {r['fgm']} de {r['fga']} en tiros, "
            f"{r['fg3m']} de {r['fg3a']} en triples, {qty(r['reb'], 'reb')}, {qty(r['ast'], 'ast')}, {qty(r['min'], 'min')}; su equipo {'ganó' if r['won'] else 'perdió'} {a}-{b}")  # fmt: skip


def _threes(n: Night, r: dict) -> list[bool]:
    """Sus triples de ese partido, en orden: dentro o fallado. Vacío si las jugadas no cuadran con la estadística."""
    me = _espn(n, r["pid"])
    shots = [bool(p.get("scoringPlay")) for p in n.summary(r["game"]).get("plays") or []
             if p.get("pointsAttempted") == 3 and p.get("shootingPlay") and "heave" not in p["text"] and [a["athlete"]["id"] for a in p.get("participants") or []][:1] == [me]]  # fmt: skip
    return shots if len(shots) == r["fg3a"] and sum(shots) == r["fg3m"] else []


def _plays(n: Night, r: dict) -> list[str]:
    """Lo que hizo él en ese partido, jugada a jugada (como lo escribe ESPN, en inglés)."""
    g, me = r["game"], _espn(n, r["pid"])
    home, away = n.teams[g.home_team_id].short_name, n.teams[g.away_team_id].short_name
    return [f"{p['period']['number']}º cuarto, quedan {p['clock']['displayValue']}: {' '.join(p['text'].split())} ({home} {p['homeScore']}, {away} {p['awayScore']})"
            for p in n.summary(g).get("plays") or []
            if me in [a["athlete"]["id"] for a in p.get("participants") or []][:2] and (p.get("shootingPlay") or "steal" in p["text"] or "block" in p["text"])]  # fmt: skip


def _game(n: Night, g: Game) -> list[str]:
    """El partido: marcador, ventajas, cómo llegaban y cada canasta del final."""
    win, lose, a, b = clips._sides(n, g)
    W, L, when = nick(win), nick(lose), _when(n, clips._night(g.start_time))
    out = [f"{W} {a}, {L} {b} ({when}, en casa de los {nick(n.teams[g.home_team_id])}). Nombres completos: {win.name} y {lose.name}."]
    plays, sign = n.summary(g).get("plays") or [], 1 if win.id == g.home_team_id else -1
    if not plays:
        return out
    leads = [sign * (p["homeScore"] - p["awayScore"]) for p in plays]
    if min(leads) < 0:
        out.append(f"Los {W} llegaron a ir perdiendo de {-min(leads)} y acabaron ganando.")
    ends = {}
    for p in plays:
        ends[p["period"]["number"]] = (p["homeScore"], p["awayScore"]) if sign == 1 else (p["awayScore"], p["homeScore"])
    out += [f"Al acabar el {k}º cuarto: {W} {x}, {L} {y}." for k, (x, y) in ends.items() if k < 4]
    if max(ends) > 4:
        out.append("Se fueron a la prórroga.")
    for t in (win, lose):
        w, l = n.record(g, t.id)
        run = n.streak(t.id, g)
        out.append(f"Los {nick(t)} llegaban con {w} victorias y {l} derrotas{f', y {abs(run)} {'ganados' if run > 0 else 'perdidos'} seguidos' if abs(run) >= 3 else ''}.")
    home, away = n.teams[g.home_team_id].short_name, n.teams[g.away_team_id].short_name
    if abs(a - b) <= 6:
        out += [f"Final, quedan {p['clock']['displayValue']}: {' '.join(p['text'].split())} ({home} {p['homeScore']}, {away} {p['awayScore']})"
                for p in plays if p["period"]["number"] == max(ends) and clips._seconds(p["clock"]["displayValue"]) <= (CLUTCH if p.get("scoringPlay") else LAST if p.get("shootingPlay") else -1)]  # fmt: skip
    return out


def _next(n: Night, team: int) -> Game | None:
    now = n.now.replace(tzinfo=None)
    return n.s.scalars(select(Game).where(Game.sport == "nba", Game.home_score.is_(None), Game.start_time > now, Game.start_time < now + timedelta(hours=30),
                                          (Game.home_team_id == team) | (Game.away_team_id == team)).order_by(Game.start_time)).first()  # fmt: skip


def build(n: Night, guion: dict) -> dict:
    """{facts, scenes, cast} de los jugadores del guion y de sus partidos. Lo que falte se salta."""
    facts, scenes, cast, games = [], {}, {}, {}
    for pid in [*guion["players"], *guion.get("also", [])][:3]:
        if not (logs := n.logs.get(pid)):
            continue
        name, team, r = n.name(pid), n.teams[logs[0]["team"]], logs[0]
        cast[name] = n.who(pid)
        card = n.card(pid)
        about = [f"{card['age']} años"] if card.get("age") else []
        about += ["novato: es su primer año en la NBA"] if card.get("experience", {}).get("years") == 0 else []
        facts.append(f"{name}, de los {nick(team)}{': ' + ', '.join(about) if about else ''}. Esta temporada lleva {len(logs)} partidos y {dec(mean(logs))} puntos de media.")
        if len(old := n.past.get(pid, [])) >= 20:
            facts.append(f"La temporada pasada {name} hizo {dec(mean(old))} puntos de media.")
        facts += [f"{name}, {_line(n, x)}." for x in logs[:LAST]]
        if len(logs) > LAST:
            best, worst = max(logs, key=lambda x: x["pts"]), min(logs, key=lambda x: x["pts"])
            facts.append(f"Su partido con más puntos de esta temporada: {qty(best['pts'], 'pts')}, {_when(n, best['night'])}, contra los {nick(n.teams[best['rival']])}.")
            facts.append(f"Su partido con menos puntos de esta temporada: {qty(worst['pts'], 'pts')}, {_when(n, worst['night'])}, contra los {nick(n.teams[worst['rival']])}.")
        scenes[f"ultimos_{len(cast)}"] = {"kind": "games", "title": f"{n.short(pid).upper()}: SUS ÚLTIMOS {len(logs[:8])}", "values": [x["pts"] for x in reversed(logs[:8])], "note": "PUNTOS EN CADA PARTIDO"}

        tonight = _next(n, team.id) if "start" in guion else None  # solo las predicciones hablan de hoy
        rival = (tonight.away_team_id if tonight.home_team_id == team.id else tonight.home_team_id) if tonight else r["rival"]
        again = next((x for x in logs if x["rival"] == rival and (tonight or x is not r)), None)
        if tonight:
            facts.append(f"El próximo partido de {name} es {'en casa' if tonight.home_team_id == team.id else 'fuera'} contra los {nick(n.teams[rival])}.")
        shown = [x for x in (again, None if tonight else r) if x]
        if again:
            facts.append(f"{'La última vez que jugó contra los' if tonight else 'Antes, esta temporada, ya había jugado contra los'} {nick(n.teams[rival])}: {name}, {_line(n, again)}.")
        rows = []
        for x in shown:
            facts += [f"{name}, {_when(n, x['night'])}: {t}" for t in _plays(n, x)[:45]]
            games[x["game"].id] = x["game"]
            if 3 <= len(shots := _threes(n, x)) <= 10:
                title = f"CONTRA LOS {nick(n.teams[x['rival']]).upper()}" if len(shown) == 1 else "PRIMER PARTIDO" if x is again else "SEGUNDO PARTIDO"
                rows.append({"title": title, "shots": shots})
                facts.append(f"{name}, {_when(n, x['night'])}, sus triples en orden: {', '.join('dentro' if s else 'fallado' for s in shots)}.")
        for i, row in enumerate(rows):
            scenes[f"triples_{len(cast)}{'ab'[i]}"] = {"kind": "tries", "rows": [row]}
        if len(rows) == 2:
            scenes[f"triples_{len(cast)}_los_dos"] = {"kind": "tries", "rows": rows, "still": 1}
        for q, pts in (clips._points_by(n, r) if r in shown else {}).items():
            facts.append(f"{name}, {_when(n, r['night'])}: {qty(pts, 'pts')} en {f'el {q}º cuarto' if q < 5 else 'la prórroga'}.")
        if not tonight and (star := max((x for x in n.rows if x["game"].id == r["game"].id and x["team"] != r["team"]), key=lambda x: x["pts"], default=None)):
            cast.setdefault(n.name(star["pid"]), n.who(star["pid"]))
            facts.append(f"El mejor de los rivales, {n.name(star['pid'])}, {_line(n, star)}.")
    for g in games.values():
        facts += _game(n, g)
        win, lose, a, b = clips._sides(n, g)
        scenes[f"marcador_{nick(win)}_{a}"] = {"kind": "score", "rows": [[nick(win).upper(), a], [nick(lose).upper(), b]], "note": "FINAL"}
    return {"facts": facts, "scenes": scenes, "cast": cast}

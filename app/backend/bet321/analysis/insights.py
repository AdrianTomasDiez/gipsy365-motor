"""Insights estilo Outlier: aciertos de una prop por tramos (últimos N, casa/fuera, rival, defensas) y frases en español.

Funciones puras: reciben los valores del stat ya calculados, del partido más nuevo al más antiguo.
"""

from statistics import fmean as mean, median

# nombre del stat en las frases ("superado 8,5 puntos")
STAT_ES = {
    "pts": "puntos", "reb": "rebotes", "ast": "asistencias", "fg3m": "triples", "pra": "puntos+rebotes+asistencias",
    "pr": "puntos+rebotes", "pa": "puntos+asistencias", "ra": "rebotes+asistencias",
    "stl": "robos", "blk": "tapones", "goals": "goles", "assists": "asistencias", "sot": "tiros a puerta",
    "fouls": "faltas", "cards": "tarjetas",
}  # fmt: skip
# peso de cada tramo en la probabilidad; H2H solo cuenta con 2 partidos o más
# "Sin": partidos sin el compañero que hoy está de baja; solo cuenta con 3 o más (ver picks.absent_teammates)
WEIGHTS = {"L5": 0.15, "L10": 0.30, "L20": 0.30, "Temporada": 0.15, "H2H": 0.10, "Sin": 0.30}
SHRINK = 10  # partidos "ficticios" con la probabilidad de la casa: frena las rachas cortas (regresión a la media)


def hits(values: list[float], side: str, line: float) -> list[bool]:
    return [v < line if side == "under" else v > line for v in values]


def rate(flags: list[bool]) -> tuple[int, int]:
    return sum(flags), len(flags)


def probability(rates: dict[str, tuple[int, int]], implied: float, n_games: int) -> float:
    """Media ponderada de los tramos, acercada a la probabilidad de la casa cuanto menos partidos haya."""
    usable = {k: h / n for k, (h, n) in rates.items() if n and n >= {"H2H": 2, "Sin": 3}.get(k, 1)}
    weight = sum(WEIGHTS[k] for k in usable)
    stats = sum(WEIGHTS[k] * p for k, p in usable.items()) / weight
    n = min(n_games, 20)
    return (n * stats + SHRINK * implied) / (n + SHRINK)


def _num(x: float) -> str:
    return f"{x:g}".replace(".", ",")


def sentence(stat: str, side: str, line: float, h: int, n: int, avg: float, ctx: str = "") -> str:
    what = f"{_num(line)} {STAT_ES.get(stat, stat)}"
    tail = f"{ctx} ({_num(round(avg, 1))} de media)."
    if h == n:
        verb = "superando" if side == "over" else "sin pasar de"
        return f"{n} partidos seguidos {verb} {what}{tail}"
    verb = "Ha superado" if side == "over" else "Se ha quedado por debajo de"
    return f"{verb} {what} en {h} de sus últimos {n} partidos{tail}"


def cards(stat: str, side: str, line: float, splits: dict[str, list[float]], contexts: dict[str, str]) -> list[dict]:
    """Una frase por tramo con su acierto y su barrita (aciertos partido a partido, el más nuevo primero).

    splits: nombre -> valores (más nuevo primero); contexts: nombre -> texto (" fuera de casa").
    Tramos con menos de 5 partidos (H2H: 2) no salen, salvo los últimos 10.
    """
    out = []
    for name, values in splits.items():
        if not values or (name != "L10" and len(values) < {"H2H": 2, "Sin": 2}.get(name, 5)):
            continue
        flags = hits(values, side, line)
        h, n = rate(flags)
        text = sentence(stat, side, line, h, n, mean(values), "" if name == "L10" else contexts.get(name, ""))
        out.append({"split": name, "text": text, "hits": h, "n": n, "strip": flags})
    return out


def build(stat: str, side: str, line: float, splits: dict[str, list[float]], contexts: dict[str, str]) -> list[str]:
    """Hasta 3 frases: siempre los últimos 10 y después los 2 tramos con mejor acierto si llegan al 60 %."""
    found = cards(stat, side, line, splits, contexts)
    first = [c["text"] for c in found if c["split"] in ("L10", "Sin")]  # la baja de hoy siempre se explica
    rest = sorted((c for c in found if c["split"] not in ("L10", "Sin")), key=lambda c: (-c["hits"] / c["n"], -c["n"]))
    return (first + [c["text"] for c in rest if c["hits"] / c["n"] >= 0.6])[:3]


def summary(values: list[float]) -> tuple[float, float]:
    return mean(values), median(values)


def team_sentence(kind: str, team: str, line: float, h: int, n: int, avg: float, ctx: str = "", unit: str = "goles") -> str:
    """kind: "over"/"under" (total del partido), "win"/"loss" (line = margen mínimo menos 0,5),
    "cover"/"nocover" (line = hándicap de ese equipo)."""
    all_of = h == n
    if kind in ("over", "under"):
        what = f"{'Más' if kind == 'over' else 'Menos'} de {_num(line)} {unit}"
        count = f"en los {n} últimos partidos" if all_of else f"en {h} de los últimos {n} partidos"
        return f"{what} {count} de {team}{ctx} ({_num(round(avg, 1))} {unit} de media)."
    count = f"sus {n} últimos partidos" if all_of else f"{h} de sus últimos {n} partidos"
    if kind.startswith(("scored_", "conceded_")):  # goles de un equipo: "scored_over", "conceded_under"...
        what, way = kind.split("_")
        verb = "ha marcado" if what == "scored" else "ha encajado"
        more = "más" if way == "over" else "menos"
        return f"{team} {verb} {more} de {_num(line)} {unit} en {count}{ctx} ({_num(round(avg, 1))} de media)."
    if kind in ("cover", "nocover"):
        hcap = f"{'+' if line > 0 else ''}{_num(line)}"
        if kind == "cover":
            return f"{team} habría cubierto el {hcap} en {count}{ctx}."
        return f"Con {hcap}, {team} no habría cubierto en {count}{ctx}."
    margin = round(line + 0.5)
    by = f" por {margin} o más {unit}" if margin > 1 else ""
    verb = "ha ganado" if kind == "win" else "ha perdido"
    return f"{team} {verb}{by} {count}{ctx}."

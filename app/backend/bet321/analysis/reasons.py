"""Por qué podría salir y por qué podría fallar una prop, con plantillas y datos (sin IA, como decidió el usuario).

Cada razón lleva un peso para quedarse con las 3 más fuertes de cada lado.
"""

from datetime import datetime, timedelta
from statistics import fmean as mean, median, pstdev


def _num(x: float) -> str:
    return f"{round(x, 1):g}".replace(".", ",")


def _pct(h: int, n: int) -> float:
    return h / n if n else 0.0


def reasons(*, stat_es: str, side: str, line: float, splits: dict[str, list[float]], rates: dict[str, tuple[int, int]],
            minutes: list[float], opponent: dict | None, mate: str | None, venue: str, sport: str,
            last_game: datetime | None, start: datetime, n_games: int) -> tuple[list[str], list[str]]:
    """(a favor, en contra), hasta 3 de cada. `splits`: valores del stat por tramo, el más nuevo primero."""
    over = side == "over"
    sign = 1 if over else -1  # "a favor" del over es subir; del under, bajar
    pros, cons = [], []
    l10, l20 = splits.get("L10") or [], splits.get("L20") or []

    h, n = rates.get("L20", (0, 0))
    if n >= 15 and _pct(h, n) >= 0.65:
        pros.append((_pct(h, n), f"Regular: cumple en {h} de sus últimos {n} partidos."))
    elif n >= 10 and _pct(h, n) < 0.55:
        cons.append((1 - _pct(h, n), f"En los últimos {n} partidos solo cumple {h}."))

    if l10:
        avg, med = mean(l10), median(l10)
        gap = (avg - line) * sign
        if gap >= max(1.0, 0.15 * line):
            pros.append((gap / max(line, 1), f"Promedia {_num(avg)} {stat_es} en los últimos 10: {_num(abs(avg - line))} "
                                              f"{'por encima' if over else 'por debajo'} de la línea."))  # fmt: skip
        if abs(med - line) <= max(0.5, 0.1 * line):
            cons.append((0.6, f"Línea ajustada: su mediana ({_num(med)}) está a {_num(abs(med - line))} de la línea."))
        if len(l10) >= 5 and avg >= 3 and pstdev(l10) / avg > 0.5:  # con medias de 1-2 variar es lo normal
            cons.append((0.5, f"Muy irregular: entre {_num(min(l10))} y {_num(max(l10))} en los últimos 10."))

    l5 = splits.get("L5") or []
    if len(l5) == 5 and len(l20) >= 15 and mean(l20) > 0:
        trend = (mean(l5) - mean(l20)) / mean(l20) * sign
        text = f"{_num(mean(l5))} {stat_es} en los últimos 5 frente a {_num(mean(l20))} en los últimos 20."
        if trend >= 0.15:  # la forma reciente pesa más que los minutos (que suelen ir con ella)
            pros.append((0.5 + trend / 2, f"Viene {'en alza' if over else 'a la baja'}: {text}"))
        elif trend <= -0.15:
            cons.append((0.5 - trend / 2, f"Viene {'a la baja' if over else 'en alza'}: {text}"))

    if opponent:
        rank, of = opponent["rank"], opponent["of"]
        most = rank <= 10
        concede = (f"{opponent['name']} es de los que más {stat_es} conceden ({rank}.º de {of})" if most
                   else f"{opponent['name']} es de los que menos {stat_es} conceden ({rank}.º de {of})")
        if (rank <= 10) == over and (rank <= 10 or rank > of - 10):
            pros.append((0.7, f"Rival favorable: {concede}."))
        elif rank <= 10 or rank > of - 10:
            cons.append((0.7, f"Rival difícil: {concede}."))

    h, n = rates.get("Sin", (0, 0))
    if mate and n >= 2:
        (pros if _pct(h, n) >= 0.6 else cons).append(
            (0.9 if _pct(h, n) >= 0.6 else 0.6, f"Sin {mate} (hoy de baja) cumple en {h} de {n} partidos."))

    h, n = rates.get("H2H", (0, 0))
    if n >= 2 and _pct(h, n) >= 0.7:
        pros.append((_pct(h, n) - 0.1, f"Contra este rival cumple en {h} de {n}."))
    elif n >= 2 and _pct(h, n) <= 0.4:
        cons.append((0.6 - _pct(h, n), f"Contra este rival solo cumple en {h} de {n}."))

    venue_vals = splits.get("venue") or []
    if len(venue_vals) >= 5:
        vh = sum((v > line) == over for v in venue_vals)
        if vh / len(venue_vals) >= 0.7:
            pros.append((vh / len(venue_vals) - 0.15, f"{venue.strip().capitalize()} cumple en {vh} de {len(venue_vals)}."))

    mins = [m for m in minutes if m]
    if len(mins) >= 10:
        m5, m20 = mean(mins[:5]), mean(mins[:20])
        if m5 - m20 >= 3:
            (pros if over else cons).append((0.5, f"Más minutos: {_num(m5)} en los últimos 5 ({_num(m20)} de media en 20)."))
        elif m20 - m5 >= 3:
            (cons if over else pros).append((0.6, f"Menos minutos: {_num(m5)} en los últimos 5 ({_num(m20)} de media en 20)."))

    if sport == "nba" and last_game and start - last_game <= timedelta(hours=30):
        cons.append((0.65, "Juega el segundo de dos días seguidos (back-to-back): suele haber cansancio o descansos."))

    if n_games < 15:
        cons.append((0.4, f"Pocos partidos para fiarse: {n_games}."))

    best = lambda xs: [t for _, t in sorted(xs, key=lambda x: -x[0])[:3]]  # noqa: E731
    return best(pros), best(cons)

"""Tarjetas PNG de Gipsy365: picks, value, resúmenes y calendario, con el estilo de la web (grafito, naranja y Barlow)."""

import calendar
import io
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from bet321.notify.discord import MARKETS, STAT_SHORT, bet_text, eur10, units_text

MADRID = ZoneInfo("Europe/Madrid")
# suma de claves como en la web (props.ts): una clave que falta cuenta como 0
SUMS = {"pra": ("pts", "reb", "ast"), "pr": ("pts", "reb"), "pa": ("pts", "ast"), "ra": ("reb", "ast"),
        "cards": ("yellow", "red")}


def stat_value(stats: dict, key: str) -> float:
    return sum(stats.get(k) or 0 for k in SUMS.get(key, (key,)))


def hit(value: float, side: str, line: float) -> bool:
    return value < line if side == "under" else value > line


# --- Estilo: los colores de la web (app/frontend/src/index.css). Letra de 22 px o más: en el móvil se ven a un tercio ---

APP = "Gipsy365"
FONT_DIR = Path(__file__).parent / "fonts"
BG, PANEL, EDGE, OFF = (19, 20, 22), (27, 29, 32), (52, 56, 60), (77, 82, 87)
TXT, DIM = (247, 247, 245), (180, 183, 185)
ORANGE, GREEN, RED, GOLD = (244, 116, 31), (60, 184, 115), (229, 83, 90), (236, 177, 47)
LEGAL = "+18 · La ludopatía es un riesgo del juego · juegoseguro.es"
W, H, M = 1200, 675, 48  # 16:9, lo que X enseña entero
SPLIT = 372  # raya que separa la apuesta (arriba) de las razones (abajo)


@lru_cache
def _font(size: int, weight: int = 700, cond: bool = False):
    """Barlow (textos) o Barlow Condensed (cifras y títulos); de @fontsource, latin y latin-ext juntos (č, ć, ņ, ş)."""
    return ImageFont.truetype(str(FONT_DIR / f"Barlow{'Condensed' if cond else ''}-{weight}.ttf"), size)


def _num(x: float, digits: int | None = None) -> str:
    return (f"{x:g}" if digits is None else f"{x:.{digits}f}").replace(".", ",")


def _pct(x: float | None, sign: bool = False) -> str:
    return "-" if x is None else (f"{x:+.0%}" if sign else f"{x:.0%}").replace("%", " %")


def _signed(units: float) -> str:
    units = round(units, 2)  # sumas de flotantes: 4,2 y no 4,2000001
    return ("+" if units > 0 else "−" if units < 0 else "") + units_text(abs(units))


def _money(x: float) -> str:
    return f"{_num(x, 2)} €"


def _canvas(w: int = W, h: int = H) -> tuple[Image.Image, ImageDraw.ImageDraw]:
    img = Image.new("RGBA", (w, h), BG)
    return img, ImageDraw.Draw(img)


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "PNG")
    return buf.getvalue()


def _text(img, xy, s: str, f, fill=TXT, anchor="lm"):
    ImageDraw.Draw(img).text(xy, s, font=f, fill=fill, anchor=anchor)


def _rule(img, y: float, x0: float = M, x1: float | None = None, fill=EDGE, width: int = 2):
    ImageDraw.Draw(img).line([(x0, y), (x1 or img.width - M, y)], fill=fill, width=width)


def _fit(text: str, font, width: float) -> str:
    """Recorta con "…" lo que no cabe en width píxeles."""
    if font.getlength(text) <= width:
        return text
    while text and font.getlength(text + "…") > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _fit_size(text: str, sizes, width: float, weight: int = 700, cond: bool = False):
    """La fuente más grande (de sizes) con la que text cabe; si ni la menor, recorta."""
    font = next((f for f in (_font(s, weight, cond) for s in sizes) if f.getlength(text) <= width), _font(sizes[-1], weight, cond))
    return _fit(text, font, width), font


def _smooth(img, box, paint):
    """Pillow deja dientes en curvas y diagonales: se pinta 4 veces más grande y se reduce. paint(d, k) usa las medidas de la caja por k."""
    x0, y0, x1, y1 = (round(v) for v in box)
    k = 4
    layer = Image.new("RGBA", ((x1 - x0) * k, (y1 - y0) * k))
    paint(ImageDraw.Draw(layer), k)
    img.alpha_composite(layer.resize((x1 - x0, y1 - y0), Image.LANCZOS), (x0, y0))


def _box(img, box, fill=PANEL, radius: int = 14):
    x0, y0, x1, y1 = (round(v) for v in box)
    _smooth(img, box, lambda d, k: d.rounded_rectangle((0, 0, (x1 - x0) * k - 1, (y1 - y0) * k - 1), radius * k, fill=fill))


def _logo(img, cx: float, cy: float, r: float, ball=ORANGE, chart=GREEN):
    """El balón con la gráfica: el mismo dibujo que el icono de la web (radio 300 en un lienzo de 1024)."""
    side = round(r * 2.2)

    def paint(d, k):
        s, c, rr = r * k / 300, side * k / 2, r * k
        p = lambda x, y: (c + (x - 512) * s, c + (y - 512) * s)
        w = max(1, round(30 * s))
        d.ellipse((c - rr, c - rr, c + rr, c + rr), outline=ball, width=w)
        d.line([p(512, 212), p(512, 812)], fill=ball, width=w)
        d.line([p(212, 512), p(812, 512)], fill=ball, width=w)
        d.arc((c - rr * 1.89, c - rr * 0.9, c - rr * 0.49, c + rr * 0.9), -48, 48, fill=ball, width=w)
        d.arc((c + rr * 0.49, c - rr * 0.9, c + rr * 1.89, c + rr * 0.9), 132, 228, fill=ball, width=w)
        w = max(1, round(34 * s))
        d.line([p(250, 690), p(420, 560), p(540, 630), p(770, 380)], fill=chart, width=w, joint="curve")
        d.line([p(660, 380), p(770, 380), p(770, 490)], fill=chart, width=w, joint="curve")

    x0, y0 = round(cx - side / 2), round(cy - side / 2)
    _smooth(img, (x0, y0, x0 + side, y0 + side), paint)


def _paste(img, pic, cx: float, cy: float, size: int):
    if pic is not None:
        pic = pic.copy()
        pic.thumbnail((size, size), Image.LANCZOS)
        img.alpha_composite(pic, (round(cx - pic.width / 2), round(cy - pic.height / 2)))


def _circle(img, photo, cx: float, cy: float, r: int):
    """Foto (o escudo) recortada en círculo; sin foto, el logo de Gipsy365."""
    x0, y0, n = round(cx - r), round(cy - r), 2 * r
    _smooth(img, (x0, y0, x0 + n, y0 + n), lambda d, k: d.ellipse((0, 0, n * k - 1, n * k - 1), fill=EDGE))
    if photo is None:
        _logo(img, cx, cy, r * 0.62)
        return
    side = min(photo.size)
    left = (photo.width - side) // 2
    disc = Image.new("RGBA", (n, n), EDGE)
    disc.alpha_composite(photo.crop((left, 0, left + side, side)).resize((n, n), Image.LANCZOS))
    mask = Image.new("L", (4 * n, 4 * n), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, 4 * n - 1, 4 * n - 1), fill=255)
    img.paste(disc, (x0, y0), mask.resize((n, n), Image.LANCZOS))


def _head_crop(photo):
    """Cabeza y hombros: cuadrado arriba en el centro, con aire encima para que el círculo no corte la cabeza."""
    if photo.width > photo.height * 1.2:  # ESPN (NBA), apaisada con la cabeza ya grande: todo el alto, o corta la barbilla
        side, pad = photo.height, 0
    else:  # TheSportsDB (fútbol): cuadrada y de medio cuerpo
        side = int(min(photo.size) * 0.7)
        pad = int(side * 0.05)
    return photo.crop(((photo.width - side) // 2, -pad, (photo.width + side) // 2, side - pad))


def _header(img, right: str = "", vip: bool = False):
    """Logo y nombre a la izquierda, lo que sea a la derecha y una raya debajo."""
    _logo(img, M + 24, 52, 24)
    _text(img, (M + 62, 52), APP, _font(40, cond=True))
    if vip:
        x = M + 62 + _font(40, cond=True).getlength(APP) + 18
        _box(img, (x, 33, x + 70, 71), GOLD, 9)
        _text(img, (x + 35, 52), "VIP", _font(30, cond=True), BG, "mm")
    if right:
        _text(img, (img.width - M, 52), *_fit_size(right, (32, 28, 24), img.width - 2 * M - 300, cond=True), anchor="rm")
    _rule(img, 98)


def _footer(img, text: str = LEGAL):
    _text(img, (M, img.height - 29), text, _font(22, 500), DIM)
    _text(img, (img.width - M, img.height - 29), "@Gipsy365", _font(22, 600), DIM, "rm")


def _match(img, game: dict, home_logo, away_logo):
    """El partido en la cabecera, a la derecha: escudos, siglas, día y hora. En la NBA, visitante primero, como en la web."""
    start = datetime.fromisoformat(game["start_time"]).astimezone(MADRID)
    f, x = _font(32, cond=True), W - M
    for s, c in ((f"{start:%H:%M}", ORANGE), (f"{start:%d/%m}", TXT)):
        _text(img, (x, 52), s, f, c, "rm")
        x -= f.getlength(s) + 12
    x -= 18
    sides = [(game["home"], home_logo), (game["away"], away_logo)]
    for team, logo in sides if game.get("sport", "nba") == "nba" else reversed(sides):
        s, font = _fit_size(team.get("short_name") or team["name"], (32, 28, 24), 190, cond=True)
        _text(img, (x, 52), s, font, TXT, "rm")
        x -= font.getlength(s) + 32
        _paste(img, logo, x, 52, 44)
        x -= 46


def _subject(img, photo, logos):
    """El jugador sin círculo, apoyado en la raya; los escudos, centrados."""
    cx, cy = M + 152, (98 + SPLIT) / 2
    if photo is None:
        _logo(img, cx, cy, 100)
    elif any(photo is x for x in logos):
        _paste(img, photo, cx, cy, 220)
    elif photo.getpixel((0, 0))[3] == 255:  # foto con fondo (algunas de fútbol)
        _circle(img, _head_crop(photo), cx, cy, 115)
    else:
        pic = photo.crop(photo.getbbox())
        pic = pic.resize((320, round(320 * pic.height / pic.width)), Image.LANCZOS)
        pic = pic.crop((0, 0, 320, min(pic.height, SPLIT - 112)))  # las de medio cuerpo, de la cabeza para abajo
        img.alpha_composite(pic, (round(cx - 160), SPLIT - pic.height))


def _bet(img, who: str, big: str, unit: str, quote: tuple[str, str, str], color=ORANGE):
    """Quién, la apuesta en grande y, a la derecha, la cuota. quote: (título, cifra, pie)."""
    x, width = M + 352, W - 2 * M - 352 - 240
    _text(img, (x, 152), *_fit_size(who, (44, 38, 32, 28), width, 600), DIM)
    _text(img, (x, 232), *_fit_size(big, (108, 96, 84, 72, 60, 50), width, cond=True))
    _text(img, (x, 320), *_fit_size(unit, (60, 50, 42, 34, 28), width, 600, True))
    label, value, foot = quote
    _text(img, (W - M, 152), *_fit_size(label, (30, 26), 230, 500), DIM, "rm")
    _text(img, (W - M, 232), *_fit_size(value, (124, 108, 92, 76), 230, cond=True), color, "rm")
    _text(img, (W - M, 320), *_fit_size(foot, (34, 30, 26, 22), 230, 600), TXT, "rm")
    _rule(img, SPLIT)


def _bars(img, title: str, games: list[dict], stat: str, side: str, line: float, note: tuple = ()) -> bool:
    """Los últimos 10 partidos frente a la línea: en verde los que cumplen. False si no hay partidos que enseñar.
    note: (texto, color) a la derecha del título."""
    vals = [stat_value(g["stats"], stat) for g in games[:10]][::-1]
    if not vals:
        return False
    d, x1, top, bot = ImageDraw.Draw(img), 800, 458, 606
    space = x1 - M
    if note:
        _text(img, (x1, 412), note[0], _font(28, 600), note[1], "rm")
        space -= _font(28, 600).getlength(note[0]) + 20
    _text(img, (M, 412), *_fit_size(title, (32, 28, 24), space, 600))
    lo, hi = min(0, line, *vals), max(0, line, *vals)
    y = lambda v: bot - (bot - top) * (v - lo) / ((hi - lo) or 1)
    slot = (x1 - M) / max(len(vals), 6)
    for i, v in enumerate(vals):
        cx, ok = M + slot * (i + 0.5), hit(v, side, line)
        a, b = sorted((y(v), y(0)))
        a, b = (min(a, b - 6), b) if v >= 0 else (a, max(b, a + 6))
        d.rounded_rectangle((cx - slot * 0.38, a, cx + slot * 0.38, b), 5, fill=GREEN if ok else OFF)
        inside = v >= 0 and b - a >= 40
        ty = b - 20 if inside else a - 18  # las que bajan de cero, con el número encima: debajo lo pisa la línea
        _text(img, (cx, ty), _num(v), _font(30, cond=True), (13, 31, 21) if ok and inside else TXT, "mm")
    _rule(img, y(line), M, x1, ORANGE, 3)
    return True


def _facts(img, rows: list[tuple[str, str, tuple]]):
    """Las razones, abajo a la derecha: una por línea, con la cifra en grande."""
    x0, step = 850, 216 / len(rows)
    big, small = (44, 28) if len(rows) <= 3 else (36, 25)
    for i, (label, value, color) in enumerate(rows):
        y, f = 396 + step * (i + 0.5), _font(big, cond=True)
        _text(img, (W - M, y), value, f, color, "rm")
        _text(img, (x0, y), *_fit_size(label, (small, small - 3, 22), W - M - x0 - f.getlength(value) - 12, 500), DIM)
        if i < len(rows) - 1:
            _rule(img, y + step / 2, x0, width=1)


def _words(pick: dict) -> tuple[str, str, str]:
    """(quién, apuesta, de qué): "Jabari Smith Jr.", "Más de 12,5", "puntos"; en los de equipo, "Rockets – Raptors", "Raptors −5,5", "Hándicap"."""
    if pick.get("player"):
        side, line = pick.get("bet_side", pick["side"]), pick.get("bet_line", pick["line"])
        unit = "puntos, rebotes y asistencias" if pick["market"] == "player_points_rebounds_assists" else STAT_SHORT.get(pick["market"], pick["market"])
        return pick["player"]["name"], f"{'Menos' if side == 'under' else 'Más'} de {_num(line)}", unit
    names = [pick["game"][k]["name"] for k in (("away", "home") if pick["game"].get("sport") == "nba" else ("home", "away"))]
    unit = "" if pick["market"] == "h2h" else MARKETS.get(pick["market"], "")  # «Gana Raptors» ya lo dice todo
    return " – ".join(names), bet_text({**pick, "player": None}), unit


def hit_count(games: list[dict], stat: str, side: str, line: float, last: int = 10) -> tuple[int, int]:
    """(veces que lo ha cumplido, partidos) en los `last` últimos."""
    vals = [stat_value(g["stats"], stat) for g in games[:last]]
    return sum(hit(v, side, line) for v in vals), len(vals)


def _hits_title(games: list[dict], stat: str, side: str, line: float, whose: str = "") -> str:
    k, n = hit_count(games, stat, side, line)
    return f"{f'{whose} lo cumple' if whose else 'Lo cumple'} en {f'{k} de ' if k < n else ''}sus últimos {n} partidos"


def render_pick(pick: dict, photo=None, home_logo=None, away_logo=None, vip: bool = False) -> bytes:
    """Tarjeta del pick (1200x675): el partido, el jugador, la apuesta y la cuota en grande; debajo, sus últimos 10 partidos,
    las veces que lo cumple en los últimos 20, lo que dice la casa y hasta qué cuota vale. vip=True, en dorado.
    27/12: sin «Según Gipsy365 77 %»: salía muy por encima de lo que se acierta (alrededor del 60 %).

    Diseño elegido por el usuario el 20/12/2026. photo/home_logo/away_logo: imágenes PIL o None (notify/images.py).
    """
    from bet321.tracking import conservative_prob  # perezoso: tracking importa este módulo

    img, d = _canvas()
    if vip:
        d.rectangle((0, 0, W, 8), fill=GOLD)
    _header(img, vip=vip)
    _match(img, pick["game"], home_logo, away_logo)
    _subject(img, photo, (home_logo, away_logo))
    stake = f" · {units_text(pick['units'])}" if pick.get("units") else ""
    _bet(img, *_words(pick), ("Cuota", _num(pick["price"], 2), pick["bookmaker"] + stake), GOLD if vip else ORANGE)
    args = pick["games"], pick["stat"], pick["side"], pick["line"]
    _bars(img, _hits_title(*args, pick.get("chart_team") or ""), *args)
    k, n = hit_count(*args, 20)
    _facts(img, [(f"Últimos {n}", f"{k} de {n}", GREEN), ("Según la casa", _pct(pick["implied"]), TXT),
                 ("Vale hasta cuota", _num(1 / conservative_prob(pick), 2), TXT)])  # fmt: skip
    _footer(img, "+18 · Exclusivo Gipsy365 VIP · juegoseguro.es" if vip else LEGAL)
    return _png(img)


def render_vip_pick(pick: dict, photo=None, home_logo=None, away_logo=None) -> bytes:
    """Tarjeta VIP exclusiva, en dorado, para el canal privado de Telegram."""
    return render_pick(pick, photo=photo, home_logo=home_logo, away_logo=away_logo, vip=True)


def render_value(bet: dict, photo=None, home_logo=None, away_logo=None, games: list[dict] | None = None,
                 stat: str | None = None, error: bool = False) -> bytes:
    """Tarjeta de un aviso de value o de error de cuota: la misma que la de un pick, con el consenso de las casas.

    games/stat: los últimos partidos del jugador, cuando la apuesta es una prop.
    """
    img, _ = _canvas()
    _header(img)
    _match(img, bet["game"], home_logo, away_logo)
    _subject(img, photo, (home_logo, away_logo))
    label, color = ("Error de cuota", RED) if error else ("Cuota con valor", ORANGE)
    _bet(img, *_words(bet), (label, _num(bet["price"], 2), bet["bookmaker"]), color)
    args = games or [], stat, bet["side"], bet["line"]
    if not (stat and games and _bars(img, _hits_title(*args), *args)):  # mercados de partido: por qué la cuota tiene valor
        _text(img, (M, 424), "Por qué hay valor", _font(34, cond=True))
        for i, s in enumerate((f"El consenso de {bet['n_books']} casas marca una cuota justa de {_num(bet['fair_price'], 2)}.",
                               f"{bet['bookmaker']} la paga a {_num(bet['price'], 2)}.")):  # fmt: skip
            _text(img, (M, 482 + i * 46), *_fit_size(s, (32, 28, 24), 750, 500))
    _facts(img, [("Cuota justa", _num(bet["fair_price"], 2), TXT), ("Según la casa", _pct(1 / bet["price"]), TXT),
                 ("Ventaja", f"{bet['ev']:+.1%}".replace(".", ",").replace("%", " %"), GREEN)])  # fmt: skip
    _footer(img)
    return _png(img)


def render_fact(fact: dict, photo=None, home_logo=None, away_logo=None) -> bytes:
    """Dato de un jugador para X (1200x675), con la estructura de la tarjeta de pick: una media en grande y lo que la explica.
    Lo montan las respuestas de bajas y la racha del día (x_replies).

    fact: name, game, games, stat, side y line (como en un pick), value y unit (la media), sub, tag, big y big_sub (el panel de
    la derecha), tiles [(título, valor, bueno: bool | None)] y chart (título, nota y si es buena)."""
    img, _ = _canvas()
    _header(img)
    _match(img, fact["game"], home_logo, away_logo)
    _subject(img, photo, (home_logo, away_logo))
    _bet(img, fact["name"], f"{_num(fact['value'], 1)} {fact['unit']}", fact["sub"], (fact["tag"], fact["big"], fact["big_sub"]))
    title, note, good = fact["chart"]
    _bars(img, title, fact["games"], fact["stat"], fact["side"], fact["line"], (note, GREEN if good else RED))
    _facts(img, [(label, value, TXT if up is None else GREEN if up else RED) for label, value, up in fact["tiles"][:5]])
    _footer(img)
    return _png(img)


MONTHS = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
          "Noviembre", "Diciembre"]  # fmt: skip


def render_calendar(year: int, month: int, days: dict[int, float], total: float, title: str) -> bytes:
    """Calendario mensual PNG (lunes a domingo): cada día con picks, en verde o en rojo con sus unidades."""
    weeks = calendar.monthcalendar(year, month)
    cw, ch = 800, 700
    img, _ = _canvas(cw, ch)
    _header(img, title)
    _text(img, (M, 142), f"{MONTHS[month - 1]} {year}", _font(44, cond=True))
    _text(img, (cw - M, 142), _signed(total), _font(54, cond=True), GREEN if total >= 0 else RED, "rm")
    gap, top = 8, 218
    col = (cw - 2 * M - 6 * gap) / 7
    row = min(80, (ch - top - 62 - (len(weeks) - 1) * gap) / len(weeks))
    for i, wd in enumerate("LMXJVSD"):
        _text(img, (M + i * (col + gap) + col / 2, 196), wd, _font(22, 600), DIM, "mm")
    for r, week in enumerate(weeks):
        for i, day in enumerate(week):
            if not day:
                continue
            x, y, units = M + i * (col + gap), top + r * (row + gap), days.get(day)
            _box(img, (x, y, x + col, y + row), PANEL if not units else (27, 58, 41) if units > 0 else (66, 33, 36), 10)
            _text(img, (x + col / 2, y + row * (0.5 if units is None else 0.3)), str(day), _font(22, 600), DIM if units is None else TXT, "mm")
            if units is not None:
                s, f = _fit_size(_signed(units), (28, 24, 20), col - 8, cond=True)
                _text(img, (x + col / 2, y + row * 0.7), s, f, GREEN if units > 0 else RED if units < 0 else TXT, "mm")
    _footer(img, f"{eur10(total)} con 1 u = 10 € (ejemplo) · +18 · juegoseguro.es")
    return _png(img)


def _mark(img, cx: float, cy: float, result: str | None, r: int = 14):
    """Icono de resultado dibujado (la fuente no tiene emojis): ✓ en verde, ✗ en rojo o – en gris."""

    def paint(d, k):
        s = k * r / 14
        d.ellipse((0, 0, 2 * r * k - 1, 2 * r * k - 1), fill={"win": GREEN, "loss": RED}.get(result, OFF))
        strokes = {"win": [((-6, 0), (-2, 5), (7, -5))], "loss": [((-5, -5), (5, 5)), ((-5, 5), (5, -5))]}
        for pts in strokes.get(result, [((-6, 0), (6, 0))]):
            d.line([((x + 14) * s, (y + 14) * s) for x, y in pts], fill=BG, width=round(3 * s), joint="curve")

    x0, y0 = round(cx - r), round(cy - r)
    _smooth(img, (x0, y0, x0 + 2 * r, y0 + 2 * r), paint)


def render_summary(day_label: str, rows: list[tuple[str, str, float, float, float]]) -> bytes:
    """Resumen del día para X (1200x675): el total en grande, aciertos y fallos, y cada pick con su cuota y su resultado.

    rows: (resultado, apuesta, cuota, unidades, beneficio en unidades).
    """
    img, _ = _canvas()
    _header(img, f"Resumen del {day_label}")
    total = sum(r[4] for r in rows)
    won, lost = sum(r[0] == "win" for r in rows), sum(r[0] == "loss" for r in rows)
    staked = sum(r[3] for r in rows if r[0] in ("win", "loss"))
    big = _font(110, cond=True)
    _text(img, (M, 168), _signed(total), big, GREEN if total >= 0 else RED)
    x = M + big.getlength(_signed(total)) + 36
    _text(img, (x, 146), f"{won} aciertos y {lost} fallos", _font(40, cond=True))
    rate, roi = _pct(won / (won + lost) if won + lost else None), _pct(total / staked if staked else None, True)
    _text(img, (x, 194), f"Acierto {rate} · ROI {roi} · {eur10(total)} con 1 u = 10 €", _font(28, 500), DIM)
    _rule(img, 238)

    cols, top, bottom = 1 if len(rows) <= 6 else 2, 250, H - 58
    per = -(-len(rows) // cols)
    h = max(min(56, (bottom - top) / max(per, 1)), 26)
    shown = rows[: cols * int((bottom - top) // h)]  # shortcut: más de 28 picks en un día no caben; se cortan
    w = (W - 2 * M - 40 * (cols - 1)) / cols
    size = min(30, round(h * 0.68))
    f, fs = _font(size, 600, True), _font(min(26, round(h * 0.6)), 600, True)
    for i, (result, bet, price, _, profit) in enumerate(shown):
        x, y = M + (i // per) * (w + 40), top + (i % per + 0.5) * h
        _mark(img, x + 14, y, result, min(14, round(h * 0.34)))
        _text(img, (x + w, y), _signed(profit), f, GREEN if profit > 0 else RED if profit < 0 else DIM, "rm")
        _text(img, (x + w - 112, y), _num(price, 2), fs, DIM, "rm")
        _text(img, (x + 40, y), *_fit_size(bet, (size, size - 3, size - 6), w - 40 - 168, 600, True))
    _footer(img)
    return _png(img)


def _tiles(img, top: int, items: list[tuple[str, str]]):
    """Fila de cifras: etiqueta pequeña y valor grande, separadas por rayas."""
    w = (W - 2 * M) / len(items)
    for i, (label, value) in enumerate(items):
        x = M + i * w
        if i:
            ImageDraw.Draw(img).line([(x, top + 6), (x, top + 94)], fill=EDGE, width=2)
            x += 24
        _text(img, (x, top + 24), label, _font(26, 500), DIM)
        _text(img, (x, top + 70), *_fit_size(value, (48, 40, 34), w - 36, cond=True))


def render_balance(mine: dict, system: dict, title: str) -> bytes:
    """Balance de una persona (1200x675): su resultado, su banca y, abajo, todos los picks de la herramienta."""
    img, _ = _canvas()
    _header(img, f"{title} · {mine['name']}")
    main = mine["profit"] if mine["euros"] else mine["units"]
    s = f"{main:+.2f} €".replace(".", ",").replace("-", "−") if mine["euros"] else _signed(main)
    big = _font(116, cond=True)
    _text(img, (M, 172), s, big, GREEN if main >= 0 else RED)
    sub = (f"{_signed(mine['units'])} · " if mine["euros"] else "") + f"ROI {_pct(mine['roi'], True)}"
    _text(img, (M + big.getlength(s) + 32, 184), sub, _font(34, 600), DIM)
    tiles = [("Apostadas", str(mine["picks"])), ("Ganadas y perdidas", f"{mine['won']} - {mine['lost']}")]
    if mine["euros"]:
        tiles += [("Banca", _money(mine["bank"])), ("Unidad", _money(mine["unit"]))]
    else:
        tiles += [("Pendientes", str(mine["pending"]))]
    _tiles(img, 256, tiles)
    _rule(img, SPLIT)
    decided = system["won"] + system["lost"]
    _text(img, (M, 410), "Todos los picks de Gipsy365", _font(34, cond=True))
    _tiles(img, 442, [
        ("Aciertos y fallos", f"{system['won']} - {system['lost']}"),
        ("Acierto", _pct(system["won"] / decided if decided else None)),
        ("Unidades", _signed(system["units"])),
        ("Batieron al cierre", f"{system['clv_beat']} de {system['clv_n']}" if system["clv_n"] else "-"),
    ])  # fmt: skip
    plan = "1 u = 1 % de la banca del lunes · Kelly 1/4 · tope 10 % al día" if mine["euros"] else "Solo unidades · 1 u = 1 % de tu banca"
    _text(img, (M, 588), plan, _font(26, 500), DIM)
    _footer(img)
    return _png(img)


def render_pick_list(title: str, rows: list[dict]) -> bytes:
    """Resumen de los picks del día para X: foto, apuesta, cuota, casa y unidades; sin estadísticas.

    rows: {"photo": imagen PIL o None, "bet": texto, "price": cuota, "bookmaker": casa, "units": unidades}.
    """
    row_h, top, r0 = 110, 150, 44
    img, _ = _canvas(W, top + row_h * len(rows) + 60)
    _header(img, title)
    x = M + 2 * r0 + 24
    for label, at, anchor in (("Apuesta", x, "lm"), ("Cuota", 960, "rm"), ("Stake", W - M, "rm")):
        _text(img, (at, 126), label, _font(24, 500), DIM, anchor)
    for i, r in enumerate(rows):
        cy = top + (i + 0.5) * row_h
        if i:
            _rule(img, top + i * row_h, width=1)
        ph = r.get("photo")
        _circle(img, _head_crop(ph) if ph is not None and r.get("face") else ph, M + r0, cy, r0)
        _text(img, (x, cy - 18), *_fit_size(r["bet"], (36, 32, 28), 840 - x, cond=True))
        _text(img, (x, cy + 22), r["bookmaker"], _font(26, 500), DIM)
        _text(img, (960, cy), _num(r["price"], 2), _font(52, cond=True), ORANGE, "rm")
        _text(img, (W - M, cy), units_text(r["units"]) if r.get("units") else "-", _font(36, cond=True), TXT, "rm")
    _footer(img)
    return _png(img)


COMBO_STAKE = 10  # el retorno se enseña para 10 €, como en el balance (1 u = 10 €)


def render_combo(title: str, date_label: str, legs: list[dict], book: str = "Winamax", price: float | None = None) -> bytes:
    """Combinada "fun bet" en un solo boleto: las fotos unidas por una línea verde que baja y gira hacia el pie.

    Sin price es el borrador (el pie manda a montarla en la casa); con price, la final con la cuota total y el retorno
    para 10 €. legs: {"name", "bet", "price", "home", "away", "photo", "home_logo", "away_logo"} (imágenes PIL o None)
    y, si se sabe, "rates" ({"L5": [aciertos, partidos], ...}) y "prob" (para la cuota estimada).
    """
    final = price is not None
    row_h, r0, top = 112 if len(legs) <= 6 else 98, 42, 190  # con muchas selecciones, más juntas
    bottom = top + row_h * len(legs)
    img, d = _canvas(W, bottom + (170 if final else 96) + 62)
    _header(img, title)
    _text(img, (M, 136), f"Combinada de {len(legs)} · {date_label}", _font(36, cond=True))
    hx, ex = 830, 980  # columnas: últimos partidos y cuota estimada
    for label, x, anchor in (("Últimos 10", hx, "mm"), ("Estimada", ex, "mm"), (book, W - M, "rm")):
        _text(img, (x, 168), label, _font(22, 500), DIM, anchor)
    px, ys = M + r0, [top + (i + 0.5) * row_h for i in range(len(legs))]
    ay = bottom + (108 if final else 52)  # altura de la flecha: la cuota total o "Móntala en"
    d.line([(px, ys[0]), (px, ay), (px + 40, ay)], fill=GREEN, width=5, joint="curve")
    d.polygon([(px + 38, ay - 10), (px + 54, ay), (px + 38, ay + 10)], fill=GREEN)
    x = px + r0 + 24
    for i, leg in enumerate(legs):
        cy, photo = ys[i], leg.get("photo")
        if i:
            _rule(img, top + i * row_h, x, width=1)
        _circle(img, _head_crop(photo) if photo is not None else None, px, cy, r0)
        _text(img, (x, cy - 20), *_fit_size(leg["bet"], (40, 36, 32, 28), 400, cond=True))
        _text(img, (x, cy + 22), *_fit_size(leg["name"], (28, 25, 22), 400, 500), DIM)
        _paste(img, leg.get("home_logo"), 620, cy, 44)
        _paste(img, leg.get("away_logo"), 720, cy, 44)
        _text(img, (670, cy), "–", _font(24, 500), DIM, "mm")
        rates = leg.get("rates") or {}
        if (r := rates.get("L10") or rates.get("L5")) and r[1]:  # por qué puede salir: cuántas veces lo ha hecho
            _text(img, (hx, cy), f"{r[0]}/{r[1]}", _font(38, cond=True), GREEN if r[0] / r[1] >= 0.6 else TXT, "mm")
        if leg.get("prob"):  # la cuota que le darían nuestras estadísticas, como en los picks
            _text(img, (ex, cy), _num(1 / leg["prob"], 2), _font(38, cond=True), DIM, "mm")
        if leg.get("price"):  # en un MyMatch Winamax solo da la cuota del partido, no la de cada selección
            _text(img, (W - M, cy), _num(leg["price"], 2), _font(46, cond=True), TXT, "rm")
    _rule(img, bottom, x, fill=GREEN)
    if final:  # la cuota que dio la casa al montarla; nunca la multiplicación de las cuotas sueltas
        _text(img, (x, bottom + 36), "Cuota total", _font(28, 500), DIM)
        _text(img, (x, ay), _num(price, 2), _font(92, cond=True), ORANGE)
        _text(img, (W - M, bottom + 36), f"Retorno con {COMBO_STAKE} €", _font(28, 500), DIM, "rm")
        _text(img, (W - M, ay), _money(COMBO_STAKE * price), _font(72, cond=True), TXT, "rm")
    else:  # Winamax recalcula la cuota al montarla (cuotas que se mueven): aquí no se promete ninguna
        _text(img, (x, ay), f"Móntala en {book}", _font(38, cond=True), ORANGE)
        _text(img, (W - M, ay), "La cuota final la da la casa", _font(28, 500), DIM, "rm")
    _footer(img, "+18 · Apuesta de diversión, sin análisis · juegoseguro.es")
    return _png(img)


def vip_heat(rates: dict) -> dict:
    """Racha en 3 niveles (1 normal, 2 alta, 3 muy alta): con la cifra exacta y la cuota se podría buscar el pick en Props.
    La usan la web (web_export) y el aviso del canal gratis."""
    level = lambda h, n: 3 if h / n >= 0.9 else 2 if h / n >= 0.75 else 1
    return {k: level(*rates[k]) for k in ("L5", "L10", "L20") if k in rates and rates[k][1]}


VIP_STREAK = {1: "Racha buena", 2: "Racha alta", 3: "Racha muy alta"}


def render_vip_teaser(pick: dict) -> bytes:
    """Aviso del pick VIP para el canal gratis (1200x675), como la tarjeta bloqueada de la web: silueta con «?»,
    deporte, nombre borroso, racha por niveles y la cuota en grande. Sin jugador, mercado, casa ni hora (se adivinaría)."""
    img, d = _canvas()
    d.rectangle((0, 0, W, 8), fill=GOLD)
    _header(img, f"Pick VIP de {'NBA' if pick['game']['sport'] == 'nba' else 'fútbol'}", vip=True)

    def silhouette(dr, k):  # cabeza y hombros, apoyados en la raya como la foto de un pick
        dr.ellipse((108 * k, 10 * k, 212 * k, 134 * k), fill=OFF)
        dr.ellipse((20 * k, 150 * k, 300 * k, 450 * k), fill=OFF)

    bottom, cx, x = 570, M + 152, M + 352
    _smooth(img, (cx - 160, bottom - 320, cx + 160, bottom), silhouette)
    _text(img, (cx, bottom - 88), "?", _font(150, cond=True), GOLD, "mm")
    _rule(img, bottom)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((x, 180), "Jugador secreto", font=_font(72, cond=True), fill=TXT, anchor="lm")
    blurred = layer.filter(ImageFilter.GaussianBlur(9))
    img.alpha_composite(blurred)
    img.alpha_composite(blurred)  # dos veces: borroso pero se ve que hay un nombre
    if heat := vip_heat({k: [h, n] for k, h, n, *_ in pick.get("rates") or []}):
        _text(img, (x, 264), VIP_STREAK[max(heat.values())], _font(40, cond=True), GREEN)
        for i, k in enumerate(("L5", "L10", "L20")):
            top = 504 - 190 * {1: 0.45, 2: 0.75, 3: 1.0}[heat.get(k, 1)]
            d.rounded_rectangle((x + i * 96, top, x + i * 96 + 76, 504), 6, fill=GREEN)
            _text(img, (x + i * 96 + 38, 534), f"Últ. {k[1:]}", _font(24, 600), DIM, "mm")
    _text(img, (W - M, 180), "Cuota", _font(34, 500), DIM, "rm")
    _text(img, (W - M, 290), _num(pick["price"], 2), _font(170, cond=True), GOLD, "rm")
    _box(img, (W - M - 300, 436, W - M, 504), GOLD, 34)
    _text(img, (W - M - 150, 470), "Verlo en el VIP", _font(32), BG, "mm")
    _footer(img)
    return _png(img)

"""Tarjeta PNG para los avisos de value: datos de la apuesta y, en props, los últimos partidos frente a la línea."""

import calendar
import io
import math
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from bet321.notify.discord import BOOK_COLORS, LEAGUES, MARKETS, PROPS, STAT_SHORT, bet_text, eur10, match, units_text

W, H_BASE, H_CHART = 1000, 330, 300
BG, PANEL, BORDER = (15, 23, 42), (30, 41, 59), (51, 65, 85)
TEXT, MUTED, GREEN, RED, BLUE = (241, 245, 249), (148, 163, 184), (34, 197, 94), (239, 68, 68), (96, 165, 250)
FONTS = Path("C:/Windows/Fonts")
MADRID = ZoneInfo("Europe/Madrid")
# suma de claves como en la web (props.ts): una clave que falta cuenta como 0
SUMS = {"pra": ("pts", "reb", "ast"), "cards": ("yellow", "red")}


def _font(size: int, bold: bool = False):
    try:
        return ImageFont.truetype(str(FONTS / ("segoeuib.ttf" if bold else "segoeui.ttf")), size)
    except OSError:  # fuera de Windows (tests en otro PC)
        return ImageFont.load_default(size)


def stat_value(stats: dict, key: str) -> float:
    return sum(stats.get(k) or 0 for k in SUMS.get(key, (key,)))


def hit(value: float, side: str, line: float) -> bool:
    return value < line if side == "under" else value > line


def _tile(d: ImageDraw.ImageDraw, x: int, y: int, w: int, title: str, value: str, sub: str, color=TEXT, edge=BORDER):
    d.rounded_rectangle((x, y, x + w, y + 120), 14, fill=PANEL, outline=edge, width=2)
    d.text((x + 18, y + 14), title.upper(), font=_font(15, True), fill=MUTED)
    d.text((x + 18, y + 36), value, font=_font(44, True), fill=color)
    d.text((x + 18, y + 92), sub, font=_font(16), fill=MUTED)


def _chart(d: ImageDraw.ImageDraw, top: int, values: list[tuple[str, float]], side: str, line: float):
    """values: [(etiqueta, valor)] del más antiguo al más nuevo."""
    left, right, bottom = 60, W - 40, top + H_CHART - 100
    nums = [v for _, v in values] + [line, 0]
    lo, hi = min(nums), max(nums)
    plot_bot = bottom - (26 if lo < 0 else 0)  # sitio para las cifras de las barras negativas (márgenes de equipo)
    y_of = lambda v: plot_bot - (plot_bot - top - 30) * (v - lo) / ((hi - lo) * 1.1 or 1)
    zero = y_of(0)
    slot = (right - left) / len(values)
    for i, (label, v) in enumerate(values):
        x0 = left + i * slot + slot * 0.18
        x1 = x0 + slot * 0.64
        y0, y1 = sorted((y_of(v), zero))
        d.rounded_rectangle((x0, min(y0, y1 - 4), x1, y1), 6, fill=GREEN if hit(v, side, line) else RED)
        if v < 0:
            d.text(((x0 + x1) / 2, y_of(v) + 6), f"{v:g}", font=_font(18, True), fill=TEXT, anchor="ma")
        else:
            d.text(((x0 + x1) / 2, y_of(v) - 6), f"{v:g}", font=_font(18, True), fill=TEXT, anchor="mb")
        d.text(((x0 + x1) / 2, bottom + 10), label, font=_font(14), fill=MUTED, anchor="ma", align="center")
    y = y_of(line)
    for x in range(left, right, 14):  # línea discontinua
        d.line((x, y, x + 7, y), fill=TEXT, width=2)
    d.text((left - 10, y), f"{line:g}".replace(".", ","), font=_font(15, True), fill=TEXT, anchor="rm")


def render(bet: dict, games: list[dict] | None = None, stat: str | None = None) -> bytes:
    """games: partidos del jugador del más nuevo al más antiguo (como /api/players/{id}/games)."""
    values = [((f"{datetime.fromisoformat(g['date']).astimezone(MADRID):%d/%m}\n"
               f"{'' if g['home'] else '@'}{g['opponent']['short_name'][:10]}"), stat_value(g["stats"], stat))
              for g in reversed(games or [])] if stat else []  # fmt: skip
    img = Image.new("RGB", (W, H_BASE + (H_CHART if values else 0)), BG)
    d = ImageDraw.Draw(img)
    game = bet["game"]
    start = datetime.fromisoformat(game["start_time"]).astimezone(MADRID)
    title = bet["player"]["name"] if bet["player"] else match(game)
    d.text((40, 28), title, font=_font(40, True), fill=TEXT)
    d.text((40, 82), f"{bet['label']} · {PROPS.get(bet['market']) or MARKETS.get(bet['market'], bet['market'])}", font=_font(24, True), fill=BLUE)
    where = f"{match(game)} · " if bet["player"] else ""  # sin jugador el partido ya es el título
    d.text((40, 118), f"{where}{LEAGUES.get(game['league'], game['league'])} · {start:%d/%m %H:%M}",
           font=_font(18), fill=MUTED)
    d.rounded_rectangle((W - 230, 30, W - 40, 72), 21, fill=(22, 101, 52))
    d.text((W - 135, 51), "VALOR DETECTADO", font=_font(16, True), fill=TEXT, anchor="mm")

    tw = (W - 80 - 3 * 16) // 4
    tiles = [("Cuota", f"{bet['price']:.2f}", bet["bookmaker"], TEXT, BLUE),
             ("Cuota justa", f"{bet['fair_price']:.2f}", f"media de {bet['n_books']} casas", TEXT, BORDER),
             ("Prob. estimada", f"{1 / bet['fair_price']:.1%}", f"la casa: {1 / bet['price']:.1%}", TEXT, BORDER),
             ("Valor (EV)", f"{bet['ev']:+.1%}", "ventaja estimada", GREEN, GREEN)]  # fmt: skip
    for i, (t, v, sub, color, edge) in enumerate(tiles):
        _tile(d, 40 + i * (tw + 16), 170, tw, t, v, sub, color, edge)

    if values:
        hits = sum(hit(v, bet["side"], bet["line"]) for _, v in values)
        d.text((40, H_BASE + 6), f"Últimos {len(values)} partidos", font=_font(18, True), fill=MUTED)
        d.text((W - 40, H_BASE + 6), f"{hits}/{len(values)} cumplen la apuesta", font=_font(18, True),
               fill=GREEN if hits * 2 > len(values) else RED, anchor="ra")
        _chart(d, H_BASE + 40, values, bet["side"], bet["line"])
    return _png(img)



# --- Tarjeta de pick y calendario: estilo neón de Gipsy365 (Orbitron para lo grande, Rajdhani para los datos) ---

APP = "GIPSY365"
FONT_DIR = Path(__file__).parent / "fonts"
BG_IN, BG_OUT = (20, 24, 38), (7, 8, 13)
N_PANEL = (15, 19, 32, 235)
ORANGE, ORANGE_CORE = (255, 138, 42), (255, 226, 196)
N_GREEN, N_GREEN_CORE = (57, 255, 138), (214, 255, 230)
N_AMBER, N_AMBER_CORE = (255, 190, 40), (255, 240, 200)
N_RED, N_RED_CORE = (255, 64, 96), (255, 214, 222)
EDGE, EDGE_CORE = (70, 80, 112), (150, 160, 195)
DIM, TXT = (128, 136, 160), (225, 230, 240)


@lru_cache
def _nfont(size: int, style: str = "Bold"):
    """Grande (>= 30) o "Condensed" -> Orbitron; pequeña -> Rajdhani (escalas de la referencia aprobada)."""
    if size >= 30 or "Condensed" in style:
        f = ImageFont.truetype(str(FONT_DIR / "Orbitron[wght].ttf"), int(size * 0.78))
        f.set_variation_by_name("Bold")
        return f
    weight = style if style in ("Bold", "SemiBold") else "Regular"
    return ImageFont.truetype(str(FONT_DIR / f"Rajdhani-{weight}.ttf"), int(size * 1.15))


def _clean(s: str) -> str:
    """Quita glifos que las fuentes no tienen o que se ven mal: menos largo -> guion corto, sin "º"."""
    return s.replace("−", "-").replace("º", "")


def _num(x: float) -> str:
    return f"{x:g}".replace(".", ",")


def _background(w: int, h: int) -> Image.Image:
    mask = Image.radial_gradient("L").resize((w, h))
    return Image.composite(Image.new("RGB", (w, h), BG_OUT), Image.new("RGB", (w, h), BG_IN), mask).convert("RGBA")


def _neon(img, draw_fn, color, core=None, wide=14, near=4, core_w=None):
    """Halo doble (desenfoque ancho + cercano) bajo el trazo y, encima, un alma más clara."""
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw_fn(ImageDraw.Draw(layer), color, None)
    box = layer.getbbox()
    if not box:
        return
    pad = 3 * wide  # solo se desenfoca la zona dibujada (mucho más rápido, mismo resultado)
    box = (max(box[0] - pad, 0), max(box[1] - pad, 0), min(box[2] + pad, img.width), min(box[3] + pad, img.height))
    part = layer.crop(box)
    halo = Image.alpha_composite(part.filter(ImageFilter.GaussianBlur(wide)), part.filter(ImageFilter.GaussianBlur(near)))
    img.alpha_composite(halo, box[:2])
    img.alpha_composite(halo, box[:2])
    img.alpha_composite(part, box[:2])
    if core:
        c = Image.new("RGBA", img.size, (0, 0, 0, 0))
        draw_fn(ImageDraw.Draw(c), core, core_w)
        img.alpha_composite(c)


def _ntext(img, xy, s, f, color, core, anchor="la", wide=12, near=4):
    _neon(img, lambda d, c, _: d.text(xy, s, font=f, fill=c, anchor=anchor), color, core, wide, near)


def _text(img, xy, s, f, fill=TXT, anchor="la"):
    ImageDraw.Draw(img).text(xy, s, font=f, fill=fill, anchor=anchor)


def _panel(img, box, color=EDGE, core=EDGE_CORE, radius=18, wide=9, near=3):
    ImageDraw.Draw(img).rounded_rectangle(box, radius, fill=N_PANEL)
    _neon(img, lambda d, c, cw: d.rounded_rectangle(box, radius, outline=c, width=cw or 3), color, core, wide, near, 1)


def _logo(img, cx, cy, r, alpha=255):
    """El balón con la gráfica del icono del servidor (mismo dibujo, a escala)."""
    k = r / 300  # el icono está dibujado con radio 300 en 1024 px
    w = max(2, int(18 * k))
    pt = lambda x, y: (cx + (x - 512) * k, cy + (y - 512) * k)  # noqa: E731

    def ball(d, c, cw):
        c = c if len(c) == 4 else c + (alpha,)
        lw = cw or w
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=c, width=lw)
        d.line([pt(512, 212), pt(512, 812)], fill=c, width=lw)
        d.line([pt(212, 512), pt(812, 512)], fill=c, width=lw)
        # costuras laterales como en el icono: pegadas al borde y tocando el círculo arriba y abajo
        d.arc((cx - r * 1.89, cy - r * 0.9, cx - r * 0.49, cy + r * 0.9), -48, 48, fill=c, width=lw)
        d.arc((cx + r * 0.49, cy - r * 0.9, cx + r * 1.89, cy + r * 0.9), 132, 228, fill=c, width=lw)

    def chart(d, c, cw):
        c = c if len(c) == 4 else c + (alpha,)
        lw = cw or int(w * 1.2)
        d.line([pt(250, 690), pt(420, 560), pt(540, 630), pt(770, 380)], fill=c, width=lw, joint="curve")
        d.line([pt(660, 380), pt(770, 380), pt(770, 490)], fill=c, width=lw, joint="curve")

    if alpha < 255:  # marca de agua: sin alma ni doble brillo
        layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
        dd = ImageDraw.Draw(layer)
        ball(dd, ORANGE, None)
        chart(dd, N_GREEN, None)
        img.alpha_composite(layer.filter(ImageFilter.GaussianBlur(2)))
        return
    _neon(img, ball, ORANGE, ORANGE_CORE, 10, 3, max(1, w // 3))
    _neon(img, chart, N_GREEN, N_GREEN_CORE, 10, 3, max(1, w // 3))


def _fit(d: ImageDraw.ImageDraw, text: str, font, width: float) -> str:
    """Recorta con "…" lo que no cabe en width píxeles."""
    if d.textlength(text, font=font) <= width:
        return text
    while text and d.textlength(text + "…", font=font) > width:
        text = text[:-1]
    return text.rstrip() + "…"


def _fit_size(d: ImageDraw.ImageDraw, text: str, sizes, width: float, style: str = "Bold"):
    """La fuente más grande (de sizes) con la que text cabe; si ni la menor, recorta."""
    for size in sizes:
        font = _nfont(size, style)
        if d.textlength(text, font=font) <= width:
            return text, font
    return _fit(d, text, font, width), font


def _book_colors(book: str):
    colors = BOOK_COLORS.get(book)
    if not colors:
        return EDGE, EDGE_CORE
    c = colors[0] if sum(colors[0]) > 150 else colors[1]  # Betway y bwin tienen fondo negro: su neón es el color del texto
    return c, tuple(v + (255 - v) * 4 // 5 for v in c)


def _rate_colors(p: float | None):
    if p is None:
        return EDGE, EDGE_CORE
    return (N_GREEN, N_GREEN_CORE) if p >= 0.6 else (N_AMBER, N_AMBER_CORE) if p >= 0.5 else (N_RED, N_RED_CORE)


WATERMARK_ALPHA = 18  # de 255: se nota si alguien copia la imagen, pero se lee todo


def _watermark(img: Image.Image) -> Image.Image:
    """Logo y GIPSY365 semitransparentes en diagonal (de abajo a la izquierda a arriba a la derecha), en el centro."""
    W, H = img.size
    size = max(40, int(min(W, H) * 0.17))
    font = _nfont(int(size / 0.78))  # Orbitron a `size` px
    side = int((W**2 + H**2) ** 0.5)
    layer = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    text_w = d.textlength(APP, font=font)
    r = int(size * 0.55)
    x0 = (side - (text_w + 2 * r + size * 0.4)) / 2
    _logo(layer, int(x0 + r), side // 2, r, alpha=WATERMARK_ALPHA + 12)
    d.text((x0 + 2 * r + size * 0.4, side / 2), APP, font=font, fill=(255, 255, 255, WATERMARK_ALPHA), anchor="lm")
    layer = layer.rotate(math.degrees(math.atan2(H, W)), resample=Image.BICUBIC)
    out = img.convert("RGBA")
    out.alpha_composite(layer.crop(((side - W) // 2, (side - H) // 2, (side - W) // 2 + W, (side - H) // 2 + H)))
    return out


def _png(img: Image.Image) -> bytes:
    """Todas las imágenes de Gipsy365 salen por aquí: con la marca de agua."""
    buf = io.BytesIO()
    _watermark(img).convert("RGB").save(buf, "PNG")
    return buf.getvalue()


def _circle_photo(img, photo, cx: int, cy: int, r: int):
    """Foto (o escudo) recortada en círculo con aro neón naranja; sin foto, el logo de Gipsy365."""
    if photo is not None:
        w, h = photo.size
        side = min(w, h)
        sq = photo.crop(((w - side) // 2, 0, (w + side) // 2, side)).resize((2 * r, 2 * r), Image.LANCZOS)
        mask = Image.new("L", (2 * r, 2 * r), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, 2 * r - 1, 2 * r - 1), fill=255)
        disc = Image.new("RGBA", (2 * r, 2 * r), (24, 28, 44, 255))
        disc.alpha_composite(sq)
        img.paste(disc, (cx - r, cy - r), mask)
    else:
        _logo(img, cx, cy, int(r * 0.62))
    _neon(img, lambda d, c, cw: d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=c, width=cw or 5), ORANGE, ORANGE_CORE, 10, 3, 2)


def _paste_logo(img, logo, cx: float, cy: float, size: int):
    if logo is not None:
        logo = logo.copy()
        logo.thumbnail((size, size), Image.LANCZOS)
        img.alpha_composite(logo, (int(cx - logo.width / 2), int(cy - logo.height / 2)))


def render_pick(pick: dict, photo=None, home_logo=None, away_logo=None) -> bytes:
    """Tarjeta del pick (1200x675, 16:9 para X): partido con escudos, foto, apuesta, cuota de la casa en grande,
    lo que dice la casa en naranja y lo que dicen nuestras estadísticas en verde, y los últimos 10 partidos.

    Diseño elegido por el usuario el 01/12/2026. photo/home_logo/away_logo: imágenes PIL o None (notify/images.py).
    """
    W, H, m = 1200, 675, 44
    img = _background(W, H)
    d = ImageDraw.Draw(img)
    game, player = pick["game"], pick["player"]
    start = datetime.fromisoformat(game["start_time"]).astimezone(MADRID)
    _logo(img, m + 22, 50, 22)
    _ntext(img, (m + 56, 50), APP, _nfont(34), ORANGE, ORANGE_CORE, "lm", wide=6, near=2)

    # el partido arriba a la derecha, con los escudos: la gente busca primero el partido
    x0 = 400  # grande y en dos líneas (equipos; fecha y hora) para que no se corte
    _panel(img, (x0, 16, W - m, 104), EDGE, EDGE_CORE, 16, wide=6, near=2)
    _paste_logo(img, home_logo, x0 + 46, 60, 62)
    _paste_logo(img, away_logo, W - m - 46, 60, 62)
    mid = x0 + (W - m - x0) / 2
    vs = _clean(f"{game['home']['short_name']} vs {game['away']['short_name']}").upper()
    s, f = _fit_size(d, vs, (32, 28, 24, 20), W - m - x0 - 190)
    _text(img, (mid, 46), s, f, TXT, "mm")
    _text(img, (mid, 82), f"{start:%d/%m · %H:%M}", _nfont(21, "SemiBold"), ORANGE, "mm")

    # foto, quién y la apuesta
    _circle_photo(img, photo, m + 105, 215, 105)
    nx = m + 240
    who = player["name"] if player else (pick.get("chart_team") or pick.get("title") or match(game))
    s, f = _fit_size(d, _clean(who).upper(), (46, 40, 34), 520)
    _ntext(img, (nx, 160), s, f, ORANGE, ORANGE_CORE, "lm")
    bet = _clean(bet_text(pick))
    if player:  # el nombre ya va encima: "+13,5 PUNTOS"
        bet = f"{bet.split(' ', 1)[0]} {STAT_SHORT.get(pick['market'], pick['market'])}"
    s, f = _fit_size(d, bet.upper(), (64, 56, 48, 40), 520, "Bold Condensed")
    _ntext(img, (nx, 232), s, f, N_GREEN, N_GREEN_CORE, "lm", wide=14, near=4)
    sub = ("MENOS DE LA LÍNEA" if pick["side"] == "under" else "MÁS DE LA LÍNEA") if player else MARKETS.get(pick["market"], "").upper()
    _text(img, (nx + 2, 282), sub, _nfont(19, "SemiBold"), DIM, "lm")

    # la cuota de la casa en grande, con el nombre de la casa en sus colores
    bc, bcore = _book_colors(pick["bookmaker"])
    _panel(img, (830, 120, W - m, 290), N_GREEN, N_GREEN_CORE, 18)
    cx = 830 + (W - m - 830) / 2
    _text(img, (cx, 148), "CUOTA", _nfont(17, "SemiBold"), DIM, "mm")
    _ntext(img, (cx, 205), f"{pick['price']:.2f}".replace(".", ","), _nfont(66), N_GREEN, N_GREEN_CORE, "mm", wide=12, near=4)
    s, f = _fit_size(d, _clean(pick["bookmaker"]).upper(), (30, 26, 22), W - m - 860, "Bold Condensed")
    _ntext(img, (cx, 262), s, f, bc, bcore, "mm", wide=6, near=2)

    # naranja: lo que dice la casa (y la cuota que "debería" pagar); verde: nuestras estadísticas y el stake
    units = pick.get("units")
    tiles = [("CUOTA SEGÚN ESTADÍSTICAS", f"{1 / pick['prob']:.2f}".replace(".", ","), ORANGE, ORANGE_CORE),
             ("PROB. CASA", f"{pick['implied']:.0%}", ORANGE, ORANGE_CORE),
             ("PROB. ESTADÍSTICA", f"{pick['prob']:.0%}", N_GREEN, N_GREEN_CORE),
             ("STAKE", units_text(units).upper() if units else "-", N_GREEN, N_GREEN_CORE)]  # fmt: skip
    tw = (W - 2 * m - 3 * 16) / 4
    for i, (label, value, c, core) in enumerate(tiles):
        x0 = m + i * (tw + 16)
        _panel(img, (x0, 335, x0 + tw, 435), c, core, 14, wide=6, near=2)
        f = _nfont(16, "SemiBold")
        _text(img, (x0 + tw / 2, 358), _fit(d, label, f, tw - 20), f, DIM, "mm")
        _ntext(img, (x0 + tw / 2, 405), value, _nfont(46), c, core, "mm", wide=8, near=3)

    # los últimos 10 partidos frente a la línea
    games10 = pick["games"][:10][::-1]
    vals = [stat_value(g["stats"], pick["stat"]) for g in games10]
    if vals:
        hits = [hit(v, pick["side"], pick["line"]) for v in vals]
        whose = f" DE {pick['chart_team'].upper()}" if pick.get("chart_team") else ""
        f = _nfont(18, "SemiBold")
        _text(img, (m, 470), _fit(d, _clean(f"ÚLTIMOS {len(vals)} PARTIDOS{whose}"), f, 800), f, DIM, "lm")
        c, core = (N_GREEN, N_GREEN_CORE) if sum(hits) * 2 > len(hits) else (N_RED, N_RED_CORE)
        _ntext(img, (W - m, 470), f"{sum(hits)}/{len(hits)} CUMPLEN", _nfont(22), c, core, "rm", wide=5, near=2)
        top, bot = 500, 606
        lo, hi = min(vals + [pick["line"], 0]), max(vals + [pick["line"], 0])
        span = (hi - lo) * 1.15 or 1
        y_of = lambda v: bot - (bot - top) * (v - lo) / span  # noqa: E731
        zero, slot = y_of(0), (W - 2 * m - 40) / len(vals)
        for i, (v, ok, g) in enumerate(zip(vals, hits, games10)):
            x = m + 40 + slot * (i + 0.5)
            y0, y1 = (min(y_of(v), zero - 6), zero) if v >= 0 else (zero, max(y_of(v), zero + 6))
            d.rounded_rectangle((x - slot * 0.3, y0, x + slot * 0.3, y1), 4, fill=N_GREEN if ok else N_RED)
            d.text((x, y0 - 6) if v >= 0 else (x, y1 + 4), _num(v), font=_nfont(18, "Bold"), anchor="ms" if v >= 0 else "mt",
                   fill=TXT)  # fmt: skip
            f = _nfont(14, "SemiBold")
            _text(img, (x, bot + 22), _fit(d, f"{'' if g['home'] else '@'}{g['opponent']['short_name']}", f, slot - 4), f, DIM, "mm")
        ly = y_of(pick["line"])
        for xs in range(m + 40, W - m, 14):
            d.line([(xs, ly), (xs + 7, ly)], fill=ORANGE, width=2)
        _text(img, (m + 30, ly), _num(pick["line"]), _nfont(17, "Bold"), ORANGE, "rm")
    _text(img, (W / 2, H - 14), "+18 · No es una recomendación de apuesta · jugarbien.es", _nfont(15, "Regular"), DIM, "mm")
    return _png(img)


MONTHS = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
          "Noviembre", "Diciembre"]  # fmt: skip


def _signed(units: float) -> str:
    units = round(units, 2)  # sumas de flotantes: 4,2 y no 4,2000001
    return ("+" if units > 0 else "-" if units < 0 else "") + units_text(abs(units))


def render_calendar(year: int, month: int, days: dict[int, float], total: float, title: str) -> bytes:
    """Calendario mensual PNG (lunes a domingo): cada día con picks con borde neón verde/rojo/gris y sus unidades."""
    cw, ch, m = 800, 700, 40
    weeks = calendar.monthcalendar(year, month)
    img = _background(cw, ch)
    d = ImageDraw.Draw(img)
    _logo(img, m + 20, 44, 20)
    _ntext(img, (m + 52, 44), APP, _nfont(30), ORANGE, ORANGE_CORE, "lm", wide=6, near=2)
    _text(img, (cw - m, 44), title.upper(), _nfont(16, "SemiBold"), DIM, "rm")
    _text(img, (m, 112), f"{MONTHS[month - 1]} {year}", _nfont(40), TXT, "lm")
    c, core = (N_GREEN, N_GREEN_CORE) if total >= 0 else (N_RED, N_RED_CORE)
    _ntext(img, (cw - m, 102), _signed(total), _nfont(40), c, core, "rm", wide=6, near=2)
    _text(img, (cw - m, 140), f"{eur10(total)} · ejemplo: bank de 1.000 € (1 u = 10 €)", _nfont(18, "SemiBold"), DIM, "rm")

    gap, top = 8, 190
    col = (cw - 2 * m - 6 * gap) / 7
    row = min(84, (ch - top - m - (len(weeks) - 1) * gap) / len(weeks))
    for i, wd in enumerate("LMXJVSD"):
        _text(img, (m + i * (col + gap) + col / 2, 165), wd, _nfont(16, "SemiBold"), DIM, "mm")
    for r, week in enumerate(weeks):
        for i, day in enumerate(week):
            if not day:
                continue
            x, y = m + i * (col + gap), top + r * (row + gap)
            if day in days:
                units = days[day]
                c, core = (N_GREEN, N_GREEN_CORE) if units > 0 else (N_RED, N_RED_CORE) if units < 0 else (EDGE, EDGE_CORE)
                _panel(img, (x, y, x + col, y + row), c, core, 12, wide=5, near=2)
                _text(img, (x + col / 2, y + row * 0.26), str(day), _nfont(20, "Bold"), TXT, "mm")
                _text(img, (x + col / 2, y + row * 0.56), _signed(units), _nfont(17, "Bold"), c if units else DIM, "mm")
                _text(img, (x + col / 2, y + row * 0.80), eur10(units), _nfont(14, "SemiBold"), DIM, "mm")
            else:
                d.rounded_rectangle((x, y, x + col, y + row), 12, outline=(32, 38, 56), width=2)
                _text(img, (x + col / 2, y + row * 0.34), str(day), _nfont(22, "Regular"), DIM, "mm")
    return _png(img)


def _mark(img, cx, cy, result):
    """Icono de resultado dibujado (las fuentes no tienen emojis): círculo verde con ✓, rojo con ✗ o gris con –."""
    c, core = {"win": (N_GREEN, N_GREEN_CORE), "loss": (N_RED, N_RED_CORE)}.get(result, (EDGE, EDGE_CORE))
    r = 13

    def draw(d, col, cw):
        w = cw or 3
        d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=col, width=w)
        if result == "win":
            d.line([(cx - 6, cy), (cx - 2, cy + 5), (cx + 6, cy - 5)], fill=col, width=w, joint="curve")
        elif result == "loss":
            d.line([(cx - 5, cy - 5), (cx + 5, cy + 5)], fill=col, width=w)
            d.line([(cx - 5, cy + 5), (cx + 5, cy - 5)], fill=col, width=w)
        else:
            d.line([(cx - 5, cy), (cx + 5, cy)], fill=col, width=w)

    _neon(img, draw, c, core, 5, 2, 1)


def render_summary(day_label: str, rows: list[tuple[str, str, float, float, float]], month_name: str, month: dict) -> bytes:
    """Resumen del día para Twitter (1200x675, 16:9): total, aciertos, cada pick y el mes.

    rows: (resultado, apuesta, cuota, unidades, beneficio en unidades).
    """
    W, H, m = 1200, 675, 48
    img = _background(W, H)
    d = ImageDraw.Draw(img)
    _logo(img, 930, 330, 230, alpha=26)
    _logo(img, m + 22, 52, 22)
    _ntext(img, (m + 56, 52), APP, _nfont(34), ORANGE, ORANGE_CORE, "lm", wide=6, near=2)
    _text(img, (W - m, 52), f"RESUMEN DEL DÍA · {day_label}", _nfont(22, "SemiBold"), DIM, "rm")

    total = sum(r[4] for r in rows)
    won, lost = sum(r[0] == "win" for r in rows), sum(r[0] == "loss" for r in rows)
    c, core = (N_GREEN, N_GREEN_CORE) if total >= 0 else (N_RED, N_RED_CORE)
    big = _nfont(84)
    _ntext(img, (m, 150), _signed(total), big, c, core, "lm", wide=12, near=4)
    _text(img, (m + d.textlength(_signed(total), font=big) + 28, 158), eur10(total), _nfont(44), TXT, "lm")
    _text(img, (m + 4, 210), f"{won} ACIERTOS · {lost} FALLOS · {len(rows)} PICKS", _nfont(24, "SemiBold"), TXT, "lm")

    # los picks, en dos columnas si son más de 5
    shown = rows[:10]
    per_col = 5 if len(shown) > 5 else len(shown)
    col_w = (W - 2 * m - 32) / (2 if len(shown) > 5 else 1)
    f, fs = _nfont(22, "SemiBold"), _nfont(19, "Regular")
    for i, (result, bet, price, units, profit) in enumerate(shown):
        x, y = m + (i // per_col) * (col_w + 32), 268 + (i % per_col) * 58
        _mark(img, x + 14, y + 16, result)
        pc = N_GREEN if profit > 0 else N_RED if profit < 0 else DIM
        p = _signed(profit)
        pw = d.textlength(p, font=f)
        _text(img, (x + col_w, y + 16), p, f, pc, "rm")
        _text(img, (x + 40, y + 4), _fit(d, _clean(bet), f, col_w - 56 - pw), f, TXT)
        _text(img, (x + 40, y + 30), f"@ {price:.2f}".replace(".", ",") + f" · {units_text(units)}", fs, DIM)

    # el mes, en una franja abajo
    _panel(img, (m, H - 110, W - m, H - 46), EDGE, EDGE_CORE, 14, wide=5, near=2)
    pct = lambda x: "-" if x is None else f"{x:.0%}".replace("%", " %")  # noqa: E731
    stats = [(month_name.upper(), f"{month['won']}-{month['lost']}"), ("ACIERTO", pct(month["hit"])),
             ("ROI", pct(month["roi"])), ("BALANCE", f"{_signed(month['units'])} · {eur10(month['units'])}")]  # fmt: skip
    cell = (W - 2 * m) / len(stats)
    for i, (label, value) in enumerate(stats):
        cx = m + cell * i + cell / 2
        _text(img, (cx, H - 92), label, _nfont(16, "SemiBold"), DIM, "mm")
        _text(img, (cx, H - 66), value, _nfont(26, "Bold"), TXT, "mm")
    _text(img, (W / 2, H - 22), "€ de ejemplo: bank de 1.000 €, 1 u = 1 % = 10 € · +18 · No es una recomendación de apuesta · jugarbien.es", _nfont(16, "Regular"), DIM, "mm")
    return _png(img)


def _header(img, W, m, right: str):
    _logo(img, m + 22, 52, 22)
    _ntext(img, (m + 56, 52), APP, _nfont(34), ORANGE, ORANGE_CORE, "lm", wide=6, near=2)
    _text(img, (W - m, 52), right.upper(), _nfont(22, "SemiBold"), DIM, "rm")


def _tiles(img, top: int, items: list[tuple[str, str]], W: int, m: int, h: int = 96, color=None):
    """Fila de recuadros neón con etiqueta pequeña y valor grande."""
    gap = 18
    w = (W - 2 * m - gap * (len(items) - 1)) / len(items)
    for i, (label, value) in enumerate(items):
        x = m + i * (w + gap)
        c, core = color or (EDGE, EDGE_CORE)
        _panel(img, (x, top, x + w, top + h), c, core, 14, wide=5, near=2)
        _text(img, (x + w / 2, top + 28), label.upper(), _nfont(17, "SemiBold"), DIM, "mm")
        _text(img, (x + w / 2, top + 64), value, _nfont(30, "Bold"), TXT, "mm")


def render_balance(mine: dict, system: dict, title: str) -> bytes:
    """Balance de una persona (1200x675): su resultado, su banca y, abajo, todos los picks de la herramienta."""
    W, H, m = 1200, 675, 48
    img = _background(W, H)
    d = ImageDraw.Draw(img)
    _logo(img, 960, 330, 230, alpha=26)
    _header(img, W, m, f"{title} · {mine['name']}")
    pct = lambda x: "-" if x is None else f"{x:+.0%}".replace("%", " %")  # noqa: E731
    money = lambda x: f"{x:+.2f} €".replace(".", ",")  # noqa: E731
    main = mine["profit"] if mine["euros"] else mine["units"]
    c, core = (N_GREEN, N_GREEN_CORE) if main >= 0 else (N_RED, N_RED_CORE)
    big = money(main) if mine["euros"] else _signed(mine["units"])
    _ntext(img, (m, 160), big, _nfont(92), c, core, "lm", wide=12, near=4)
    sub = (f"{_signed(mine['units'])} · ROI {pct(mine['roi'])}" if mine["euros"] else f"ROI {pct(mine['roi'])}")
    _text(img, (m + d.textlength(big, font=_nfont(92)) + 30, 168), sub, _nfont(29, "SemiBold"), TXT, "lm")  # < 30: Rajdhani, que tiene "·"
    tiles = [("Apostadas", str(mine["picks"])), ("Ganadas - perdidas", f"{mine['won']} - {mine['lost']}")]
    if mine["euros"]:
        tiles += [("Banca", f"{mine['bank']:.2f} €".replace(".", ",")), ("Unidad", f"{mine['unit']:.2f} €".replace(".", ","))]
    else:
        tiles += [("Pendientes", str(mine["pending"]))]
    _tiles(img, 250, tiles, W, m)
    decided = system["won"] + system["lost"]
    _text(img, (m, 405), "TODOS LOS PICKS DE GIPSY365", _nfont(20, "SemiBold"), DIM, "lm")
    _tiles(img, 425, [
        ("Récord", f"{system['won']} - {system['lost']}"),
        ("Acierto", f"{system['won'] / decided:.0%}".replace("%", " %") if decided else "-"),
        ("Unidades", _signed(system["units"])),
        ("Batieron al cierre", f"{system['clv_beat']} de {system['clv_n']}" if system["clv_n"] else "-"),
    ], W, m, color=(N_GREEN, N_GREEN_CORE) if system["units"] >= 0 else (N_RED, N_RED_CORE))  # fmt: skip
    plan = "1 u = 1 % de la banca del lunes · Kelly 1/4 · tope 10 % al día" if mine["euros"] else "Solo unidades · 1 u = 1 % de tu banca"
    _text(img, (W / 2, H - 58), plan, _nfont(19, "SemiBold"), DIM, "mm")
    _text(img, (W / 2, H - 26), "+18 · No es una recomendación de apuesta · jugarbien.es", _nfont(16, "Regular"), DIM, "mm")
    return _png(img)


def render_day(day_label: str, games: dict[str, tuple[int, int]], top: list[tuple[str, float, str, float]],
               surebets: int, record: dict) -> bytes:
    """Resumen del día (1200x675): partidos con cuotas, mejores apuestas de valor, surebets e historial.

    top: (apuesta, cuota, casa, EV).
    """
    W, H, m = 1200, 675, 48
    img = _background(W, H)
    _logo(img, 960, 330, 230, alpha=26)
    _header(img, W, m, f"Resumen del día · {day_label}")
    _tiles(img, 100, [(f"{lg} hoy / mañana", f"{t} / {n}") for lg, (t, n) in games.items()] or [("Partidos", "0")], W, m)
    _text(img, (m, 240), "MEJORES APUESTAS DE VALOR EN TUS CASAS", _nfont(20, "SemiBold"), DIM, "lm")
    d = ImageDraw.Draw(img)
    f, fs = _nfont(24, "SemiBold"), _nfont(19, "Regular")
    for i, (bet, price, book, ev) in enumerate(top[:5]):
        y = 278 + i * 50
        c = _book_colors(book)[0]
        _neon(img, lambda dd, col, cw, y=y: dd.ellipse((m, y + 4, m + 14, y + 18), fill=col), c, None, 4, 2)
        evs = f"{ev:+.1%}".replace(".", ",").replace("%", " %")
        _text(img, (W - m, y + 11), evs, f, N_GREEN, "rm")
        right = d.textlength(evs, font=f) + 30
        info = f"@ {price:.2f} · {book}".replace(".", ",", 1)
        _text(img, (W - m - right, y + 11), info, fs, DIM, "rm")
        _text(img, (m + 28, y + 11), _fit(d, _clean(bet), f, W - 2 * m - 60 - right - d.textlength(info, font=fs)), f, TXT, "lm")
    if not top:
        _text(img, (m + 28, 289), "Hoy no hay apuestas con valor en tus casas", f, DIM, "lm")
    decided = record["won"] + record["lost"]
    _tiles(img, H - 180, [
        ("Surebets", str(surebets)),
        ("Picks: récord", f"{record['won']} - {record['lost']}"),
        ("Acierto", f"{record['won'] / decided:.0%}".replace("%", " %") if decided else "-"),
        ("Unidades", _signed(record["units"])),
    ], W, m, h=90)  # fmt: skip
    _text(img, (W / 2, H - 26), "+18 · No es una recomendación de apuesta · jugarbien.es", _nfont(16, "Regular"), DIM, "mm")
    return _png(img)


def _photo_tile(img, photo, face: bool, x: int, y: int, size: int):
    """Cuadro con esquinas redondeadas y fondo claro: cabeza y hombros del jugador, o el escudo entero."""
    tile = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    grad = Image.linear_gradient("L").resize((size, size)).point(lambda v: 235 - v // 4)  # de claro a algo más oscuro
    tile.paste(Image.merge("RGBA", (grad, grad, grad.point(lambda v: min(255, v + 12)), Image.new("L", (size, size), 255))))
    if photo is None:
        tile = Image.new("RGBA", (size, size), (24, 28, 44, 255))
    elif face:  # recorte arriba en el centro: la cabeza grande y algo de hombros
        side = int(min(photo.size) * 0.78)
        ph = photo.crop(((photo.width - side) // 2, 0, (photo.width + side) // 2, side)).resize((size, size), Image.LANCZOS)
        tile.alpha_composite(ph)
    else:
        logo = photo.copy()
        logo.thumbnail((int(size * 0.78), int(size * 0.78)), Image.LANCZOS)
        tile.alpha_composite(logo, ((size - logo.width) // 2, (size - logo.height) // 2))
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), 14, fill=255)
    img.paste(tile, (x, y), mask)
    if photo is None:
        _logo(img, x + size // 2, y + size // 2, size // 3)
    _neon(img, lambda d, c, cw: d.rounded_rectangle((x, y, x + size, y + size), 14, outline=c, width=cw or 3), ORANGE,
          ORANGE_CORE, 6, 2, 2)  # fmt: skip


def render_pick_list(title: str, rows: list[dict]) -> bytes:
    """Resumen de los picks del día para X: foto, apuesta, cuota, casa (en sus colores) y unidades; sin estadísticas.

    rows: {"photo": imagen PIL o None, "bet": texto, "price": cuota, "bookmaker": casa, "units": unidades}.
    """
    W, m, row_h, top = 1200, 44, 126, 150
    H = top + row_h * len(rows) + 60
    ts = row_h - 12  # foto cuadrada del alto de la fila, sobre fondo claro: en oscuro y pequeña no se veía nadie
    img = _background(W, H)
    d = ImageDraw.Draw(img)
    _logo(img, m + 22, 52, 22)
    _ntext(img, (m + 56, 52), APP, _nfont(34), ORANGE, ORANGE_CORE, "lm", wide=6, near=2)
    _ntext(img, (W - m, 52), _clean(title).upper(), _nfont(34), N_GREEN, N_GREEN_CORE, "rm", wide=8, near=3)
    for label, x, anchor in (("APUESTA", m + ts + 24, "lm"), ("CUOTA", 820, "mm"), ("CASA", 960, "mm"), ("STAKE", W - m - 10, "rm")):
        _text(img, (x, 118), label, _nfont(16, "SemiBold"), DIM, anchor)
    for i, r in enumerate(rows):
        y0 = top + i * row_h
        _panel(img, (m, y0, W - m, y0 + row_h - 12), EDGE, EDGE_CORE, 14, wide=4, near=2)
        cy = y0 + (row_h - 12) / 2
        _photo_tile(img, r.get("photo"), r.get("face"), m, y0, ts)
        f = _nfont(30, "SemiBold")
        _text(img, (m + ts + 24, cy), _fit(d, _clean(r["bet"]), f, 700 - ts - 24 - m), f, TXT, "lm")
        _ntext(img, (820, cy), f"{r['price']:.2f}".replace(".", ","), _nfont(36), N_GREEN, N_GREEN_CORE, "mm", wide=6, near=2)
        bc, bcore = _book_colors(r["bookmaker"])
        s, fb = _fit_size(d, _clean(r["bookmaker"]).upper(), (24, 20, 17), 150, "Bold Condensed")
        _ntext(img, (960, cy), s, fb, bc, bcore, "mm", wide=4, near=2)
        _text(img, (W - m - 10, cy), units_text(r["units"]).upper() if r.get("units") else "-", _nfont(26, "Bold"), TXT, "rm")
    _text(img, (W / 2, H - 26), "+18 · No es una recomendación de apuesta · jugarbien.es", _nfont(16, "Regular"), DIM, "mm")
    return _png(img)

"""Tarjetas PNG de Gipsy365: picks, value, resúmenes y calendario (estilo neón)."""

import calendar
import io
import math
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from bet321.notify.discord import (
    BOOK_COLORS,
    MARKETS,
    STAT_SHORT,
    bet_text,
    eur10,
    match,
    units_text,
)

MADRID = ZoneInfo("Europe/Madrid")
# suma de claves como en la web (props.ts): una clave que falta cuenta como 0
SUMS = {"pra": ("pts", "reb", "ast"), "pr": ("pts", "reb"), "pa": ("pts", "ast"), "ra": ("reb", "ast"),
        "cards": ("yellow", "red")}


def stat_value(stats: dict, key: str) -> float:
    return sum(stats.get(k) or 0 for k in SUMS.get(key, (key,)))


def hit(value: float, side: str, line: float) -> bool:
    return value < line if side == "under" else value > line


# --- Tarjeta de pick y calendario: estilo neón de Gipsy365 (Orbitron para lo grande, Rajdhani para los datos) ---

APP = "GIPSY365"
FONT_DIR = Path(__file__).parent / "fonts"
BG_IN, BG_OUT = (20, 24, 38), (7, 8, 13)
N_PANEL = (15, 19, 32, 235)
ORANGE, ORANGE_CORE = (255, 138, 42), (255, 226, 196)
N_GREEN, N_GREEN_CORE = (57, 255, 138), (214, 255, 230)
N_AMBER, N_AMBER_CORE = (255, 190, 40), (255, 240, 200)
N_RED, N_RED_CORE = (255, 64, 96), (214, 255, 222)
GOLD, GOLD_CORE = (255, 204, 64), (255, 244, 204)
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
    pt = lambda x, y: (cx + (x - 512) * k, cy + (y - 512) * k)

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


def _circle_photo(img, photo, cx: int, cy: int, r: int, bg=(24, 28, 44)):
    """Foto (o escudo) recortada en círculo con aro neón naranja; sin foto, el logo de Gipsy365."""
    if photo is not None:
        w, h = photo.size
        side = min(w, h)
        sq = photo.crop(((w - side) // 2, 0, (w + side) // 2, side)).resize((2 * r, 2 * r), Image.LANCZOS)
        mask = Image.new("L", (2 * r, 2 * r), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, 2 * r - 1, 2 * r - 1), fill=255)
        disc = Image.new("RGBA", (2 * r, 2 * r), (*bg, 255))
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


def _match_panel(img, d, game: dict, home_logo, away_logo, m: int, W: int, vip: bool = False) -> None:
    """Cabecera: Gipsy365 a la izquierda y el partido arriba a la derecha, con los escudos: la gente lo busca primero."""
    _logo(img, m + 22, 50, 22)
    _ntext(img, (m + 56, 50), APP, _nfont(34), GOLD if vip else ORANGE, GOLD_CORE if vip else ORANGE_CORE, "lm", wide=6, near=2)
    if vip:
        _panel(img, (268, 28, 378, 72), GOLD, GOLD_CORE, 12, wide=6, near=2)
        _ntext(img, (323, 50), "VIP", _nfont(26, "Bold Condensed"), GOLD, GOLD_CORE, "mm", wide=5, near=2)
    x0 = 400  # grande y en dos líneas (equipos; fecha y hora) para que no se corte
    _panel(img, (x0, 16, W - m, 104), EDGE, EDGE_CORE, 16, wide=6, near=2)
    _paste_logo(img, home_logo, x0 + 46, 60, 62)
    _paste_logo(img, away_logo, W - m - 46, 60, 62)
    mid = x0 + (W - m - x0) / 2
    vs = _clean(f"{game['home']['short_name']} vs {game['away']['short_name']}").upper()
    s, f = _fit_size(d, vs, (32, 28, 24, 20), W - m - x0 - 190)
    _text(img, (mid, 46), s, f, TXT, "mm")
    start = datetime.fromisoformat(game["start_time"]).astimezone(MADRID)
    _text(img, (mid, 82), f"{start:%d/%m · %H:%M}", _nfont(21, "SemiBold"), ORANGE, "mm")


def render_pick(pick: dict, photo=None, home_logo=None, away_logo=None, vip: bool = False) -> bytes:
    """Tarjeta del pick (1200x675, 16:9 para X): partido con escudos, foto, apuesta, cuota de la casa en grande,
    lo que dice la casa en naranja y lo que dicen nuestras estadísticas en verde (o dorado si vip=True), y los últimos 10 partidos.

    Diseño elegido por el usuario el 01/12/2026. photo/home_logo/away_logo: imágenes PIL o None (notify/images.py).
    """
    W, H, m = 1200, 675, 44
    img = _background(W, H)
    d = ImageDraw.Draw(img)
    accent, accent_core = (GOLD, GOLD_CORE) if vip else (N_GREEN, N_GREEN_CORE)
    if vip:
        _neon(img, lambda dr, c, cw: dr.rounded_rectangle((8, 8, W - 8, H - 8), 24, outline=c, width=cw or 4),
              GOLD, GOLD_CORE, wide=12, near=4, core_w=2)
    game, player = pick["game"], pick["player"]
    _match_panel(img, d, game, home_logo, away_logo, m, W, vip)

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
    _ntext(img, (nx, 232), s, f, accent, accent_core, "lm", wide=14, near=4)
    sub = ("MENOS DE LA LÍNEA" if pick["side"] == "under" else "MÁS DE LA LÍNEA") if player else MARKETS.get(pick["market"], "").upper()
    _text(img, (nx + 2, 282), sub, _nfont(19, "SemiBold"), DIM, "lm")

    # la cuota de la casa en grande, con el nombre de la casa en sus colores
    bc, bcore = _book_colors(pick["bookmaker"])
    _panel(img, (830, 120, W - m, 290), accent, accent_core, 18)
    cx = 830 + (W - m - 830) / 2
    _text(img, (cx, 148), "CUOTA", _nfont(17, "SemiBold"), DIM, "mm")
    _ntext(img, (cx, 205), f"{pick['price']:.2f}".replace(".", ","), _nfont(66), accent, accent_core, "mm", wide=12, near=4)
    s, f = _fit_size(d, _clean(pick["bookmaker"]).upper(), (30, 26, 22), W - m - 860, "Bold Condensed")
    _ntext(img, (cx, 262), s, f, bc, bcore, "mm", wide=6, near=2)

    # naranja: lo que dice la casa (y la cuota que "debería" pagar); verde/oro: nuestras estadísticas y el stake
    units = pick.get("units")
    from bet321.tracking import conservative_prob  # perezoso: tracking importa este módulo

    tiles = [("CUOTA MÍNIMA", f"{1 / conservative_prob(pick):.2f}".replace(".", ","), accent, accent_core),
             ("CUOTA SEGÚN ESTADÍSTICAS", f"{1 / pick['prob']:.2f}".replace(".", ","), ORANGE, ORANGE_CORE),
             ("PROB. CASA", f"{pick['implied']:.0%}", ORANGE, ORANGE_CORE),
             ("PROB. ESTADÍSTICA", f"{pick['prob']:.0%}", accent, accent_core),
             ("STAKE", units_text(units).upper() if units else "-", accent, accent_core)]  # fmt: skip
    tw = (W - 2 * m - (len(tiles) - 1) * 16) / len(tiles)
    for i, (label, value, c, core) in enumerate(tiles):
        x0 = m + i * (tw + 16)
        _panel(img, (x0, 335, x0 + tw, 435), c, core, 14, wide=6, near=2)
        f = _nfont(16, "SemiBold")
        _text(img, (x0 + tw / 2, 358), _fit(d, label, f, tw - 20), f, DIM, "mm")
        _ntext(img, (x0 + tw / 2, 405), value, _nfont(46), c, core, "mm", wide=8, near=3)

    _games_chart(img, d, m, W, pick)
    foot = "+18 · Exclusivo Gipsy365 VIP · juegoseguro.es" if vip else "+18 · La ludopatía es un riesgo del juego · juegoseguro.es"
    _text(img, (W / 2, H - 14), foot, _nfont(15, "Regular"), DIM, "mm")
    return _png(img)


def render_vip_pick(pick: dict, photo=None, home_logo=None, away_logo=None) -> bytes:
    """Tarjeta VIP exclusiva en negro y dorado para el canal privado de Telegram."""
    return render_pick(pick, photo=photo, home_logo=home_logo, away_logo=away_logo, vip=True)


def _games_chart(img, d, m: int, W: int, pick: dict, texts: tuple[str, str, bool] | None = None, oks: list[bool] | None = None) -> bool:
    """Los últimos 10 partidos frente a la línea, en la franja de abajo. False si no hay partidos que enseñar.
    texts: título, nota (en vez de "x/10 CUMPLEN") y si la nota es buena. oks: cuáles van en verde (como `games`); el resto, en gris."""
    games10 = pick["games"][:10][::-1]
    vals = [stat_value(g["stats"], pick["stat"]) for g in games10]
    if not vals:
        return False
    hits = oks[:10][::-1] if oks else [hit(v, pick["side"], pick["line"]) for v in vals]
    whose = f" DE {pick['chart_team'].upper()}" if pick.get("chart_team") else ""
    f = _nfont(18, "SemiBold")
    _text(img, (m, 470), _fit(d, _clean(texts[0] if texts else f"ÚLTIMOS {len(vals)} PARTIDOS{whose}"), f, 800), f, DIM, "lm")
    c, core = (N_GREEN, N_GREEN_CORE) if (texts[2] if texts else sum(hits) * 2 > len(hits)) else (N_RED, N_RED_CORE)
    _ntext(img, (W - m, 470), texts[1] if texts else f"{sum(hits)}/{len(hits)} CUMPLEN", _nfont(22), c, core, "rm", wide=5, near=2)
    top, bot = 500, 606
    lo, hi = min(vals + [pick["line"], 0]), max(vals + [pick["line"], 0])
    span = (hi - lo) * 1.15 or 1
    y_of = lambda v: bot - (bot - top) * (v - lo) / span
    zero, slot = y_of(0), (W - 2 * m - 40) / len(vals)
    labels = []
    for i, (v, ok, g) in enumerate(zip(vals, hits, games10)):
        x = m + 40 + slot * (i + 0.5)
        y0, y1 = (min(y_of(v), zero - 6), zero) if v >= 0 else (zero, max(y_of(v), zero + 6))
        d.rounded_rectangle((x - slot * 0.3, y0, x + slot * 0.3, y1), 4, fill=N_GREEN if ok else EDGE if oks else N_RED)
        labels.append(((x, y0 - 6) if v >= 0 else (x, y1 + 4), _num(v), "ms" if v >= 0 else "mt"))
        f = _nfont(14, "SemiBold")
        _text(img, (x, bot + 22), _fit(d, f"{'' if g['home'] else '@'}{g['opponent']['short_name']}", f, slot - 4), f, DIM, "mm")
    ly = y_of(pick["line"])
    for xs in range(m + 40, W - m, 14):
        d.line([(xs, ly), (xs + 7, ly)], fill=ORANGE, width=2)
    for xy, s, anchor in labels:  # después de la línea y con borde oscuro: si no, los tacha
        d.text(xy, s, font=_nfont(18, "Bold"), anchor=anchor, fill=TXT, stroke_width=3, stroke_fill=BG_OUT)
    _text(img, (m + 30, ly), _num(pick["line"]), _nfont(17, "Bold"), ORANGE, "rm")
    return True


def _value_note(img, m: int, W: int, bet: dict) -> None:
    """Cuando no hay racha que enseñar (mercados de partido): por qué la cuota tiene valor, en una franja."""
    _panel(img, (m, 470, W - m, 606), EDGE, EDGE_CORE, 14, wide=5, near=2)
    _text(img, (m + 24, 500), "POR QUÉ HAY VALOR", _nfont(18, "SemiBold"), DIM, "lm")
    d = ImageDraw.Draw(img)
    fair = f"{bet['fair_price']:.2f}".replace(".", ",")
    price = f"{bet['price']:.2f}".replace(".", ",")
    ev = f"{bet['ev']:+.1%}".replace(".", ",")
    lines = [f"El consenso de {bet['n_books']} casas marca una cuota justa de {fair} ({1 / bet['fair_price']:.0%}).",
             f"{bet['bookmaker']} paga {price} ({1 / bet['price']:.0%}): ventaja estimada de {ev}."]  # fmt: skip
    for i, line in enumerate(lines):
        _text(img, (m + 24, 540 + i * 34), _fit(d, _clean(line), _nfont(24, "SemiBold"), W - 2 * m - 48),
              _nfont(24, "SemiBold"), TXT, "lm")


def render_value(bet: dict, photo=None, home_logo=None, away_logo=None, games: list[dict] | None = None,
                 stat: str | None = None, error: bool = False) -> bytes:
    """Tarjeta de un aviso de value o de error de cuota (1200x675, 16:9): el mismo estilo que la de un pick.

    photo/home_logo/away_logo: imágenes PIL o None (notify/images.py). games/stat: partidos del jugador para la
    franja de los últimos 10, cuando la apuesta es una prop.
    """
    W, H, m = 1200, 675, 44
    img = _background(W, H)
    d = ImageDraw.Draw(img)
    game, player = bet["game"], bet["player"]
    start = datetime.fromisoformat(game["start_time"]).astimezone(MADRID)
    _logo(img, m + 22, 50, 22)
    _ntext(img, (m + 56, 50), APP, _nfont(34), ORANGE, ORANGE_CORE, "lm", wide=6, near=2)
    color, core = (N_RED, N_RED_CORE) if error else (N_GREEN, N_GREEN_CORE)
    label, f = "ERROR DE CUOTA" if error else "VALOR DETECTADO", _nfont(15, "SemiBold")
    badge = d.textlength(label, font=f) + 44  # el texto y su aire a los lados
    _panel(img, (m, 78, m + badge, 106), color, core, 9, wide=5, near=2)
    _text(img, (m + badge / 2, 92), label, f, color, "mm")

    # el partido arriba a la derecha, con los escudos (igual que en la tarjeta de un pick)
    x0 = 400
    _panel(img, (x0, 16, W - m, 104), EDGE, EDGE_CORE, 16, wide=6, near=2)
    _paste_logo(img, home_logo, x0 + 46, 60, 62)
    _paste_logo(img, away_logo, W - m - 46, 60, 62)
    mid = x0 + (W - m - x0) / 2
    home = game["home"].get("short_name", game["home"]["name"])
    away = game["away"].get("short_name", game["away"]["name"])
    s, f = _fit_size(d, _clean(f"{home} vs {away}").upper(), (32, 28, 24, 20), W - m - x0 - 190)
    _text(img, (mid, 46), s, f, TXT, "mm")
    _text(img, (mid, 82), f"{start:%d/%m · %H:%M}", _nfont(21, "SemiBold"), ORANGE, "mm")

    # foto, quién y la apuesta
    _circle_photo(img, photo, m + 105, 215, 105)
    nx = m + 240
    who = player["name"] if player else match(game)  # en equipos, el partido (la apuesta ya dice el lado)
    s, f = _fit_size(d, _clean(who).upper(), (46, 40, 34), 520)
    _ntext(img, (nx, 160), s, f, ORANGE, ORANGE_CORE, "lm")
    pick = {**bet, "bet_side": bet["side"], "bet_line": bet["line"]}
    text = _clean(bet_text(pick))
    if player:  # el nombre ya va encima: "+2,5 TRIPLES"
        text = f"{text.split(' ', 1)[0]} {STAT_SHORT.get(bet['market'], bet['market'])}"
    s, f = _fit_size(d, text.upper(), (64, 56, 48, 40), 520, "Bold Condensed")
    _ntext(img, (nx, 232), s, f, N_GREEN, N_GREEN_CORE, "lm", wide=14, near=4)
    sub = ("MENOS DE LA LÍNEA" if bet["side"] == "under" else "MÁS DE LA LÍNEA") if player else MARKETS.get(bet["market"], "").upper()
    _text(img, (nx + 2, 282), sub, _nfont(19, "SemiBold"), DIM, "lm")

    # la cuota de la casa en grande, con el nombre de la casa en sus colores
    bc, bcore = _book_colors(bet["bookmaker"])
    _panel(img, (830, 120, W - m, 290), color, core, 18)
    cx = 830 + (W - m - 830) / 2
    _text(img, (cx, 148), "CUOTA", _nfont(17, "SemiBold"), DIM, "mm")
    _ntext(img, (cx, 205), f"{bet['price']:.2f}".replace(".", ","), _nfont(66), color, core, "mm", wide=12, near=4)
    s, f = _fit_size(d, _clean(bet["bookmaker"]).upper(), (30, 26, 22), W - m - 860, "Bold Condensed")
    _ntext(img, (cx, 262), s, f, bc, bcore, "mm", wide=6, near=2)

    # naranja: lo que dice la casa; verde: el consenso de las casas y la ventaja
    tiles = [("CUOTA JUSTA", f"{bet['fair_price']:.2f}".replace(".", ","), ORANGE, ORANGE_CORE),
             ("PROB. CASA", f"{1 / bet['price']:.0%}", ORANGE, ORANGE_CORE),
             ("PROB. CONSENSO", f"{1 / bet['fair_price']:.0%}", N_GREEN, N_GREEN_CORE),
             ("VALOR", f"{bet['ev']:+.1%}".replace(".", ","), N_GREEN, N_GREEN_CORE)]  # fmt: skip
    tw = (W - 2 * m - (len(tiles) - 1) * 16) / len(tiles)
    for i, (label, value, c, core) in enumerate(tiles):
        x0 = m + i * (tw + 16)
        _panel(img, (x0, 335, x0 + tw, 435), c, core, 14, wide=6, near=2)
        f = _nfont(16, "SemiBold")
        _text(img, (x0 + tw / 2, 358), _fit(d, label, f, tw - 20), f, DIM, "mm")
        _ntext(img, (x0 + tw / 2, 405), value, _nfont(46), c, core, "mm", wide=8, near=3)

    chart = {**pick, "games": games or [], "stat": stat}
    if not (stat and games and _games_chart(img, d, m, W, chart)):
        _value_note(img, m, W, bet)
    _text(img, (W / 2, H - 14), "+18 · La ludopatía es un riesgo del juego · juegoseguro.es", _nfont(15, "Regular"), DIM, "mm")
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


def render_summary(day_label: str, rows: list[tuple[str, str, float, float, float]]) -> bytes:
    """Resumen del día para Twitter (1200x675, 16:9): total, aciertos, cada pick y las cifras del día (el mes va aparte).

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

    # los picks: a la izquierda bajo el total y a la derecha desde arriba (al lado del total); con muchos, filas más bajas
    tops, bottom = (268, 96), H - 114  # bottom: justo encima de la franja del mes
    one_col = len(rows) <= 5
    h = next((h for h in (58, 50, 44, 38, 32) if one_col or sum((bottom - t) // h for t in tops) >= len(rows)), 32)
    caps = [(bottom - t) // h for t in tops]
    shown = rows[: caps[0] if one_col else sum(caps)]  # shortcut: más de ~23 picks en un día no caben; se cortan
    col_w = (W - 2 * m - 32) / (1 if one_col else 2)
    f, fs = _nfont(round(h * 0.38), "SemiBold"), _nfont(round(h * 0.33), "Regular")
    for i, (result, bet, price, units, profit) in enumerate(shown):
        col, row = (0, i) if i < caps[0] else (1, i - caps[0])
        x, y = m + col * (col_w + 32), tops[col] + row * h
        _mark(img, x + 14, y + h * 0.28, result)
        pc = N_GREEN if profit > 0 else N_RED if profit < 0 else DIM
        p = _signed(profit)
        pw = d.textlength(p, font=f)
        _text(img, (x + col_w, y + h * 0.28), p, f, pc, "rm")
        _text(img, (x + 40, y + h * 0.07), _fit(d, _clean(bet), f, col_w - 56 - pw), f, TXT)
        _text(img, (x + 40, y + h * 0.52), f"@ {price:.2f}".replace(".", ",") + f" · {units_text(units)}", fs, DIM)

    # las cifras del día, en una franja abajo
    _panel(img, (m, H - 110, W - m, H - 46), EDGE, EDGE_CORE, 14, wide=5, near=2)
    pct = lambda x: "-" if x is None else f"{x:.0%}".replace("%", " %")
    staked = sum(r[3] for r in rows if r[0] in ("win", "loss"))
    stats = [(f"DÍA {day_label}", f"{won}-{lost}"), ("ACIERTO", pct(won / (won + lost) if won + lost else None)),
             ("ROI", pct(total / staked if staked else None)), ("BALANCE", f"{_signed(total)} · {eur10(total)}")]  # fmt: skip
    cell = (W - 2 * m) / len(stats)
    for i, (label, value) in enumerate(stats):
        cx = m + cell * i + cell / 2
        _text(img, (cx, H - 92), label, _nfont(16, "SemiBold"), DIM, "mm")
        _text(img, (cx, H - 66), value, _nfont(26, "Bold"), TXT, "mm")
    _text(img, (W / 2, H - 22), "€ de ejemplo: bank de 1.000 €, 1 u = 1 % = 10 € · +18 · La ludopatía es un riesgo del juego · juegoseguro.es", _nfont(16, "Regular"), DIM, "mm")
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
    pct = lambda x: "-" if x is None else f"{x:+.0%}".replace("%", " %")
    money = lambda x: f"{x:+.2f} €".replace(".", ",")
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
    _text(img, (W / 2, H - 26), "+18 · La ludopatía es un riesgo del juego · juegoseguro.es", _nfont(16, "Regular"), DIM, "mm")
    return _png(img)


def _head_crop(photo):
    """Cabeza y hombros: cuadrado arriba en el centro, con aire encima para que el círculo no corte la cabeza."""
    if photo.width > photo.height * 1.2:  # ESPN (NBA), apaisada con la cabeza ya grande: todo el alto, o corta la barbilla
        side, pad = photo.height, 0
    else:  # TheSportsDB (fútbol): cuadrada y de medio cuerpo
        side = int(min(photo.size) * 0.7)
        pad = int(side * 0.05)
    return photo.crop(((photo.width - side) // 2, -pad, (photo.width + side) // 2, side - pad))


def render_pick_list(title: str, rows: list[dict]) -> bytes:
    """Resumen de los picks del día para X: foto, apuesta, cuota, casa (en sus colores) y unidades; sin estadísticas.

    rows: {"photo": imagen PIL o None, "bet": texto, "price": cuota, "bookmaker": casa, "units": unidades}.
    """
    W, m, row_h, top, r0 = 1200, 44, 110, 150, 44
    H = top + row_h * len(rows) + 60
    ts = 2 * r0 + 16  # hueco de la foto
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
        ph = r.get("photo")
        _circle_photo(img, _head_crop(ph) if ph is not None and r.get("face") else ph, m + 14 + r0, int(cy), r0, (92, 104, 136))
        f = _nfont(28, "SemiBold")
        _text(img, (m + ts + 24, cy), _fit(d, _clean(r["bet"]), f, 700 - ts - 24 - m), f, TXT, "lm")
        _ntext(img, (820, cy), f"{r['price']:.2f}".replace(".", ","), _nfont(36), N_GREEN, N_GREEN_CORE, "mm", wide=6, near=2)
        bc, bcore = _book_colors(r["bookmaker"])
        s, fb = _fit_size(d, _clean(r["bookmaker"]).upper(), (24, 20, 17), 150, "Bold Condensed")
        _ntext(img, (960, cy), s, fb, bc, bcore, "mm", wide=4, near=2)
        _text(img, (W - m - 10, cy), units_text(r["units"]).upper() if r.get("units") else "-", _nfont(26, "Bold"), TXT, "rm")
    _text(img, (W / 2, H - 26), "+18 · La ludopatía es un riesgo del juego · juegoseguro.es", _nfont(16, "Regular"), DIM, "mm")
    return _png(img)


def _money(x: float) -> str:
    return f"{x:.2f}".replace(".", ",") + " €"


COMBO_STAKE = 10  # el retorno se enseña para 10 €, como en el balance (1 u = 10 €)


def render_combo(title: str, date_label: str, legs: list[dict], book: str = "Winamax", price: float | None = None) -> bytes:
    """Combinada "fun bet" en un solo boleto: las fotos unidas por una línea verde que baja y gira hacia el pie.

    Sin price es el borrador (el pie manda a montarla en la casa); con price, la final con la cuota total y el retorno
    para 10 €. legs: {"name", "bet", "price", "home", "away", "photo", "home_logo", "away_logo"} (imágenes PIL o None)
    y, si se sabe, "rates" ({"L5": [aciertos, partidos], ...}) y "prob" (para la cuota estimada).
    """
    final = price is not None
    W, m, row_h, r0, top = 1200, 44, 118 if len(legs) <= 6 else 100, 46, 168  # con muchas selecciones, más juntas
    rows_top = top + 44  # cabeceras de las columnas
    foot_h = 150 if final else 80
    bottom = rows_top + row_h * len(legs) + foot_h
    H = bottom + 70
    img = _background(W, H)
    d = ImageDraw.Draw(img)
    _logo(img, m + 22, 52, 22)
    _ntext(img, (m + 56, 52), APP, _nfont(34), ORANGE, ORANGE_CORE, "lm", wide=6, near=2)
    _ntext(img, (W - m, 52), _clean(title).upper(), _nfont(34), N_GREEN, N_GREEN_CORE, "rm", wide=8, near=3)
    bc, bcore = _book_colors(book)
    _text(img, (m, 118), f"FUN BET · {date_label}", _nfont(20, "SemiBold"), DIM, "lm")
    _ntext(img, (W - m, 118), book.upper(), _nfont(26, "Bold Condensed"), bc, bcore, "rm", wide=5, near=2)
    _panel(img, (m, top, W - m, bottom), N_GREEN, N_GREEN_CORE, 22)
    # sello de la combinada sobre el borde de arriba
    tag, f = f"COMBINADA · {len(legs)} SELECCIONES", _nfont(20, "Bold")
    tw = d.textlength(tag, font=f) + 40
    box = (m + 30, top - 18, m + 30 + tw, top + 18)
    d.rounded_rectangle(box, 18, fill=(15, 19, 32))
    _neon(img, lambda dd, c, cw: dd.rounded_rectangle(box, 18, outline=c, width=cw or 3), N_GREEN, N_GREEN_CORE, 6, 2, 1)
    _ntext(img, (m + 30 + tw / 2, top), tag, f, N_GREEN, N_GREEN_CORE, "mm", wide=4, near=2)
    px = m + 30 + r0
    ys = [int(rows_top + i * row_h + row_h / 2) for i in range(len(legs))]
    y = rows_top + row_h * len(legs) + 10  # raya del pie
    ay = y + (92 if final else 42)  # altura de la flecha: la cuota total o "MÓNTALA EN"
    green = lambda fn: _neon(img, fn, N_GREEN, N_GREEN_CORE, 10, 3, 3)
    green(lambda dd, c, cw: dd.line([(px, ys[0]), (px, ay), (px + 40, ay)], fill=c, width=cw or 7, joint="curve"))
    green(lambda dd, c, cw: dd.polygon([(px + 40, ay - 10), (px + 56, ay), (px + 40, ay + 10)], fill=c))
    fx = px + 70  # donde empieza el texto del pie
    hx, ex, gx = 560, 915, 650  # columnas: últimos partidos, cuota estimada y partido
    for label, x, anchor in (("ÚLTIMOS", hx, "mm"), ("CUOTA EST.", ex, "mm")):
        _text(img, (x, top + 26), label, _nfont(16, "SemiBold"), DIM, anchor)
    _ntext(img, (W - m - 34, top + 26), book.upper(), _nfont(17, "Bold"), bc, bcore, "rm", wide=3, near=1)
    for i, leg in enumerate(legs):
        cy = ys[i]
        if i:
            d.line([(px + r0 + 20, cy - row_h / 2), (W - m - 30, cy - row_h / 2)], fill=(52, 60, 86), width=2)
        photo = leg.get("photo")
        _circle_photo(img, _head_crop(photo) if photo is not None else None, px, cy, r0, (92, 104, 136))
        x = px + r0 + 30
        # nombres en Rajdhani (< 30): Orbitron no tiene č ni ć
        s, f = _fit_size(d, _clean(leg["name"]).upper(), (28, 24, 20), 300)
        _ntext(img, (x, cy - 20), s, f, ORANGE, ORANGE_CORE, "lm", wide=5, near=2)
        s, f = _fit_size(d, _clean(leg["bet"]).upper(), (28, 26, 24, 22), 300, "Bold Condensed")
        _ntext(img, (x, cy + 22), s, f, N_GREEN, N_GREEN_CORE, "lm", wide=6, near=2)
        for j, k in enumerate(("L5", "L10", "L20")):  # por qué puede salir: cuántas veces lo ha hecho
            if (r := (leg.get("rates") or {}).get(k)) and r[1]:
                c, _ = _rate_colors(r[0] / r[1])
                _text(img, (hx, cy + (j - 1) * 28), f"{k}  {r[0]}/{r[1]}", _nfont(19, "Bold"), c, "mm")
        _paste_logo(img, leg.get("home_logo"), gx, cy, 40)
        _text(img, (gx + 78, cy), f"{leg['home']} vs {leg['away']}", _nfont(20, "SemiBold"), DIM, "mm")
        _paste_logo(img, leg.get("away_logo"), gx + 156, cy, 40)
        if leg.get("prob"):  # la cuota que le darían nuestras estadísticas, como en los picks
            _ntext(img, (ex, cy), f"{1 / leg['prob']:.2f}".replace(".", ","), _nfont(32), ORANGE, ORANGE_CORE, "mm", wide=5, near=2)
        if leg.get("price"):  # en un MyMatch Winamax solo da la cuota del partido, no la de cada selección
            _ntext(img, (W - m - 34, cy), f"{leg['price']:.2f}".replace(".", ","), _nfont(36), TXT, (255, 255, 255), "rm", wide=3, near=1)
    d.line([(fx, y), (W - m - 30, y)], fill=N_GREEN, width=2)
    if final:  # la cuota que dio la casa al montarla; nunca la multiplicación de las cuotas sueltas
        _text(img, (fx, y + 30), "CUOTA TOTAL", _nfont(18, "SemiBold"), DIM, "lm")
        _ntext(img, (fx, ay), f"{price:.2f}".replace(".", ","), _nfont(84), N_GREEN, N_GREEN_CORE, "lm", wide=12, near=4)
        _text(img, (W - m - 34, y + 30), f"RETORNO CON {COMBO_STAKE} €", _nfont(18, "SemiBold"), DIM, "rm")
        _ntext(img, (W - m - 34, ay), _money(COMBO_STAKE * price), _nfont(60), ORANGE, ORANGE_CORE, "rm", wide=10, near=3)
    else:  # Winamax recalcula la cuota al montarla (cuotas que se mueven): aquí no se promete ninguna
        f = _nfont(22, "SemiBold")
        _text(img, (fx, ay), "MÓNTALA EN", f, DIM, "lm")
        _ntext(img, (fx + d.textlength("MÓNTALA EN ", font=f), ay), book.upper(), _nfont(24, "Bold"), bc, bcore, "lm", wide=4, near=2)
        _text(img, (W - m - 34, ay), "LA CUOTA FINAL LA DA LA CASA", _nfont(18, "SemiBold"), DIM, "rm")
    _text(img, (W / 2, H - 26), "+18 · Apuesta de diversión, sin análisis · juegoseguro.es", _nfont(16, "Regular"), DIM, "mm")
    return _png(img)


def vip_heat(rates: dict) -> dict:
    """Racha en 3 niveles (1 normal, 2 alta, 3 muy alta): con la cifra exacta y la cuota se podría buscar el pick en Props.
    La usan la web (web_export) y el aviso del canal gratis."""
    level = lambda h, n: 3 if h / n >= 0.9 else 2 if h / n >= 0.75 else 1
    return {k: level(*rates[k]) for k in ("L5", "L10", "L20") if k in rates and rates[k][1]}


VIP_STREAK = {1: "RACHA BUENA", 2: "RACHA ALTA", 3: "RACHA MUY ALTA"}


def render_vip_teaser(pick: dict) -> bytes:
    """Aviso del pick VIP para el canal gratis (1200x675), como la tarjeta bloqueada de la web: silueta con «?»,
    deporte, nombre borroso, racha por niveles y la cuota en grande. Sin jugador, mercado, casa ni hora (se adivinaría)."""
    W, H, m = 1200, 675, 48
    img = _background(W, H)
    _neon(img, lambda dr, c, cw: dr.rounded_rectangle((8, 8, W - 8, H - 8), 28, outline=c, width=cw or 4), GOLD, GOLD_CORE, 12, 4, 2)
    _logo(img, m + 22, 58, 22)
    _ntext(img, (m + 56, 58), APP, _nfont(34), GOLD, GOLD_CORE, "lm", wide=6, near=2)

    # silueta con «?»
    cx, cy, r = m + 170, 360, 150
    sil = Image.new("RGBA", (2 * r, 2 * r), (21, 26, 40, 255))
    sd = ImageDraw.Draw(sil)
    sd.ellipse((r - 48, 46, r + 48, 142), fill=(59, 63, 82, 255))  # cabeza
    sd.ellipse((r - 120, 160, r + 120, 2 * r + 120), fill=(59, 63, 82, 255))  # hombros
    mask = Image.new("L", (2 * r, 2 * r), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, 2 * r - 1, 2 * r - 1), fill=255)
    img.paste(sil, (cx - r, cy - r), mask)
    _neon(img, lambda d, c, cw: d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=c, width=cw or 5), GOLD, GOLD_CORE, 14, 4, 2)
    _ntext(img, (cx, cy), "?", _nfont(120), GOLD, GOLD_CORE, "mm", wide=14, near=4)

    # deporte, nombre borroso y racha por niveles
    x = cx + r + 50
    sport = "NBA" if pick["game"]["sport"] == "nba" else "FÚTBOL"
    _panel(img, (x, 200, x + 300, 248), GOLD, GOLD_CORE, 24, wide=6, near=2)
    _ntext(img, (x + 150, 224), f"PICK VIP · {sport}", _nfont(24, "Bold"), GOLD, GOLD_CORE, "mm", wide=4, near=2)
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).text((x, 300), "JUGADOR SECRETO", font=_nfont(46), fill=(255, 255, 255, 255), anchor="lm")
    blurred = layer.filter(ImageFilter.GaussianBlur(6))
    img.alpha_composite(blurred)
    img.alpha_composite(blurred)  # dos veces: borroso pero se ve que hay un nombre
    heat = vip_heat({k: [h, n] for k, h, n, *_ in pick.get("rates") or []})
    if heat:
        base, tall = 480, 120
        for i, k in enumerate(("L5", "L10", "L20")):
            bx = x + i * 70
            top = base - tall * {1: 0.45, 2: 0.75, 3: 1.0}[heat.get(k, 1)]
            _neon(img, lambda d, c, cw, bx=bx, top=top: d.rounded_rectangle((bx, top, bx + 50, base), 8, fill=c),
                  N_GREEN, None, 10, 3)  # fmt: skip
            _text(img, (bx + 25, base + 22), k, _nfont(20, "Bold"), DIM, "mm")
        _ntext(img, (x, base + 62), VIP_STREAK[max(heat.values())], _nfont(26, "Bold"), N_GREEN, N_GREEN_CORE, "lm", 6, 2)

    # la cuota en grande y el botón
    px0, px1 = W - m - 320, W - m
    pmid = (px0 + px1) / 2
    _text(img, (pmid, 240), "CUOTA", _nfont(22, "SemiBold"), DIM, "mm")
    _ntext(img, (pmid, 330), f"{pick['price']:.2f}".replace(".", ","), _nfont(110), GOLD, GOLD_CORE, "mm", wide=16, near=5)
    ImageDraw.Draw(img).rounded_rectangle((px0 + 10, 430, px1 - 10, 494), 32, fill=(251, 191, 36))
    _text(img, (pmid, 462), "DESBLOQUEAR EN VIP", _nfont(26, "Bold"), (10, 10, 14), "mm")
    _text(img, (W / 2, H - 26), "+18 · La ludopatía es un riesgo del juego · juegoseguro.es", _nfont(16, "Regular"), DIM, "mm")
    return _png(img)


def render_fact(fact: dict, photo=None, home_logo=None, away_logo=None) -> bytes:
    """Dato de un jugador para X (1200x675), con la estructura de la tarjeta de pick: partido, foto, la media de puntos en
    grande, cuánto cambia, seis casillas y los últimos partidos. Lo montan las rachas y las bajas (x_replies).

    fact: name, game (como en un pick), points, sub, tag, gap, gap_sub, tiles [(título, valor, pie, sube: bool | None)],
    games (del más nuevo al más viejo), line (la media de referencia), chart (título, nota y si es buena) y oks (opcional: cuáles van en verde)."""
    W, H, m = 1200, 675, 44
    img = _background(W, H)
    d = ImageDraw.Draw(img)
    _match_panel(img, d, fact["game"], home_logo, away_logo, m, W)
    c, core = (N_GREEN, N_GREEN_CORE) if fact["gap"] >= 0 else (N_RED, N_RED_CORE)
    _circle_photo(img, photo, m + 105, 215, 105)
    nx = m + 240
    s, f = _fit_size(d, _clean(fact["name"]).upper(), (46, 40, 34), 520)
    _ntext(img, (nx, 160), s, f, ORANGE, ORANGE_CORE, "lm")
    _ntext(img, (nx, 232), f"{_dec(fact['points'])} PUNTOS", _nfont(64, "Bold Condensed"), c, core, "lm", wide=14, near=4)
    _text(img, (nx + 2, 282), *_fit_size(d, _clean(fact["sub"]).upper(), (19, 17), 530, "SemiBold"), DIM, "lm")

    _panel(img, (830, 120, W - m, 290), c, core, 18)
    cx = 830 + (W - m - 830) / 2
    s, f = _fit_size(d, _clean(fact["tag"]).upper(), (26, 23, 20), W - m - 860, "Bold Condensed")
    _ntext(img, (cx, 150), s, f, c, core, "mm", wide=6, near=2)
    _ntext(img, (cx, 208), _dec(fact["gap"], "+"), _nfont(62), c, core, "mm", wide=12, near=4)
    _text(img, (cx, 262), *_fit_size(d, _clean(fact["gap_sub"]).upper(), (20, 18, 16), W - m - 856, "SemiBold"), TXT, "mm")

    tw = (W - 2 * m - (len(fact["tiles"]) - 1) * 14) / len(fact["tiles"])
    for i, (label, value, foot, up) in enumerate(fact["tiles"]):
        x0 = m + i * (tw + 14)
        tc, tcore = (EDGE, TXT) if up is None else (N_GREEN, N_GREEN_CORE) if up else (N_RED, N_RED_CORE)
        _panel(img, (x0, 328, x0 + tw, 440), tc, tcore if up is not None else EDGE_CORE, 14, wide=6, near=2)
        _text(img, (x0 + tw / 2, 349), *_fit_size(d, _clean(label).upper(), (16, 14), tw - 16, "SemiBold"), DIM, "mm")
        _ntext(img, (x0 + tw / 2, 388), value, _nfont(38), tc, tcore, "mm", wide=7, near=3)
        _text(img, (x0 + tw / 2, 423), *_fit_size(d, _clean(foot).upper(), (15, 13), tw - 16, "SemiBold"), DIM, "mm")

    _games_chart(img, d, m, W, {"games": fact["games"], "stat": "pts", "side": "over", "line": round(fact["line"], 1)},
                 fact["chart"], fact.get("oks"))  # fmt: skip
    _text(img, (W / 2, H - 14), "+18 · La ludopatía es un riesgo del juego · juegoseguro.es", _nfont(15, "Regular"), DIM, "mm")
    return _png(img)


def _dec(x: float, sign: str = "") -> str:
    return f"{x:{sign}.1f}".replace(".", ",")

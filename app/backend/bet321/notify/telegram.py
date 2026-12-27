"""Envíos a los canales de Telegram (privado VIP y público) con la API oficial de Bot."""

import html
import json
import logging
import os
import re
from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import httpx

from bet321.notify.card import hit_count
from bet321.notify.discord import (
    RESULT_ES,
    RESULT_ICON,
    STAT_SHORT,
    bet_text,
    units_text,
    score,
)

log = logging.getLogger(__name__)
logging.getLogger("httpx").setLevel(logging.WARNING)  # httpx registra la URL, y la de Telegram lleva el token
MADRID = ZoneInfo("Europe/Madrid")
API = "https://api.telegram.org/bot{token}/{method}"
# la dirección propia (por Amazon CloudFront): no la cortan los bloqueos de LaLiga como a pages.dev o workers.dev
WEB_URL = "https://gipsy365.com"
LEGAL_PUBLIC = "+18 · La ludopatía es un riesgo del juego · juegoseguro.es"
LEGAL_PRIVATE = "+18 · juegoseguro.es"
HISTORY_URL = f"{WEB_URL}/?view=bank"
VIP_PRICE = "10 € a la semana"  # shortcut: precio escrito a mano; si cambia en Whop, cambiarlo aquí
SPORT_ICON = {"nba": "🏀", "football": "⚽"}


def _cfg() -> tuple[str | None, str | None, str | None, str | None]:
    return (
        os.environ.get("TELEGRAM_BOT_TOKEN") or None,
        os.environ.get("TELEGRAM_PUBLIC_CHAT_ID") or None,
        os.environ.get("TELEGRAM_PRIVATE_CHAT_ID") or None,
        os.environ.get("WHOP_URL") or None,
    )


def _esc(s: object) -> str:
    return html.escape(str(s), quote=False)


def _sport_label(sport: str) -> str:
    return "NBA" if sport == "nba" else "FÚTBOL"


def _num(x: float, d: int = 2) -> str:
    return f"{x:.{d}f}".replace(".", ",")


def _units(x: float) -> str:
    return f"{x:+.2f} u".replace(".", ",")


def _when(start: str, now: datetime | None = None) -> str:
    """"Hoy a las 21:00", "Esta madrugada a las 02:00", "Mañana a las 18:30" o "13/12 a las 20:00" (hora de Madrid)."""
    at = datetime.fromisoformat(start).astimezone(MADRID)
    today = (now or datetime.now(MADRID)).astimezone(MADRID).date()
    days = (at.date() - today).days
    if days == 0:
        return f"Hoy a las {at:%H:%M}"
    if days == 1:
        return f"{'Esta madrugada' if at.hour < 8 else 'Mañana'} a las {at:%H:%M}"
    return f"{at:%d/%m} a las {at:%H:%M}"


def _game(game: dict) -> str:
    return f"{game['home']['name']} vs {game['away']['name']}"


def _bet(pick: dict) -> str:
    """"Jayson Tatum · Más de 21,5 puntos"; los de equipo, como en Discord ("Gana Lakers")."""
    if not pick.get("player"):
        return bet_text(pick)
    side, line = pick.get("bet_side", pick["side"]), pick.get("bet_line", pick["line"])
    stat = STAT_SHORT.get(pick["market"], pick["market"])
    return f"{pick['player']['name']} · {'Más' if side == 'over' else 'Menos'} de {_num(line, 1).removesuffix(',0')} {stat}"


def _quote(lines: list[str]) -> str:
    return f"<blockquote>{chr(10).join(_esc(x) for x in lines)}</blockquote>" if lines else ""


def _min_price(pick: dict) -> float:
    from bet321.tracking import conservative_prob  # perezoso: tracking importa notify

    return round(1 / conservative_prob(pick), 2)


def record_line(record: dict | None) -> str | None:
    """Cómo va el VIP: "VIP este mes: 7 de 10 ✅ · +4,30 u", o el último resultado mientras haya pocos."""
    if not record or not record.get("decided"):
        return None
    if record["decided"] >= 5:
        return f"📈 VIP este mes: <b>{record['won']} de {record['decided']}</b> ✅ · <b>{_units(record['units'])}</b>"
    last = record["last"]
    return f"📈 Último VIP: {RESULT_ICON[last.result]} {RESULT_ES[last.result].lower()} ({_units(record['last_units'])})"


def whop_markup(url: str | None = None) -> dict | None:
    url = url or _cfg()[3]
    if not url:
        return None
    return {"inline_keyboard": [[{"text": f"🔓 Entrar al VIP · {VIP_PRICE}", "url": url}]]}


def history_markup() -> dict:
    return {"inline_keyboard": [[{"text": "📊 Ver historial completo", "url": HISTORY_URL}]]}


def send_message(chat_id: str, text: str, reply_markup: dict | None = None, silent: bool = False,
                 token: str | None = None) -> int | bool:
    """El id del mensaje enviado (para poder borrarlo luego), o False si no salió."""
    token = token or _cfg()[0]
    if not token or not chat_id:
        return False
    payload: dict = {
        "chat_id": chat_id,
        "text": text[:4096],
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
        "disable_notification": silent,
    }
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = httpx.post(API.format(token=token, method="sendMessage"), json=payload, timeout=15)
        ok = r.status_code == 200 and r.json().get("ok", False)
        if not ok:
            log.warning("Telegram sendMessage %s -> %s", r.status_code, r.text[:200])
            return False
        return r.json()["result"]["message_id"]
    except httpx.HTTPError as exc:
        log.warning("Error HTTP al enviar a Telegram (%s)", type(exc).__name__)
        return False


def send_photo(chat_id: str, png: bytes, caption: str, reply_markup: dict | None = None, silent: bool = False,
               token: str | None = None) -> int | bool:
    """El id del mensaje enviado, o False si no salió."""
    token = token or _cfg()[0]
    if not token or not chat_id:
        return False
    data: dict = {
        "chat_id": chat_id,
        "caption": caption[:1024],
        "parse_mode": "HTML",
        "disable_notification": "true" if silent else "false",
    }
    if reply_markup:
        data["reply_markup"] = json.dumps(reply_markup)
    try:
        r = httpx.post(
            API.format(token=token, method="sendPhoto"),
            data=data,
            files={"photo": ("pick.png", png, "image/png")},
            timeout=20,
        )
        ok = r.status_code == 200 and r.json().get("ok", False)
        if not ok:
            log.warning("Telegram sendPhoto %s -> %s", r.status_code, r.text[:200])
            return False
        return r.json()["result"]["message_id"]
    except httpx.HTTPError as exc:
        log.warning("Error HTTP al enviar a Telegram (%s)", type(exc).__name__)
        return False


def vip_caption(pick: dict, now: datetime | None = None) -> str:
    game = pick["game"]
    units = pick.get("units") or 1.0
    k, n = hit_count(pick["games"], pick["stat"], pick["side"], pick["line"])
    lines = [
        f"<b>★ PICK VIP · {_sport_label(game['sport'])}</b>",
        f"{_esc(_game(game))} · {_when(game['start_time'], now)}",
        "",
        f"🎯 <b>{_esc(_bet(pick))}</b>",
        f"💶 Cuota <b>{_num(pick['price'])}</b> en {_esc(pick['bookmaker'])}",
        f"✋ No apostar por debajo de <b>{_num(_min_price(pick))}</b>",
        f"📊 Stake <b>{_esc(units_text(units))}</b> · Lo cumple en <b>{k} de sus últimos {n} partidos</b>",
    ]
    pros = [r for r in (pick.get("pros") or pick.get("insights") or pick.get("reasons") or []) if r][:3]
    cons = [r for r in (pick.get("cons") or []) if r][:2]
    if pros or cons:
        why = (["<b>Por qué puede salir</b>"] + [f"• {_esc(r)}" for r in pros] if pros else []) + (
            ["<b>Riesgo</b>"] + [f"• {_esc(r)}" for r in cons] if cons else [])
        lines.append(f"<blockquote>{chr(10).join(why)}</blockquote>")
    lines.append(f"<i>{LEGAL_PRIVATE}</i>")
    return "\n".join(lines)


def public_vip_teaser(pick: dict, record: dict | None = None) -> str:
    """Sin hora ni partido: con la hora ya se adivina qué partido es."""
    game = pick["game"]
    lines = [
        f"<b>🔒 PICK VIP DE HOY · {_sport_label(game['sport'])}</b>",
        "Ya está en el canal VIP.",
        "",
        f"💶 Cuota <b>{_num(pick['price'])}</b>",
    ]
    if line := record_line(record):
        lines.append(line)
    lines.append(f"<i>{LEGAL_PUBLIC}</i>")
    return "\n".join(lines)


def public_pick_caption(pick: dict, why: str, more: int, now: datetime | None = None) -> str:
    """El pick del día del canal gratis. why: la frase del porqué; more: cuántos picks gratis más hay."""
    game = pick["game"]
    lines = [
        f"<b>{SPORT_ICON.get(game['sport'], '🎯')} PICK DEL DÍA · {_sport_label(game['sport'])}</b>",
        f"{_esc(_game(game))} · {_when(game['start_time'], now)}",
        "",
        f"🎯 <b>{_esc(_bet(pick))}</b>",
        f"💶 Cuota <b>{_num(pick['price'])}</b> en {_esc(pick['bookmaker'])} <i>(vale hasta {_num(_min_price(pick))})</i>",
        "",
        _esc(why),
    ]
    if more > 0:
        lines += ["", f"Hoy hay {f'{more} picks gratis más' if more > 1 else 'otro pick gratis'} 👇"]
    return "\n".join([*lines, "", f"<i>{LEGAL_PUBLIC}</i>"])


def _result_line(lg) -> str:
    from bet321.tracking import units_profit

    value = "" if lg.value is None else f" ({lg.value:g})".replace(".", ",")
    star = "★ VIP " if getattr(lg, "vip", False) else ""
    return f"{RESULT_ICON[lg.result]} {star}{_esc(lg.bet or lg.title)}{value} · {_units(units_profit(lg))}"


def jornada_summary_text(done: list, label: str) -> str | None:
    """Resumen de la jornada con todos los picks (aciertos y fallos) y su balance en unidades."""
    from bet321.tracking import units_profit

    if not done:
        return None
    decided = [lg for lg in done if lg.result in ("win", "loss")]
    won = sum(lg.result == "win" for lg in decided)
    total = sum(units_profit(lg) for lg in done)
    rows = sorted(done, key=lambda lg: (not getattr(lg, "vip", False), lg.result != "win"))
    lines = [f"<b>📋 JORNADA {_esc(label)} · {won} de {len(decided)} · {_units(total)}</b>", ""]
    lines += [_result_line(lg) for lg in rows[:30]]
    if len(rows) > 30:
        lines.append(f"…y {len(rows) - 30} más en la web")
    lines += ["", f"<i>{LEGAL_PUBLIC}</i>"]
    return "\n".join(lines)


def vip_result_text(lg, record: dict | None = None) -> str:
    from bet321.tracking import units_profit

    title = {"win": "★ VIP GANADO ✅", "loss": "★ VIP PERDIDO ❌"}.get(lg.result, "★ VIP DEVUELTO ➖")
    lines = [f"<b>{title}</b>", _esc(lg.bet or lg.title)]
    made = f"Hizo <b>{lg.value:g}</b> · ".replace(".", ",") if lg.value is not None else ""
    lines.append(f"{made}cuota {_num(lg.price)} · <b>{_units(units_profit(lg))}</b>")
    if record and record.get("decided", 0) >= 5 and (line := record_line(record)):  # con menos, repetiría este mismo
        lines.append(line)
    lines.append(f"<i>{LEGAL_PUBLIC}</i>")
    return "\n".join(lines)


def no_vip_text(sport: str, games: int) -> str:
    n = f"Solo hay {games} partido" if games == 1 else f"Hay {games} partidos"
    return "\n".join([
        f"<b>★ Hoy no hay pick VIP de {_sport_label(sport)}</b>",
        f"{n} con picks y ninguno llega al nivel VIP (ventaja de +7,5 % o más).",
        "Preferimos no publicar a publicar por publicar. Mañana más.",
    ])


def send_vip_pick(pick: dict, vip_png: bytes | None, teaser_png: bytes | None = None, record: dict | None = None,
                  silent: bool = False) -> tuple[int | bool, int | bool, list[tuple[str, int]]]:
    """El pick VIP al canal privado (tarjeta dorada) y su aviso, con la tarjeta bloqueada (silueta y cuota) y el botón de Whop, al público.
    Devuelve (id privado, id público, [(chat, id)] de lo enviado) para poder borrarlos luego."""
    token, pub, priv, whop = _cfg()
    priv_ok = False
    if priv:
        cap = vip_caption(pick)
        priv_ok = send_photo(priv, vip_png, cap, silent=silent, token=token) if vip_png else send_message(
            priv, cap, silent=silent, token=token
        )
    pub_ok = False
    if pub:
        cap = public_vip_teaser(pick, record)
        pub_ok = send_photo(pub, teaser_png, cap, reply_markup=whop_markup(whop), silent=silent, token=token) if teaser_png \
            else send_message(pub, cap, reply_markup=whop_markup(whop), silent=silent, token=token)
    return priv_ok, pub_ok, [(c, m) for c, m in ((priv, priv_ok), (pub, pub_ok)) if m]


def edit_message(chat_id: str, message_id: int, text: str, reply_markup: dict | None = None,
                 token: str | None = None, photo: bool = False) -> bool | None:
    """True si quedó editado (o ya decía eso); False si el mensaje ya no existe; None si falló por otra cosa. photo: si es el
    texto de debajo de una imagen, que se queda."""
    token = token or _cfg()[0]
    if not token or not chat_id:
        return None
    payload: dict = {"chat_id": chat_id, "message_id": message_id, "parse_mode": "HTML",
                     **({"caption": text[:1024]} if photo else {"text": text[:4096], "disable_web_page_preview": True})}  # fmt: skip
    if reply_markup:
        payload["reply_markup"] = reply_markup
    try:
        r = httpx.post(API.format(token=token, method="editMessageCaption" if photo else "editMessageText"), json=payload, timeout=15)
    except httpx.HTTPError as exc:
        log.warning("Error HTTP al editar en Telegram (%s)", type(exc).__name__)
        return None
    if r.status_code == 200 or "not modified" in r.text:
        return True
    log.warning("Telegram edit %s -> %s", r.status_code, r.text[:200])
    return False if "not found" in r.text else None


def public_day_text(sport: str, day, rows: list, out: set[int] = frozenset(), title: str = "📋 Picks de hoy", limit: int = 4096) -> str:
    """El mensaje del canal público con los picks de una jornada, o lo que va debajo de unas tarjetas. rows: [(PickLog, inicio,
    "LAL-BOS")] por hora; out: los picks cuyo jugador es baja."""
    lines = []
    for lg, start, match in rows:
        at = start.replace(tzinfo=start.tzinfo or UTC).astimezone(MADRID)
        line = f"{at:%H:%M} · {_esc(match)} · <b>{_esc(lg.bet or lg.title)}</b> · {_num(lg.price)} {_esc(lg.bookmaker)} · " \
               f"{_esc(units_text(lg.units))}"
        if lg.id in out:
            line += " · 🚑 no juega"
        elif lg.withdrawn_at and not lg.result:  # 14/12: sin tachar; quien quiera la apuesta igual (el usuario)
            line += " · 📉 ya no lo recomendamos"
        if lg.result:
            line = f"{RESULT_ICON[lg.result]} {line}"
        lines.append(line)
    head = f"<b>{title} · {_sport_label(sport)} · {day:%d/%m}</b>\n\n"
    foot = f"\n\n<i>{LEGAL_PUBLIC}</i>"
    for shown in range(len(lines), 0, -1):  # si no cabe en lo que deja Telegram, los últimos van a la web
        more = [f"…y {len(lines) - shown} más en la web"] if shown < len(lines) else []
        if len(text := head + "\n".join(lines[:shown] + more) + foot) <= limit:
            return text
    return head + f"{len(lines)} picks en la web" + foot


def send_public_day(text: str, message_id: int | None, silent: bool = False) -> int | bool:
    """Edita el mensaje de la jornada; si ya no existe (o aún no hay), manda uno nuevo. Devuelve su id."""
    token, pub, _, _ = _cfg()
    if not pub:
        return False
    if message_id:
        ok = edit_message(pub, message_id, text, reply_markup=history_markup(), token=token)
        if ok is not False:  # editado, o fallo pasajero: no duplicar el mensaje
            return message_id if ok else False
    return send_message(pub, text, reply_markup=history_markup(), silent=silent, token=token)


def send_cards(pngs: list[bytes], text: str) -> int | bool:
    """Las tarjetas de unos picks en el canal gratis, juntas (hasta 10) y en silencio, con `text` debajo. Devuelve el id del mensaje del texto."""
    token, pub, _, _ = _cfg()
    if not token or not pub:
        return False
    if len(pngs) == 1:  # un álbum tiene que llevar dos fotos o más
        return send_photo(pub, pngs[0], text, silent=True, token=token)
    media = [{"type": "photo", "media": f"attach://{i}"} for i in range(len(pngs))]
    media[0] |= {"caption": text, "parse_mode": "HTML"}
    try:
        r = httpx.post(API.format(token=token, method="sendMediaGroup"), timeout=60,
                       data={"chat_id": pub, "media": json.dumps(media), "disable_notification": "true"},
                       files={str(i): (f"{i}.png", png, "image/png") for i, png in enumerate(pngs)})  # fmt: skip
    except httpx.HTTPError as exc:
        log.warning("Error HTTP al enviar a Telegram (%s)", type(exc).__name__)
        return False
    if r.status_code != 200:
        log.warning("Telegram sendMediaGroup %s -> %s", r.status_code, r.text[:200])
        return False
    return r.json()["result"][0]["message_id"]


def edit_cards(message_id: int, text: str) -> bool | None:
    return edit_message(_cfg()[1], message_id, text, photo=True)


def delete_message(chat_id: str, message_id: int, token: str | None = None) -> bool:
    """Borra un mensaje del bot (Telegram solo deja en las 48 h siguientes)."""
    token = token or _cfg()[0]
    try:
        r = httpx.post(API.format(token=token, method="deleteMessage"), json={"chat_id": chat_id, "message_id": message_id},
                       timeout=15)
        return r.status_code in (200, 400)  # 400: ya no estaba o es demasiado viejo; no hay nada más que hacer
    except httpx.HTTPError:
        return False


def drop_public(message_id: int) -> bool:
    _, pub, _, _ = _cfg()
    return bool(pub) and delete_message(pub, message_id)


PICKS_MARKUP = {"inline_keyboard": [[{"text": "📋 Ver todos los picks de hoy", "url": f"{WEB_URL}/?view=picks"}]]}


def send_pick_of_day(png: bytes, caption: str) -> int | bool:
    token, pub, _, _ = _cfg()
    return bool(pub) and send_photo(pub, png, caption, reply_markup=PICKS_MARKUP, token=token)


def void_pick_of_day(message_id: int, player: str, bet: str, when: str) -> bool:
    """El pick del día de un jugador que es baja: el texto de debajo de la tarjeta pasa a decirlo. False: reintentar."""
    token, pub, _, _ = _cfg()
    text = "\n".join([f"<b>🚑 PICK ANULADO · {_esc(player)} no juega {when}</b>", "", f"<s>🎯 {_esc(bet)}</s>", "",
                      "Si ya lo habías apostado, lo normal es que la casa te devuelva el dinero.", "", "Los demás picks gratis de hoy 👇", "",
                      f"<i>{LEGAL_PUBLIC}</i>"])  # fmt: skip
    return bool(pub) and edit_message(pub, message_id, text, reply_markup=PICKS_MARKUP, token=token, photo=True) is not None


def results_caption(done: list, label: str) -> str:
    from bet321.tracking import units_profit

    count = lambda result, word: f"{(n := sum(lg.result == result for lg in done))} {word}{'s' * (n != 1)}"
    lines = [f"<b>📋 Resultados del {_esc(label)}: {count('win', 'acierto')} y {count('loss', 'fallo')} · "
             f"{_units(sum(units_profit(lg) for lg in done))}</b>", "",
             "En la imagen están todos, los que salieron y los que no."]  # fmt: skip
    lines += [_result_line(lg) for lg in done if lg.vip]
    return "\n".join([*lines, "", f"<i>{LEGAL_PUBLIC}</i>"])


def send_results(done: list, label: str, png: bytes | None, silent: bool = False) -> int | bool:
    """Los resultados de la jornada al canal gratis: imagen con todos los picks; sin ella, la lista en texto."""
    token, pub, _, whop = _cfg()
    if not pub:
        return False
    rows = history_markup()["inline_keyboard"]
    if whop and any(lg.vip for lg in done):
        rows = rows + whop_markup(whop)["inline_keyboard"]
    markup = {"inline_keyboard": rows}
    if png:
        return send_photo(pub, png, results_caption(done, label), reply_markup=markup, silent=silent, token=token)
    return send_message(pub, jornada_summary_text(done, label), reply_markup=markup, silent=silent, token=token)


def send_recap(logs: list, title: str, png: bytes) -> int | bool:
    """El balance de una semana o de un mes al canal gratis, con su calendario y en silencio."""
    from bet321.tracking import units_profit

    won, lost = (sum(lg.result == r for lg in logs) for r in ("win", "loss"))
    text = f"<b>📅 {_esc(title)}</b>\n\n{score(won, lost)}\n💰 <b>{_units(sum(map(units_profit, logs)))}</b>\n\n<i>{LEGAL_PUBLIC}</i>"
    token, pub, _, _ = _cfg()
    return bool(pub) and send_photo(pub, png, text, reply_markup=history_markup(), silent=True, token=token)


def send_vip_result(lg, record: dict | None = None, silent: bool = False) -> list[tuple[str, int]]:
    """El resultado del VIP, al canal VIP en cuanto acaba; en el gratis sale con los demás a las 10:00 (send_results).
    Devuelve [(chat, id)] de lo enviado."""
    token, _, priv, _ = _cfg()
    mid = priv and send_message(priv, vip_result_text(lg, record), silent=silent, token=token)
    return [(priv, mid)] if mid else []


def send_vip_note(lg, reason: str, before: int | None = None, silent: bool = False) -> list[tuple[str, int]]:
    """Un pick VIP que se retira o vuelve a valer, al canal VIP. reason: el aviso de Discord; before: su aviso anterior, que se
    corrige en vez de mandar otro. Devuelve [(chat, id)] de lo enviado."""
    token, _, priv, _ = _cfg()
    text = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", _esc(reason))
    text = f"<b>★ VIP · {_esc(lg.bet or lg.title)}</b>\n{text}"
    if priv and before and edit_message(priv, before, text, token=token) is not False:  # False: lo han borrado
        return []
    mid = priv and send_message(priv, text, silent=silent, token=token)
    return [(priv, mid)] if mid else []


def send_no_vip(sport: str, games: int, silent: bool = False) -> bool:
    token, _, priv, _ = _cfg()
    return bool(priv) and send_message(priv, no_vip_text(sport, games), silent=silent, token=token)

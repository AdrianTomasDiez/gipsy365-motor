"""Envíos a los canales de Telegram (privado VIP y público) con la API oficial de Bot."""

import html
import json
import logging
import os
from datetime import datetime
from zoneinfo import ZoneInfo

import httpx

from bet321.notify.discord import bet_text, match, units_text

log = logging.getLogger(__name__)
MADRID = ZoneInfo("Europe/Madrid")
API = "https://api.telegram.org/bot{token}/{method}"
WEB_URL = "https://gipsy365.pages.dev"
LEGAL_PUBLIC = "+18 · La ludopatía es un riesgo del juego · juegoseguro.es"
LEGAL_PRIVATE = "+18 · juegoseguro.es"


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


def _ev(pick: dict) -> float:
    from bet321.tracking import conservative_prob

    return conservative_prob(pick) * pick["price"] - 1


def whop_markup(url: str | None = None) -> dict | None:
    url = url or _cfg()[3]
    if not url:
        return None
    return {"inline_keyboard": [[{"text": "🔓 Desbloquear en Gipsy365 VIP", "url": url}]]}


def send_message(chat_id: str, text: str, reply_markup: dict | None = None, silent: bool = False,
                 token: str | None = None) -> bool:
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
        return ok
    except httpx.HTTPError:
        log.exception("Telegram sendMessage failed")
        return False


def send_photo(chat_id: str, png: bytes, caption: str, reply_markup: dict | None = None, silent: bool = False,
               token: str | None = None) -> bool:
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
        return ok
    except httpx.HTTPError:
        log.exception("Telegram sendPhoto failed")
        return False


def vip_caption(pick: dict) -> str:
    game = pick["game"]
    start = datetime.fromisoformat(game["start_time"]).astimezone(MADRID)
    units = pick.get("units") or 1.0
    profit_u = units * (pick["price"] - 1)
    lines = [
        f"<b>★ GIPSY365 VIP · {_sport_label(game['sport'])}</b>",
        f"{_esc(match(game))} · {start:%d/%m %H:%M}",
        f"🎯 <b>{_esc(bet_text(pick))}</b>",
        f"💰 Cuota: <b>{pick['price']:.2f}</b> ({_esc(pick['bookmaker'])})",
        f"📈 EV: <b>{_ev(pick):+.1%}</b> · Prob.: <b>{pick['prob']:.0%}</b> · Stake: <b>{_esc(units_text(units))}</b> (+{profit_u:.2f} u)",
    ]
    reasons = [r for r in (pick.get("reasons") or []) if r][:3]
    if reasons:
        lines.append("• " + "\n• ".join(_esc(r) for r in reasons))
    lines.append(f"<i>{LEGAL_PRIVATE}</i>")
    return "\n".join(lines)


def public_vip_teaser(pick: dict) -> str:
    game = pick["game"]
    units = pick.get("units") or 1.0
    return "\n".join([
        f"<b>🔥 PICK VIP DISPONIBLE · {_sport_label(game['sport'])}</b>",
        f"💰 Cuota: <b>{pick['price']:.2f}</b> · EV: <b>{_ev(pick):+.1%}</b> · Stake: <b>{_esc(units_text(units))}</b>",
        "🔒 Pick nº1 de la jornada ya publicado en el canal VIP.",
        f"<i>{LEGAL_PUBLIC}</i>",
    ])


def public_pick_caption(pick: dict) -> str:
    game = pick["game"]
    units = pick.get("units") or 1.0
    return "\n".join([
        f"<b>🎯 PICK {_sport_label(game['sport'])}</b> · {_esc(match(game))}",
        f"<b>{_esc(bet_text(pick))}</b>",
        f"💰 Cuota: <b>{pick['price']:.2f}</b> ({_esc(pick['bookmaker'])}) · EV: <b>{_ev(pick):+.1%}</b> · Stake: <b>{_esc(units_text(units))}</b>",
        f"<i>{LEGAL_PUBLIC}</i>",
    ])


def positive_summary_text(done: list, label: str, for_x: bool = False) -> str | None:
    """Resumen solo de aciertos del día (suma positiva de unidades ganadas), con enlace al historial completo."""
    from bet321.tracking import units_profit

    wins = [lg for lg in done if lg.result == "win"]
    if not wins:
        return None
    total_u = sum(units_profit(lg) for lg in wins)
    if for_x:
        lines = [f"🔥 ACIERTOS GIPSY365 ({label}): +{total_u:.2f} u", ""]
        for lg in wins[:6]:
            lines.append(f"✅ {lg.bet or lg.title} @ {lg.price:.2f} (+{units_profit(lg):.2f} u)")
        lines += ["", f"📊 Historial completo: {WEB_URL}", LEGAL_PUBLIC]
        return "\n".join(lines)
    lines = [f"<b>🔥 ACIERTOS DE LA JORNADA ({_esc(label)})</b>", ""]
    for lg in wins:
        lines.append(f"✅ {_esc(lg.bet or lg.title)} @ <b>{lg.price:.2f}</b> (+{units_profit(lg):.2f} u)")
    lines += [
        "",
        f"💰 Total sumado en aciertos: <b>+{total_u:.2f} u</b>",
        f"📊 Historial completo verificado: {WEB_URL}",
        f"<i>{LEGAL_PUBLIC}</i>",
    ]
    return "\n".join(lines)


def send_vip_pick(pick: dict, vip_png: bytes | None, silent: bool = False) -> tuple[bool, bool]:
    """Envía el pick VIP al canal privado (tarjeta dorada) y su teaser con botón Whop al canal público."""
    token, pub, priv, whop = _cfg()
    priv_ok = False
    if priv:
        cap = vip_caption(pick)
        priv_ok = send_photo(priv, vip_png, cap, silent=silent, token=token) if vip_png else send_message(
            priv, cap, silent=silent, token=token
        )
    pub_ok = False
    if pub:
        pub_ok = send_message(pub, public_vip_teaser(pick), reply_markup=whop_markup(whop), silent=silent, token=token)
    return priv_ok, pub_ok


def send_public_pick(pick: dict, png: bytes | None, silent: bool = False) -> bool:
    """Envía un pick normal al canal público de Telegram."""
    token, pub, _, _ = _cfg()
    if not pub:
        return False
    cap = public_pick_caption(pick)
    return send_photo(pub, png, cap, silent=silent, token=token) if png else send_message(
        pub, cap, silent=silent, token=token
    )


def send_positive_summary(done: list, label: str, silent: bool = False) -> bool:
    """Envía al canal público de Telegram el resumen solo de aciertos del día."""
    token, pub, _, whop = _cfg()
    if not pub or not (text := positive_summary_text(done, label)):
        return False
    return send_message(pub, text, reply_markup=whop_markup(whop), silent=silent, token=token)

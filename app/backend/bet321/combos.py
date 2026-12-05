"""Combinadas "fun bet" para freebets de Winamax: una de NBA y otra de fútbol al día, con los logros de los jugadores.

El motor manda un borrador con botón "Publicar" a un canal privado (con el bot: un webhook no puede llevar botones);
el dueño la monta en Winamax, pulsa el botón y escribe la cuota y la freebet en el Worker de Cloudflare, que lanza
el workflow en modo combo (COMBO="<id>:<cuota>:<freebet>") para publicar la tarjeta final en el canal público.
"""

import logging
import os
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select

from bet321.collectors import winamax
from bet321.db import SessionLocal
from bet321.models import AlertSent, Combo, Odds, Player, Team
from bet321.notify import alerts, card, discord, images
from bet321.odds_api import _latest
from bet321.picks import prop_rows

log = logging.getLogger(__name__)

MADRID = card.MADRID
NBA_BETS = {"player_points": "PUNTOS", "player_rebounds": "REBOTES", "player_assists": "ASISTENCIAS",
            "player_threes": "TRIPLES", "player_steals": "ROBOS", "player_blocks": "TAPONES"}  # fmt: skip
FOOTBALL_BETS = {"player_goals": "MARCA", "player_shots_on_target": "TIROS A PUERTA"}
MIN_PRICE, MAX_PRICE, MIN_PROB = 1.30, 2.20, 0.60
MAX_LEGS, MIN_LEGS = {"nba": 4, "football": 3}, 3
DRAFT_AT = {"football": time(11), "nba": time(17)}  # hora de Madrid: con las cuotas del día ya puestas
TITLES = {"nba": "Combinada NBA", "football": "Combinada fútbol"}
WEBHOOKS = {"nba": "DISCORD_WEBHOOK_COMBOS_NBA", "football": "DISCORD_WEBHOOK_COMBOS_FOOTBALL"}


def _window(sport: str, day: date) -> tuple[datetime, datetime]:
    """NBA: la noche de Madrid de ese día (de 12:00 a 12:00 del siguiente); fútbol: los que empiezan ese día."""
    start = datetime.combine(day, time(12) if sport == "nba" else time(0), MADRID)
    return start, start + timedelta(days=1)


def _bet(sport: str, market: str, line: float) -> str | None:
    n = int(line + 0.5)  # "más de N - 0,5" = "N o más"
    if sport == "nba":
        return f"+{n} {NBA_BETS[market]}" if market in NBA_BETS else None
    if market == "player_goals":
        return "MARCA" if n == 1 else None  # 2+ goles casi nunca llega a 1,30-2,20 con prob. 0,60
    return f"+{n} TIROS A PUERTA" if market == "player_shots_on_target" else None


def pick_legs(session, sport: str, day: date) -> list[dict]:
    """Selecciones de la combinada: logros de Winamax (cuota 1,30-2,20) con prob. >= 0,60, la de más prob. de cada
    partido (dos del mismo partido son un MyMatch y Winamax cambia la cuota). Lista vacía si no llegan a 3."""
    start, end = _window(sport, day)
    rows = [a for a, _ in prop_rows(session, sport, within=timedelta(hours=48))  # mismo análisis y bajas que los picks
            if a["side"] == "over" and start <= datetime.fromisoformat(a["game"]["start_time"]) < end]  # fmt: skip
    if not rows:
        return []
    prices = {
        (o.game_id, o.market, o.player_id, o.line): o.price
        for o, _ in _latest(session, Odds.game_id.in_({a["game"]["id"] for a in rows}), Odds.bookmaker == winamax.BOOKMAKER)
        if o.side == "over" and o.player_id and (o.ref == winamax.LOGRO if sport == "nba" else o.market in FOOTBALL_BETS)
    }  # fmt: skip
    found = []
    for a in rows:
        price = prices.get((a["game"]["id"], a["market"], a["player"]["id"], a["line"]))
        bet = _bet(sport, a["market"], a["line"])
        if price and bet and MIN_PRICE <= price <= MAX_PRICE and a["prob"] >= MIN_PROB:
            found.append((a, price, bet))
    legs, games = [], set()
    for a, price, bet in sorted(found, key=lambda x: -x[0]["prob"]):
        g = a["game"]
        if g["id"] in games:
            continue
        games.add(g["id"])
        rates = {k: [h, n] for k, h, n, *_ in a.get("rates", []) if k in ("L5", "L10", "L20")}  # para la tarjeta
        legs.append({"name": a["player"]["name"], "bet": bet, "price": price, "prob": round(a["prob"], 3), "rates": rates,
                     "player_id": a["player"]["id"], "game_id": g["id"], "home": g["home"]["short_name"],
                     "away": g["away"]["short_name"], "home_id": g["home"]["id"], "away_id": g["away"]["id"]})  # fmt: skip
        if len(legs) == MAX_LEGS[sport]:
            break
    return legs if len(legs) >= MIN_LEGS else []


def _with_images(session, sport: str, legs: list[dict]) -> list[dict]:
    """Las selecciones guardadas con su foto (solo si es la cara del jugador: _head_crop cortaría un escudo) y escudos."""
    out = []
    for leg in legs:
        player = session.get(Player, leg["player_id"])
        team = player and player.team_id and session.get(Team, player.team_id)
        out.append(leg | {"photo": images.player_photo(player, sport, team or None),
                          "home_logo": images.team_logo(session.get(Team, leg["home_id"])),
                          "away_logo": images.team_logo(session.get(Team, leg["away_id"]))})  # fmt: skip
    return out


def render(session, combo: Combo) -> bytes:
    legs = _with_images(session, combo.sport, combo.legs)
    return card.render_combo(TITLES[combo.sport], f"{combo.day:%d/%m}", legs, price=combo.price)


def _key(sport: str, day: date) -> str:
    return f"cloud:combo:{sport}:{day}"


def post_draft(sport: str, day: date) -> bool:
    """Elige la combinada del día y manda el borrador con el botón "Publicar". False si hay que reintentar."""
    channel = os.environ.get("DISCORD_COMBO_DRAFT_CHANNEL")
    if not channel:
        log.warning("DISCORD_COMBO_DRAFT_CHANNEL missing: no %s combo draft", sport)
        return False
    with SessionLocal() as s:
        legs = pick_legs(s, sport, day)
        if not legs:
            log.info("No %s combo for %s (fewer than %d legs)", sport, day, MIN_LEGS)
            return True
        combo = Combo(sport=sport, day=day, legs=legs)
        s.add(combo)
        s.flush()
        title = "NBA" if sport == "nba" else "de fútbol"
        payload = {
            "content": f"Borrador de la combinada {title} ({day:%d/%m}). Móntala en Winamax y pulsa Publicar.",
            "components": [{"type": 1, "components": [{"type": 2, "style": 3, "label": "Publicar", "custom_id": f"combo:{combo.id}"}]}],
        }  # fmt: skip
        r = discord._bot("POST", f"/channels/{channel}/messages", payload,
                         {"files[0]": ("combinada.png", render(s, combo), "image/png")})  # fmt: skip
        if r is None or not r.is_success:
            s.rollback()  # sin borrador no se guarda: la pasada siguiente lo intenta otra vez
            return False
        combo.draft_message_id = str(r.json()["id"])
        s.commit()
    return True


def drafts(now: datetime) -> None:
    """Un borrador al día por deporte: fútbol desde las 11:00 y NBA desde las 17:00 (hora de Madrid)."""
    madrid = now.astimezone(MADRID)
    with SessionLocal() as s:  # borradores de días pasados que no se publicaron: fuera
        for combo in s.scalars(select(Combo).where(Combo.day < madrid.date(), Combo.draft_message_id.is_not(None))):
            _delete_draft(combo)
        s.commit()
    for sport, at in DRAFT_AT.items():
        key = _key(sport, madrid.date())
        with SessionLocal() as s:
            done = s.scalar(select(AlertSent.id).where(AlertSent.key == key)) is not None
        if madrid.time() >= at and not done and post_draft(sport, madrid.date()):
            with SessionLocal() as s:
                alerts._store(s, "CLOUD", [key])


def parse(value: str) -> tuple[int, float]:
    """COMBO = "<id>:<cuota>" (lo manda el Worker desde la ventanita de Discord)."""
    try:
        cid, price = value.split(":")
        cid, price = int(cid), float(price.replace(",", "."))
    except ValueError:
        raise SystemExit(f"COMBO must be '<id>:<price>', got {value!r}") from None
    if not 1.01 <= price <= 1000:
        raise SystemExit(f"COMBO out of range: price 1.01-1000 (got {price})")
    return cid, price


def _delete_draft(combo: Combo) -> None:
    """Fuera del canal de borradores el de esta combinada (ya publicada o de un día pasado)."""
    channel = os.environ.get("DISCORD_COMBO_DRAFT_CHANNEL")
    if channel and combo.draft_message_id:
        r = discord._bot("DELETE", f"/channels/{channel}/messages/{combo.draft_message_id}")
        if r is not None and (r.is_success or r.status_code == 404):
            combo.draft_message_id = None


def publish(value: str) -> str:
    """Modo combo: la tarjeta final al canal público. Si ya se publicó, no hace nada (el Worker puede repetir)."""
    cid, price = parse(value)
    with SessionLocal() as s:
        combo = s.get(Combo, cid)
        if combo is None:
            raise SystemExit(f"Combo {cid} not found")
        if combo.posted_at is not None:
            return "ya publicada"
        url = os.environ.get(WEBHOOKS[combo.sport])
        if not url:
            raise SystemExit(f"{WEBHOOKS[combo.sport]} missing")
        combo.price = price
        title = "NBA" if combo.sport == "nba" else "de fútbol"
        text = f"🎲 Combinada {title} de hoy · cuota {price:.2f} en Winamax".replace(".", ",")
        if discord.send_files(url, text, [("combinada.png", render(s, combo))]) is None:
            raise SystemExit("Discord webhook failed: combo not posted")
        combo.posted_at = datetime.now(UTC)
        _delete_draft(combo)  # el canal de borradores queda limpio
        s.commit()
    return "publicada"

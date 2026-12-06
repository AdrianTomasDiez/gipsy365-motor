"""Combinadas "fun bet" de Winamax: una de NBA y otra de fútbol al día, con los logros de los jugadores.

En cuanto hay combinada (y el dueño está despierto), el motor manda un borrador con botón "Publicar" a un canal privado
(con el bot: un webhook no puede llevar botones); si más tarde sale una mejor (más selecciones) o empieza un partido
del borrador, lo cambia por uno nuevo. El dueño la monta en Winamax, pulsa el botón y escribe la cuota final en el
Worker de Cloudflare, que lanza el workflow en modo combo (COMBO="<id>:<cuota>") para publicar la tarjeta en el canal
público. Al acabar sus partidos se liquida sola: ✅/❌ en la tarjeta y un mensaje con el balance de las fun bets.
"""

import logging
import os
import re
from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import select

from bet321 import tracking
from bet321.collectors import winamax
from bet321.db import SessionLocal
from bet321.models import Combo, Game, Odds, Player, PlayerGameStats, Team
from bet321.notify import card, discord, images
from bet321.odds_api import FOOTBALL_PROP_STATS, PROP_STATS, _latest
from bet321.picks import prop_rows

log = logging.getLogger(__name__)

MADRID = card.MADRID
NBA_BETS = {"player_points": "PUNTOS", "player_rebounds": "REBOTES", "player_assists": "ASISTENCIAS",
            "player_threes": "TRIPLES", "player_steals": "ROBOS", "player_blocks": "TAPONES"}  # fmt: skip
FOOTBALL_BETS = {"player_goals": "MARCA", "player_shots_on_target": "TIROS A PUERTA"}
MIN_PRICE, MAX_PRICE, MIN_PROB = 1.30, 2.20, 0.60
MAX_LEGS, MIN_LEGS = {"nba": 4, "football": 3}, 3
PER_GAME = 2  # el usuario: en MyMatch se combinan logros del mismo partido (Winamax recalcula la cuota al montarla)
STAKE = card.COMBO_STAKE  # la tarjeta y el balance cuentan 10 € por combinada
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
    """Selecciones de la combinada: logros de Winamax (cuota 1,30-2,20) con prob. >= 0,60, las de más prob., hasta 2
    por partido (MyMatch) y una por jugador. Lista vacía si no llegan a 3."""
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
    legs, per_game, players = [], {}, set()
    for a, price, bet in sorted(found, key=lambda x: -x[0]["prob"]):
        g = a["game"]
        if per_game.get(g["id"], 0) == PER_GAME or a["player"]["id"] in players:
            continue
        per_game[g["id"]] = per_game.get(g["id"], 0) + 1
        players.add(a["player"]["id"])
        rates = {k: [h, n] for k, h, n, *_ in a.get("rates", []) if k in ("L5", "L10", "L20")}  # para la tarjeta
        legs.append({"name": a["player"]["name"], "bet": bet, "price": price, "prob": round(a["prob"], 3), "rates": rates,
                     "market": a["market"], "line": a["line"], "player_id": a["player"]["id"], "game_id": g["id"],
                     "home": g["home"]["short_name"], "away": g["away"]["short_name"], "home_id": g["home"]["id"],
                     "away_id": g["away"]["id"]})  # fmt: skip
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


def post_draft(sport: str, day: date, legs: list[dict] | None = None, note: str = "") -> bool:
    """Manda el borrador con el botón "Publicar" (legs: ya elegidas; si no, se eligen). False si hay que reintentar."""
    channel = os.environ.get("DISCORD_COMBO_DRAFT_CHANNEL")
    if not channel:
        log.warning("DISCORD_COMBO_DRAFT_CHANNEL missing: no %s combo draft", sport)
        return False
    with SessionLocal() as s:
        legs = legs if legs is not None else pick_legs(s, sport, day)
        if not legs:
            log.info("No %s combo for %s (fewer than %d legs)", sport, day, MIN_LEGS)
            return True
        combo = Combo(sport=sport, day=day, legs=legs)
        s.add(combo)
        s.flush()
        title = "NBA" if sport == "nba" else "de fútbol"
        payload = {
            "content": f"{note}Borrador de la combinada {title} ({day:%d/%m}). Móntala en Winamax y pulsa Publicar.",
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


def _started(s, legs: list[dict], now: datetime) -> bool:
    starts = s.scalars(select(Game.start_time).where(Game.id.in_({leg["game_id"] for leg in legs})))
    return any(t.replace(tzinfo=UTC) <= now for t in starts)


def drafts(now: datetime) -> None:
    """En cada pasada: el borrador de cada deporte en cuanto hay combinada (no de noche: el dueño duerme). Si aún no
    se ha publicado y sale una con más selecciones, o ya empezó un partido de la del borrador, se cambia por la nueva."""
    madrid = now.astimezone(MADRID)
    today = madrid.date()
    with SessionLocal() as s:  # borradores de días pasados que no se publicaron: fuera
        for combo in s.scalars(select(Combo).where(Combo.day < today, Combo.draft_message_id.is_not(None))):
            _delete_draft(combo)
        s.commit()
    if discord.quiet(now):
        return
    for sport in TITLES:
        with SessionLocal() as s:
            last = s.scalars(select(Combo).where(Combo.sport == sport, Combo.day == today).order_by(Combo.id.desc())).first()
            if last and last.posted_at:
                continue
            legs = pick_legs(s, sport, today)
            if not legs or (last and len(legs) <= len(last.legs) and not _started(s, last.legs, now)):
                continue
            note = ""
            if last:  # el borrador de antes ya no vale: fuera, y el nuevo lo dice
                _delete_draft(last)
                s.commit()
                note = "🔄 Cambiada: ya empezó un partido. " if _started(s, last.legs, now) else f"🔄 Ahora con {len(legs)} selecciones. "
        post_draft(sport, today, legs, note)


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
        newer = s.scalar(select(Combo.id).where(Combo.sport == combo.sport, Combo.day == combo.day, Combo.id > combo.id))
        if newer:
            return f"sustituida por la {newer}"  # botón de un borrador viejo: vale el nuevo
        url = os.environ.get(WEBHOOKS[combo.sport])
        if not url:
            raise SystemExit(f"{WEBHOOKS[combo.sport]} missing")
        combo.price = price
        title = "NBA" if combo.sport == "nba" else "de fútbol"
        text = f"🎲 Combinada {title} de hoy · cuota {price:.2f} en Winamax".replace(".", ",")
        if (mid := discord.send_files(url, text, [("combinada.png", render(s, combo))])) is None:
            raise SystemExit("Discord webhook failed: combo not posted")
        combo.message_id = mid
        combo.posted_at = datetime.now(UTC)
        _delete_draft(combo)  # el canal de borradores queda limpio
        s.commit()
    return "publicada"


# --- Liquidar ---------------------------------------------------------------------------------------------------
BETS = {**{v: k for k, v in NBA_BETS.items()}, **{v: k for k, v in FOOTBALL_BETS.items()}}
ICONS = {"win": "✅", "loss": "❌", "void": "➖", None: "⏳"}


def _market_line(leg: dict) -> tuple[str, float] | None:
    """Mercado y línea de una selección; las de antes del 06/12 solo guardaban el texto ("+5 ASISTENCIAS", "5+ ...")."""
    if "market" in leg:
        return leg["market"], leg["line"]
    if leg["bet"] == "MARCA":
        return "player_goals", 0.5
    m = re.fullmatch(r"\+?(\d+)\+? (.+)", leg["bet"])
    return (BETS[m[2]], int(m[1]) - 0.5) if m and m[2] in BETS else None


def _leg_result(s, sport: str, leg: dict, now: datetime) -> tuple[str | None, float | None]:
    """Como tracking.settle con un pick: con el marcador y las stats del jugador; sin sus stats y con las del partido
    cargadas, no jugó (nula). None si aún no se sabe."""
    game = s.get(Game, leg["game_id"])
    ml = _market_line(leg)
    if game is None or game.home_score is None or ml is None:
        return None, None
    market, line = ml
    stats = s.scalar(select(PlayerGameStats.stats).where(PlayerGameStats.player_id == leg["player_id"],
                                                         PlayerGameStats.game_id == game.id))  # fmt: skip
    if stats is None:
        loaded = s.scalar(select(PlayerGameStats.id).where(PlayerGameStats.game_id == game.id).limit(1))
        if not loaded and now - game.start_time.replace(tzinfo=UTC) < tracking.NO_STATS_VOID:
            return None, None
        return "void", None
    value = card.stat_value(stats, (PROP_STATS if sport == "nba" else FOOTBALL_PROP_STATS)[market])
    return ("win" if value > line else "loss"), value


def pending_sports(now: datetime) -> set[str]:
    """Deportes con una combinada publicada sin liquidar cuyo partido ya debería haber acabado (para bajar resultados)."""
    out = set()
    with SessionLocal() as s:
        for combo in s.scalars(select(Combo).where(Combo.posted_at.is_not(None), Combo.result.is_(None))):
            length = tracking.GAME_LENGTH.get(combo.sport, timedelta(hours=2))
            for leg in combo.legs:
                game = s.get(Game, leg["game_id"])
                if leg.get("result") is None and game and game.start_time.replace(tzinfo=UTC) + length <= now:
                    out.add(combo.sport)
    return out


def _balance(s) -> str:
    done = s.scalars(select(Combo).where(Combo.result.is_not(None), Combo.price.is_not(None))).all()
    # shortcut: con una selección nula Winamax recalcula la cuota; aquí cuenta la que se publicó
    money = sum(STAKE * (c.price - 1) if c.result == "win" else -STAKE if c.result == "loss" else 0 for c in done)
    wins = sum(c.result == "win" for c in done)
    return f"Fun bets: {len(done)} jugadas · {wins} acertadas · {discord._eur(money, sign=True)} con {STAKE} € en cada una"


def settle(now: datetime | None = None) -> int:
    """En cada pasada: liquida las combinadas publicadas. En cuanto falla una selección ya está perdida; acertada
    cuando aciertan todas (las nulas no cuentan). Marca la tarjeta y manda el resultado con el balance."""
    now = now or datetime.now(UTC)
    done = 0
    with SessionLocal() as s:
        for combo in s.scalars(select(Combo).where(Combo.posted_at.is_not(None), Combo.result.is_(None))).all():
            legs = [dict(leg) for leg in combo.legs]
            for leg in legs:
                if leg.get("result") is None:
                    leg["result"], leg["value"] = _leg_result(s, combo.sport, leg, now)
            combo.legs = legs  # nueva lista: si no, SQLAlchemy no ve el cambio del JSON
            results = [leg["result"] for leg in legs]
            if "loss" not in results and None in results:
                s.commit()
                continue
            combo.result = "loss" if "loss" in results else "void" if set(results) == {"void"} else "win"
            combo.settled_at = now
            if not _announce(s, combo):
                s.rollback()  # se reintenta en la pasada siguiente
                continue
            s.commit()
            done += 1
    return done


def _announce(s, combo: Combo) -> bool:
    url = os.environ.get(WEBHOOKS[combo.sport])
    if not url:
        log.warning("%s missing: combo %s settled without message", WEBHOOKS[combo.sport], combo.id)
        return True
    title = "NBA" if combo.sport == "nba" else "de fútbol"
    head = {"win": "¡acertada!", "loss": "fallada", "void": "nula"}[combo.result]
    lines = [f"{ICONS[combo.result]} **Combinada {title} del {combo.day:%d/%m}: {head}**"]
    if combo.result == "win" and combo.price:
        lines[0] += f" · cuota {combo.price:.2f}".replace(".", ",") + f" → {discord._eur(STAKE * combo.price)} con {STAKE} €"
    for leg in combo.legs:
        value = "" if leg.get("value") is None else f" ({leg['value']:g})"
        lines.append(f"{ICONS[leg.get('result')]} {leg['name']} · {leg['bet']}{value}")
    lines.append(_balance(s))
    if discord.send_files(url, "\n".join(lines), []) is None:
        return False
    if combo.message_id:  # la tarjeta publicada dice cómo acabó
        text = f"{ICONS[combo.result]} {head.strip('¡!').upper()} · 🎲 Combinada {title} del {combo.day:%d/%m}"
        if combo.price:
            text += f" · cuota {combo.price:.2f}".replace(".", ",") + " en Winamax"
        discord.edit_content(url, combo.message_id, text)
    return True

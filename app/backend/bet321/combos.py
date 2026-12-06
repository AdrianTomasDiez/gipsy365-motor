"""Combinadas "fun bet" de Winamax con los logros de los jugadores: varias al día por deporte, una por cuota objetivo
(x5, x10, x20, x50, x100), sin límite por partido ni por jugador (MyMatch), y cada selección en 2 como mucho.

En cuanto hay combinada (y el dueño está despierto), el motor manda un borrador con botón "Publicar" a un canal privado
(con el bot: un webhook no puede llevar botones); si más tarde sale una bastante mejor (más probable) o empieza un
partido del borrador, lo cambia por uno nuevo. El dueño la monta en Winamax, pulsa el botón y escribe la cuota final en el
Worker de Cloudflare, que lanza el workflow en modo combo (COMBO="<id>:<cuota>") para publicar la tarjeta en el canal
público. Al acabar sus partidos se liquida sola: ✅/❌ en la tarjeta y un mensaje con el balance de las fun bets.
"""

import logging
import math
import os
import re
from collections import Counter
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
MIN_PRICE, MAX_PRICE, MIN_PROB = 1.20, 3.00, 0.55
MIN_VALUE = 1.0  # el usuario: selecciones con valor (prob. x cuota >= 1 según nuestras estadísticas)
TARGETS = (5, 10, 20, 50, 100)  # el usuario: 5 al día, de las seguras (x5, x10) a las de cuota alta
MAX_LEGS, MIN_LEGS = 10, 3
MAX_USES = 2  # el usuario: la misma selección en 2 combinadas del día como mucho, para que haya variedad
DOUBT = 0.95  # cada selección añade error del modelo: con este margen, menos selecciones de 1,20 y más de 1,50
BETTER = 1.2  # un borrador se cambia si sale una combinada un 20 % más probable para la misma cuota objetivo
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


def candidates(session, sport: str, day: date) -> list[dict]:
    """Selecciones posibles: logros de Winamax (cuota 1,25-3,00) con prob. >= 0,55 y valor, una por jugador y mercado
    (+20 y +25 puntos del mismo jugador sobran juntas). En MyMatch valen del mismo partido y del mismo jugador."""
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
    found = {}
    for a in rows:
        price = prices.get((a["game"]["id"], a["market"], a["player"]["id"], a["line"]))
        bet = _bet(sport, a["market"], a["line"])
        if not (price and bet and MIN_PRICE <= price <= MAX_PRICE and a["prob"] >= MIN_PROB and a["prob"] * price >= MIN_VALUE):
            continue
        g, key = a["game"], (a["player"]["id"], a["market"])
        if key in found and found[key]["prob"] >= a["prob"]:
            continue
        rates = {k: [h, n] for k, h, n, *_ in a.get("rates", []) if k in ("L5", "L10", "L20")}  # para la tarjeta
        found[key] = {"name": a["player"]["name"], "bet": bet, "price": price, "prob": round(a["prob"], 3), "rates": rates,
                      "market": a["market"], "line": a["line"], "player_id": a["player"]["id"], "game_id": g["id"],
                      "home": g["home"]["short_name"], "away": g["away"]["short_name"], "home_id": g["home"]["id"],
                      "away_id": g["away"]["id"]}  # fmt: skip
    return list(found.values())


def _odds(legs: list[dict]) -> float:
    return math.prod(leg["price"] for leg in legs)


def _prob(legs: list[dict]) -> float:
    return math.prod(leg["prob"] for leg in legs)


def build(cands: list[dict], target: float) -> list[dict]:
    """La combinada más probable que llega a la cuota objetivo: primero las selecciones que menos probabilidad cuestan
    por cada punto de cuota (ln prob / ln cuota, con el margen DOUBT). [] si no se llega con 10 o hay menos de 3.
    shortcut: cuota estimada = producto de las sueltas; MyMatch la recalcula por la relación entre selecciones."""
    legs = []
    for leg in sorted(cands, key=lambda c: -math.log(c["prob"] * DOUBT) / math.log(c["price"])):
        legs.append(leg)
        if _odds(legs) >= target:
            return sorted(legs, key=lambda c: -c["prob"]) if MIN_LEGS <= len(legs) <= MAX_LEGS else []
    return []


def _key(leg: dict) -> tuple:
    return leg["player_id"], leg.get("market"), leg.get("line")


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


def post_draft(sport: str, day: date, target: int, legs: list[dict], note: str = "") -> bool:
    """Manda el borrador con el botón "Publicar". False si hay que reintentar."""
    channel = os.environ.get("DISCORD_COMBO_DRAFT_CHANNEL")
    if not channel:
        log.warning("DISCORD_COMBO_DRAFT_CHANNEL missing: no %s combo draft", sport)
        return False
    with SessionLocal() as s:
        combo = Combo(sport=sport, day=day, legs=legs, target=target)
        s.add(combo)
        s.flush()
        title = "NBA" if sport == "nba" else "de fútbol"
        est = f"{_odds(legs):.0f}"
        payload = {
            "content": f"{note}Borrador de la combinada {title} x{target} ({day:%d/%m}): {len(legs)} selecciones, cuota "
                       f"estimada {est} y {_prob(legs):.0%} de acertarla según nuestras estadísticas. Móntala en Winamax y "
                       f"pulsa Publicar si la juegas.",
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
    """En cada pasada: un borrador por deporte y cuota objetivo en cuanto se llega a ella (no de noche: el dueño
    duerme). Un borrador sin publicar con un partido ya empezado se borra (ya no se puede montar) y, si sale una
    combinada un 20 % más probable para la misma cuota, se cambia por ella."""
    madrid = now.astimezone(MADRID)
    today = madrid.date()
    with SessionLocal() as s:  # fuera: borradores de días pasados y los que ya no se pueden montar
        for combo in s.scalars(select(Combo).where(Combo.posted_at.is_(None), Combo.draft_message_id.is_not(None))):
            if combo.day < today or _started(s, combo.legs, now):
                _delete_draft(combo)
        s.commit()
    if discord.quiet(now):
        return
    for sport in TITLES:
        with SessionLocal() as s:
            cands = candidates(s, sport, today)
            today_combos = s.scalars(select(Combo).where(Combo.sport == sport, Combo.day == today).order_by(Combo.id)).all()
            last = {c.target: c for c in today_combos}
            used = Counter(_key(leg) for c in today_combos if c.posted_at for leg in c.legs)  # las jugadas ya cuentan
            todo = []
            for target in TARGETS:  # de la más segura a la más alta: las seguras se quedan las selecciones más probables
                old = last.get(target)
                if old and old.posted_at:
                    continue
                legs = build([c for c in cands if used[_key(c)] < MAX_USES], target)
                if old and old.draft_message_id and (not legs or _prob(legs) < _prob(old.legs) * BETTER):
                    used.update(_key(leg) for leg in old.legs)  # la del borrador sigue valiendo
                    continue
                if not legs:
                    continue
                used.update(_key(leg) for leg in legs)
                if old and old.draft_message_id:
                    _delete_draft(old)
                    s.commit()
                    todo.append((target, legs, f"🔄 Mejor: {_prob(old.legs):.0%} → {_prob(legs):.0%}. "))
                else:
                    todo.append((target, legs, "🔄 Cambiada: ya empezó un partido. " if old else ""))
        for target, legs, note in todo:
            post_draft(sport, today, target, legs, note)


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
        newer = s.scalar(select(Combo.id).where(Combo.sport == combo.sport, Combo.day == combo.day, Combo.target == combo.target,
                                                Combo.id > combo.id))  # fmt: skip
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

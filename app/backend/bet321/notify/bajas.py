"""Oportunidad por baja (fase E, 10/12/2026): cuando un jugador importante de la NBA no va a jugar el próximo partido
de su equipo, un aviso en 💰 value-nba con los compañeros a los que, sin él, les ha ido mucho mejor que de costumbre.

No son picks (no cuentan para la banca ni para el tope): es una pista para mirar pronto, antes de que las casas
ajusten la cuota. "Importante" y "sin él" salen de picks.absent_teammates: juega de verdad (3 de los últimos 5) y el
tramo «Sin X» solo cuenta partidos de esta temporada desde que llegó al equipo.
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select

from bet321 import picks
from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, PlayerGameStats
from bet321.notify import alerts, discord
from bet321.tracking import _naive

log = logging.getLogger(__name__)

CHANNEL = "NBA_VALUE"
WITHIN = timedelta(hours=24)  # solo el próximo partido: la baja de hoy no dice nada del de dentro de 3 días
MIN_N = 3  # partidos sin él: con menos, el tramo es puro azar
MIN_RATE = 0.70  # acierto sin él
MIN_JUMP = 0.15  # y al menos 15 puntos más que en sus últimos 20 partidos: que la baja cambie algo
MIN_PRICE, MAX_PRICE = 1.50, 3.00
MAX_LINES = 6
MIN_MINUTES = 24  # la baja tiene que ser de un titular de verdad (media en sus últimos 10 partidos)


def _rates(a: dict) -> tuple[tuple[str, int, int] | None, float | None]:
    """(«Sin X», aciertos, partidos) del tramo sin el compañero y el % de los últimos 20 (o None)."""
    sin = next(((k, h, n) for k, h, n in a["rates"] if k.startswith("Sin ")), None)
    l20 = next((h / n for k, h, n in a["rates"] if k == "L20" and n), None)
    return sin, l20


def chances(rows: list[dict], game_id: int, mate: str) -> list[dict]:
    """Las mejores líneas de los compañeros de `mate` en ese partido: una por jugador y mercado, mejor primero."""
    best = {}
    for a in rows:
        if a["game"]["id"] != game_id or a.get("absent") != mate or not MIN_PRICE <= a["price"] <= MAX_PRICE:
            continue
        sin, l20 = _rates(a)
        if not sin or sin[2] < MIN_N or l20 is None:
            continue
        rate = sin[1] / sin[2]
        if rate < MIN_RATE or rate - l20 < MIN_JUMP:
            continue
        k = (a["player"]["id"], a["market"])
        score = (rate, sin[2], a["price"])
        if k not in best or score > best[k][0]:
            best[k] = (score, a | {"sin": sin, "l20": l20})
    return [a for _, a in sorted(best.values(), key=lambda x: x[0], reverse=True)][:MAX_LINES]


def _pct(x: float) -> str:
    return f"{x:.0%}".replace("%", " %")


def embed(found: list[dict], mate: str) -> dict:
    game = found[0]["game"]
    ts = int(datetime.fromisoformat(game["start_time"]).timestamp())
    lines = []
    for a in found:
        label, h, n = a["sin"]
        price = f"{a['price']:.2f}".replace(".", ",")
        lines.append(f"**{discord.bet_text(a)}** · {price} en {a['bookmaker']}\n"
                     f"-# {label}: {h} de {n} ({_pct(h / n)}) · últimos 20: {_pct(a['l20'])}")
    return {
        "title": f"🚑 Oportunidad por baja · sin {mate}", "color": 0xF59E0B,
        "description": (f"{discord.match(game)} · <t:{ts}:f> (<t:{ts}:R>)\n"
                        f"{mate} no juega. Cuando no ha jugado esta temporada, a estos compañeros les fue mucho mejor:\n\n"
                        + "\n".join(lines)),
        "footer": {"text": "No es un pick: no cuenta para la banca. Pocos partidos sin él: míralo antes de apostar."},
    }  # fmt: skip


def _starter(s, player_id: int) -> bool:
    mins = s.scalars(select(PlayerGameStats.minutes).join(Game, Game.id == PlayerGameStats.game_id)
                     .where(PlayerGameStats.player_id == player_id, PlayerGameStats.minutes > 0)
                     .order_by(Game.start_time.desc()).limit(10)).all()  # fmt: skip
    return bool(mins) and sum(mins) / len(mins) >= MIN_MINUTES


def upcoming(s, now: datetime) -> list[tuple[Game, int, dict]]:
    """(partido, equipo, baja) de los partidos NBA de las próximas 24 h de equipos con un titular de baja: la baja que
    más juega de cada equipo (la del tramo «Sin»). También lo usa x_replies."""
    absent = {t: ms[0] for t, ms in picks.absent_teammates(s).items() if _starter(s, ms[0]["id"])}
    if not absent:
        return []
    games = s.scalars(select(Game).where(
        Game.sport == "nba", Game.status == "scheduled", Game.start_time > _naive(now),
        Game.start_time <= _naive(now + WITHIN),
        or_(Game.home_team_id.in_(absent), Game.away_team_id.in_(absent))))  # fmt: skip
    return [(g, t, absent[t]) for g in games for t in (g.home_team_id, g.away_team_id) if t in absent]


def send(now: datetime | None = None) -> int:
    """Una vez por partido y baja. Devuelve cuántos avisos se mandaron."""
    now = now or datetime.now(UTC)
    with SessionLocal() as s:
        done_keys = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like("baja:%"))))
        todo = [(g.id, m["name"]) for g, _, m in upcoming(s, now) if f"baja:{g.id}:{m['name']}" not in done_keys]
        if not todo or not (url := alerts._webhook(CHANNEL)):
            return 0
        rows = [a for a, _ in picks.prop_rows(s, "nba")]  # solo si hay algo que mirar: analizar todo cuesta segundos
        sent = 0
        for game_id, mate in todo:
            if not any(a["game"]["id"] == game_id and a.get("absent") == mate for a in rows):
                continue  # aún no hay props de ese partido: se mira en la siguiente pasada
            keys = [f"baja:{game_id}:{mate}"]
            if found := chances(rows, game_id, mate):
                if not (where := discord.send_one(url, embed(found, mate))):
                    continue
                kickoff = int(datetime.fromisoformat(found[0]["game"]["start_time"]).timestamp())
                keys.append(f"msg:{CHANNEL}:{where[1]}:{kickoff}")  # clean_channels lo borra al empezar el partido
                sent += 1
            alerts._store(s, CHANNEL, keys)  # también sin oportunidades: no se recalcula en cada pasada
        if sent:
            log.info("Injury chances sent: %d", sent)
        return sent

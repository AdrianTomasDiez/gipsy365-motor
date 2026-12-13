"""Respuestas para X (13/12/2026): cuando un titular NBA es baja para el próximo partido, en #tweets-nba un texto
listo para responder a cuentas grandes de NBA con el dato del compañero al que más se le nota («sin él promedia X
pts vs Y con él») y su tarjeta. Publicar en X por API es de pago: el dueño lo copia a mano.

Mismas bajas que bajas.py (bajas.upcoming); aquí no hacen falta cuotas, solo los puntos de esta temporada.
"""

import logging
from datetime import UTC, datetime

from sqlalchemy import select

from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, Player, PlayerGameStats, Team
from bet321.notify import alerts, bajas, card, discord, images
from bet321.players_api import _season
from bet321.tracking import _naive

log = logging.getLogger(__name__)

CHANNEL = "TWEETS_NBA"
MAX_PER_DAY = 3  # más sería spam: solo las bajas que más se notan
MIN_WITHOUT, MIN_WITH = 3, 3  # partidos de cada tramo: con menos, el dato es azar
MIN_JUMP = 4.0  # puntos más sin él que con él
MIN_AVG = 12.0  # y que sin él anote de verdad
HOOK = "\n\n📊 Más datos en Gipsy365"


def best_split(rows: list[tuple[int, int, float]], played: set[int]) -> tuple[int, float, float, int] | None:
    """rows: (jugador, partido, puntos) del equipo; played: partidos que jugó la baja.
    El compañero con más salto: (jugador, media sin él, media con él, partidos sin él), o None."""
    by = {}
    for pid, gid, pts in rows:
        by.setdefault(pid, ([], []))[gid in played].append(pts)
    best = None
    for pid, (without, with_) in by.items():
        if len(without) < MIN_WITHOUT or len(with_) < MIN_WITH:
            continue
        a, b = sum(without) / len(without), sum(with_) / len(with_)
        if a >= MIN_AVG and a - b >= MIN_JUMP and (not best or a - b > best[1] - best[2]):
            best = (pid, a, b, len(without))
    return best


def _n(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def text(name: str, mate: str, without: float, with_: float, n: int) -> str:
    """El texto para X: ≤ 280 (como lo cuenta X); el gancho solo si cabe."""
    t = f"Ojo: sin {mate}, {name} promedia {_n(without)} pts (vs {_n(with_)} con él) en {n} partidos esta temporada 👀"
    if discord.tweet_len(t) > discord.TWEET_MAX:
        t = t.replace(" esta temporada", "")
    if discord.tweet_len(t + HOOK) <= discord.TWEET_MAX:
        t += HOOK
    return t[: discord.TWEET_MAX]  # shortcut: corta a lo bruto si un nombre absurdo no cabe; no pasa con nombres reales


def _rows(s, team: int, mate: dict, now: datetime) -> list[tuple[int, int, float]]:
    """Puntos de cada jugador del equipo en sus partidos de esta temporada desde que llegó la baja (como el tramo «Sin»)."""
    season = _season("nba", now.date())
    q = (select(PlayerGameStats.player_id, PlayerGameStats.game_id, PlayerGameStats.stats, Game.start_time)
         .join(Game, Game.id == PlayerGameStats.game_id)
         .where(PlayerGameStats.team_id == team, PlayerGameStats.player_id != mate["id"], PlayerGameStats.minutes > 0,
                Game.home_score.is_not(None), Game.start_time >= _naive(mate["first"])))  # fmt: skip
    return [(pid, gid, (st or {}).get("pts") or 0) for pid, gid, st, start in s.execute(q)
            if _season("nba", start.date()) == season]


def _card(s, pid: int, name: str, mate: str, a: float, b: float, n: int) -> bytes | None:
    try:
        player = s.get(Player, pid)
        team = player and s.get(Team, player.team_id)
        photo = images.player_photo(player, "nba", team) or images.team_logo(team)
        return card.render_absence(name, mate, a, b, n, photo)
    except Exception:  # sin imagen el texto sigue valiendo
        log.exception("Absence card render failed")
        return None


def send(now: datetime | None = None) -> int:
    """Una vez al día por baja y compañero, máximo MAX_PER_DAY al día. Devuelve cuántos mensajes se mandaron."""
    now = now or datetime.now(UTC)
    day = f"{now.astimezone(alerts.MADRID):%Y-%m-%d}"
    with SessionLocal() as s:
        done = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like(f"xreply:%:{day}"))))
        if len(done) >= MAX_PER_DAY:
            return 0
        todo = {m["id"]: (t, m) for _, t, m in bajas.upcoming(s, now)}  # una vez por baja aunque salga en 2 partidos
        if not todo or not (url := alerts._webhook(CHANNEL)):
            return 0
        sent = 0
        for team, mate in todo.values():
            if len(done) + sent >= MAX_PER_DAY or any(k.startswith(f"xreply:{mate['id']}:") for k in done):
                continue
            if not (best := best_split(_rows(s, team, mate, now), mate["played"])):
                continue
            pid, a, b, n = best
            name = s.get(Player, pid).name
            key = f"xreply:{mate['id']}:{pid}:{day}"
            body = (f"💬 Para responder a cuentas de NBA (p. ej. cuando anuncien la baja de {mate['name']})\n"
                    f"```\n{text(name, mate['name'], a, b, n)}\n```")  # fmt: skip
            png = _card(s, pid, name, mate["name"], a, b, n)
            if not discord.send_tweet(url, body, [("baja.png", png)] if png else []):
                continue  # se reintenta en la siguiente pasada
            alerts._store(s, CHANNEL, [key])
            sent += 1
        if sent:
            log.info("X replies sent: %d", sent)
        return sent

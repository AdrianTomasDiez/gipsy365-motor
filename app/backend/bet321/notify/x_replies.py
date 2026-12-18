"""Respuestas para X (13/12/2026): material para responder a cuentas grandes en X, en su propio canal (#x-replies,
webhook DISCORD_WEBHOOK_X_REPLIES; #tweets-nba queda solo para las publicaciones del dueño). Cada mensaje lleva el
texto copiable (≤ 280 como lo cuenta X), su tarjeta si la hay y el botón "Ya tuiteado". Publicar en X por API es de
pago: el dueño lo copia a mano. Tres tipos, con tope diario cada uno (como mucho 3 + 2 + 1 por deporte al día):

- send: un titular NBA es baja para el próximo partido → el compañero al que más se le nota («sin él promedia X pts vs
  Y con él»). Mismas bajas que bajas.py (bajas.upcoming); aquí no hacen falta cuotas, solo los puntos de la temporada.
- send_streaks: rachas nuevas (caliente o fría) de jugadores NBA que juegan en las próximas 24 h.
- send_second: el pick nº2 de cada jornada y deporte, justo después de publicar la ⭐ (lo llama alerts._post_star).
"""

import logging
from datetime import UTC, datetime, timedelta

from sqlalchemy import or_, select

from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, Player, PlayerGameStats, Team
from bet321.notify import alerts, bajas, card, discord, images
from bet321.players_api import _season, player_games
from bet321.tracking import _naive

log = logging.getLogger(__name__)

CHANNEL = "X_REPLIES"
MAX_PER_DAY = 3  # más sería spam: solo las bajas que más se notan
MIN_WITHOUT, MIN_WITH = 3, 3  # partidos de cada tramo: con menos, el dato es azar
MIN_JUMP = 4.0  # puntos más sin él que con él
MIN_AVG = 12.0  # y que sin él anote de verdad
HOOK = "\n\n📊 Más datos en Gipsy365"
# rachas: media de los últimos STREAK_LAST partidos frente a la de la temporada
STREAK_LAST, STREAK_MIN_GAMES, STREAK_GAP = 5, 10, 6.0
HOT_MIN_AVG, COLD_MIN_AVG = 15.0, 18.0  # que sea alguien que anota: una racha de un suplente no interesa
MAX_STREAKS_PER_DAY, STREAK_REPEAT_DAYS = 2, 3
WITHIN = timedelta(hours=24)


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


def _fit(t: str, tail: str = HOOK) -> str:
    """El gancho solo si cabe en 280 (como lo cuenta X)."""
    if discord.tweet_len(t + tail) <= discord.TWEET_MAX:
        t += tail
    return t[: discord.TWEET_MAX]  # shortcut: corta a lo bruto si un nombre absurdo no cabe; no pasa con nombres reales


def text(name: str, mate: str, without: float, with_: float, n: int) -> str:
    """El texto para X de una baja: ≤ 280; el gancho solo si cabe."""
    t = f"Ojo: sin {mate}, {name} promedia {_n(without)} pts (vs {_n(with_)} con él) en {n} partidos esta temporada 👀"
    if discord.tweet_len(t) > discord.TWEET_MAX:
        t = t.replace(" esta temporada", "")
    return _fit(t)


def _rows(s, team: int, mate: dict, now: datetime) -> list[tuple[int, int, float]]:
    """Puntos de cada jugador del equipo en sus partidos de esta temporada desde que llegó la baja (como el tramo «Sin»)."""
    season = _season("nba", now.date())
    q = (select(PlayerGameStats.player_id, PlayerGameStats.game_id, PlayerGameStats.stats, Game.start_time)
         .join(Game, Game.id == PlayerGameStats.game_id)
         .where(PlayerGameStats.team_id == team, PlayerGameStats.player_id != mate["id"], PlayerGameStats.minutes > 0,
                Game.home_score.is_not(None), Game.start_time >= _naive(mate["first"])))  # fmt: skip
    return [(pid, gid, (st or {}).get("pts") or 0) for pid, gid, st, start in s.execute(q)
            if _season("nba", start.date()) == season]


def _avg(games: list[dict], key: str) -> float:
    if key == "fg":  # acierto en tiros: de todos juntos, no la media de cada partido
        made, tried = (sum((g["stats"] or {}).get(k) or 0 for g in games) for k in ("fgm", "fga"))
        return 100 * made / tried if tried else 0.0
    return sum((g["minutes"] if key == "min" else (g["stats"] or {}).get(key)) or 0 for g in games) / len(games)


def _tiles(now: list[dict], before: list[dict], than: str) -> list[tuple]:
    """Las casillas de la tarjeta: la media en `now`, la de `before` al pie y si sube o baja."""
    out = []
    for key, label in (("reb", "Rebotes"), ("ast", "Asistencias"), ("fg3m", "Triples"), ("fg", "Acierto en tiros"), ("min", "Minutos")):
        a, b = _avg(now, key), _avg(before, key)
        txt = (lambda x: f"{x:.0f}%") if key == "fg" else _n
        out.append((label, txt(a), f"{than} {txt(b)}", None if abs(a - b) < 0.05 * b else a > b))  # menos de un 5 %: ni sube ni baja
    return out


def _fact_card(s, pid: int, build) -> bytes | None:
    """Tarjeta de un dato del jugador (card.render_fact). build(partidos de esta temporada, rival) -> lo propio de cada una."""
    try:
        player = s.get(Player, pid)
        now = datetime.now(UTC)
        game = s.scalar(select(Game).where(Game.start_time > _naive(now), or_(
            Game.home_team_id == player.team_id, Game.away_team_id == player.team_id)).order_by(Game.start_time))  # fmt: skip
        home, away = s.get(Team, game.home_team_id), s.get(Team, game.away_team_id)
        season = _season("nba", now.date())
        games = [g for g in player_games(s, pid, 100)["games"] if g["minutes"] and g["team_score"] is not None and g["season"] == season]
        fact = {"name": player.name, "game": {"home": {"short_name": home.short_name}, "away": {"short_name": away.short_name},
                                              "start_time": game.start_time.replace(tzinfo=UTC).isoformat()}}  # fmt: skip
        fact |= build(games, away if home.id == player.team_id else home)
        pics = images.for_pick(s, {"game": {"sport": "nba", "home": {"id": home.id}, "away": {"id": away.id}}, "player": {"id": pid}})
        return card.render_fact(fact, **pics)
    except Exception:  # sin imagen el texto sigue valiendo
        log.exception("Fact card render failed")
        return None


def _absence_card(s, pid: int, mate: dict, a: float, b: float, n: int) -> bytes | None:
    def build(games: list[dict], rival: Team) -> dict:
        games = [g for g in games if datetime.fromisoformat(g["date"]) >= mate["first"].replace(tzinfo=UTC)]
        without = [g for g in games if g["game_id"] not in mate["played"]]
        with_ = [g for g in games if g["game_id"] in mate["played"]]
        last, prev = without[:5], with_[:5]  # los más nuevos de cada tramo: en los últimos 10 a veces no hay ninguno sin él
        over = sum((g["stats"].get("pts") or 0) > b for g in last)
        return {"points": a, "sub": f"De media en {n} partidos sin {mate['name']}", "tag": f"Sin {mate['name']}", "gap": a - b,
                "gap_sub": f"Con él: {_n(b)} puntos", "tiles": [*_tiles(without, with_, "Con él"), ("Partidos sin él", str(n), "esta temporada", None)],
                "games": last + prev, "line": b, "oks": [True] * len(last) + [False] * len(prev),
                "chart": (f"Puntos en sus últimos partidos con {mate['name']} (gris) y sin él (verde)".upper(),
                          f"{over}/{len(last)} SIN ÉL, SOBRE ESA MEDIA", over * 2 >= len(last))}  # fmt: skip

    return _fact_card(s, pid, build)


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
            png = _absence_card(s, pid, mate, a, b, n)
            if not discord.send_tweet(url, body, [("baja.png", png)] if png else [], mate["name"]):
                continue  # se reintenta en la siguiente pasada
            alerts._store(s, CHANNEL, [key])
            sent += 1
        if sent:
            log.info("X replies sent: %d", sent)
        return sent


def streak(points: list[float]) -> tuple[bool, float, float] | None:
    """points: puntos de la temporada en orden. (caliente, media últimos 5, media temporada) si hay racha, o None."""
    if len(points) < STREAK_MIN_GAMES:
        return None
    last, season = sum(points[-STREAK_LAST:]) / STREAK_LAST, sum(points) / len(points)
    if last >= season + STREAK_GAP and season >= HOT_MIN_AVG:
        return True, last, season
    if last <= season - STREAK_GAP and season >= COLD_MIN_AVG:
        return False, last, season
    return None


def streak_text(name: str, hot: bool, last: float, season: float, rival: str, tail: str = HOOK) -> str:
    lead = f"🔥 {name} está on fire" if hot else f"🥶 {name} no anda fino"
    return _fit(f"{lead}: {_n(last)} pts de media en sus últimos {STREAK_LAST} partidos ({_n(season)} en la temporada)."
                f" Esta noche, contra {rival} 👀", tail)  # fmt: skip


def _streak_rows(s, teams: list[int], now: datetime) -> dict[int, list[float]]:
    """Puntos de esta temporada, en orden, de los jugadores de esos equipos (su equipo de ahora)."""
    season = _season("nba", now.date())
    q = (select(PlayerGameStats.player_id, PlayerGameStats.stats, Game.start_time)
         .join(Game, Game.id == PlayerGameStats.game_id).join(Player, Player.id == PlayerGameStats.player_id)
         .where(Player.team_id.in_(teams), Game.sport == "nba", PlayerGameStats.minutes > 0, Game.home_score.is_not(None),
                Game.start_time >= _naive(now - timedelta(days=365)))
         .order_by(Game.start_time))  # fmt: skip
    by = {}
    for pid, st, start in s.execute(q):
        if _season("nba", start.date()) == season:
            by.setdefault(pid, []).append((st or {}).get("pts") or 0)
    return by


def _streak_card(s, pid: int, hot: bool, last: float, season: float) -> bytes | None:
    def build(games: list[dict], rival: Team) -> dict:
        recent, versus = games[:STREAK_LAST], [g for g in games if g["opponent"]["id"] == rival.id]
        ten = games[:10]
        over = sum((g["stats"].get("pts") or 0) > season for g in ten)
        top = max(recent, key=lambda g: g["stats"].get("pts") or 0)
        extra = ((f"Pts contra {rival.short_name}", _n(_avg(versus, "pts")), f"en {len(versus)} partido{'s' * (len(versus) > 1)}", None)
                 if versus else ("Mejor partido", str(top["stats"].get("pts") or 0), f"contra {top['opponent']['short_name']}", None))  # fmt: skip
        return {"points": last, "sub": f"De media en sus últimos {STREAK_LAST} partidos", "tag": "Racha caliente" if hot else "Racha fría",
                "gap": last - season, "gap_sub": f"Su media: {_n(season)} puntos", "tiles": [*_tiles(recent, games, "Temporada"), extra],
                "games": ten, "line": season,
                "chart": (f"PUNTOS, ÚLTIMOS {len(ten)} PARTIDOS", f"{over}/{len(ten)} SOBRE SU MEDIA", over * 2 >= len(ten))}  # fmt: skip

    return _fact_card(s, pid, build)


def streaks_today(s, now: datetime, recent: set[int]) -> list[tuple[Player, str, tuple[bool, float, float]]]:
    """(jugador, rival, racha) de los que juegan en las próximas 24 h, sin los de `recent`; primero la más grande."""
    games = s.scalars(select(Game).where(Game.sport == "nba", Game.status == "scheduled", Game.start_time > _naive(now),
                                         Game.start_time <= _naive(now + WITHIN)))  # fmt: skip
    rivals = {}
    for g in games:
        rivals.setdefault(g.home_team_id, g.away_team_id)
        rivals.setdefault(g.away_team_id, g.home_team_id)
    if not rivals:
        return []
    found = [(pid, st) for pid, pts in _streak_rows(s, list(rivals), now).items()
             if pid not in recent and (st := streak(pts))]  # fmt: skip
    out = []
    for pid, st in sorted(found, key=lambda f: -abs(f[1][1] - f[1][2])):
        player = s.get(Player, pid)
        out.append((player, s.get(Team, rivals[player.team_id]).name, st))
    return out


def send_streaks(now: datetime | None = None) -> int:
    """Rachas de jugadores que juegan en las próximas 24 h: las de más diferencia, como mucho MAX_STREAKS_PER_DAY al día
    y sin repetir jugador en STREAK_REPEAT_DAYS días. Devuelve cuántos mensajes se mandaron."""
    now = now or datetime.now(UTC)
    today = now.astimezone(alerts.MADRID).date()
    days = [f"{today - timedelta(days=i):%Y-%m-%d}" for i in range(STREAK_REPEAT_DAYS)]
    with SessionLocal() as s:
        keys = list(s.scalars(select(AlertSent.key).where(or_(*(AlertSent.key.like(f"xstreak:%:{d}") for d in days)))))
        left = MAX_STREAKS_PER_DAY - sum(k.endswith(days[0]) for k in keys)
        recent = {int(k.split(":")[1]) for k in keys}
        if left <= 0:
            return 0
        if not (found := streaks_today(s, now, recent)) or not (url := alerts._webhook(CHANNEL)):
            return 0
        sent = 0
        for player, rival, (hot, last, season) in found:
            if sent >= left:
                break
            body = f"💬 Para responder a cuentas de NBA (racha de {player.name})\n```\n{streak_text(player.name, hot, last, season, rival)}\n```"
            png = _streak_card(s, player.id, hot, last, season)
            if not discord.send_tweet(url, body, [("racha.png", png)] if png else [], player.name):
                continue  # se reintenta en la siguiente pasada
            alerts._store(s, CHANNEL, [f"xstreak:{player.id}:{days[0]}"])
            sent += 1
        if sent:
            log.info("X streaks sent: %d", sent)
        return sent


def send_second(session, channel: str, pick: dict, sport: str, day) -> bool:
    """El pick nº2 de la jornada (el siguiente a la ⭐) como texto para X con su tarjeta; uno por jornada y deporte."""
    key = f"xsecond:{sport}:{day}"
    if session.scalar(select(AlertSent.id).where(AlertSent.key == key)) or not (url := alerts._webhook(CHANNEL)):
        return False
    label = "NBA" if sport == "nba" else "fútbol"
    t = discord.human_pick_tweet([pick])
    body = f"💬 Para responder a cuentas de {label} (pick nº2 de la jornada)\n```\n{t[: discord.TWEET_MAX]}\n```"
    png = alerts._image(session, channel, pick)
    if not discord.send_tweet(url, body, [("pick.png", png)] if png else [], (pick.get("player") or {}).get("name")):
        return False
    alerts._store(session, CHANNEL, [key])
    return True

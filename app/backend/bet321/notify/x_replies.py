"""Respuestas para X: material para que el dueño conteste a otras cuentas, en su canal (#x-respuestas, webhook
DISCORD_WEBHOOK_X_REPLIES). X prohíbe automatizar respuestas: las copia y las publica él a mano.

18/12/2026, lo pidió el dueño: solo de picks gratis que ya están en la web (antes salían rachas y bajas de cualquiera) y
escritas como las pondría él: cortas, sin hashtags, sin cuotas y sin nombrar Gipsy365, que si no es spam.

Cada pick de un jugador NBA lleva un mensaje con tres respuestas a elegir (dato, opinión y pregunta), su tarjeta, el botón
"Ya tuiteado" y el de buscar a quién responder. Se borra al empezar el partido o si el pick pierde su valor.

La racha del día (streaks_today, streak_text, _streak_card) es un tuit propio: la publica buffer.py.
"""

import logging
import math
import unicodedata
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select

from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, PickLog, Player, PlayerGameStats, Team
from bet321.notify import alerts, card, discord, images
from bet321.players_api import _season, player_games
from bet321.tracking import _naive

log = logging.getLogger(__name__)

CHANNEL = "X_REPLIES"
MIN_GAMES = 5  # con menos partidos esta temporada no hay dato que dar
# rachas: media de los últimos STREAK_LAST partidos frente a la de la temporada
STREAK_LAST, STREAK_MIN_GAMES, STREAK_GAP = 5, 10, 6.0
HOT_MIN_AVG, COLD_MIN_AVG = 15.0, 18.0  # que sea alguien que anota: una racha de un suplente no interesa
STREAK_REPEAT_DAYS = 3
WITHIN = timedelta(hours=24)

# como los llama todo el mundo; los demás, por el apellido
NICKNAMES = {"Giannis Antetokounmpo": "Giannis", "Luka Dončić": "Luka", "LeBron James": "LeBron",
             "Victor Wembanyama": "Wemby", "Shai Gilgeous-Alexander": "Shai"}  # fmt: skip
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}
WORDS = {"pts": ("punto", "puntos"), "reb": ("rebote", "rebotes"), "ast": ("asistencia", "asistencias"),
         "fg3m": ("triple", "triples"), "stl": ("robo", "robos"), "blk": ("tapón", "tapones")}  # fmt: skip
SUMS = {"pra": "puntos, rebotes y asistencias", "pr": "puntos y rebotes", "pa": "puntos y asistencias", "ra": "rebotes y asistencias"}


def _n(x: float) -> str:
    return f"{x:.1f}".replace(".", ",")


def short_name(name: str) -> str:
    """Como se escribe en un tuit: "Jusuf Nurkić" → "Nurkic", "Kevin Porter Jr." → "Porter"."""
    if name in NICKNAMES:
        return NICKNAMES[name]
    plain = unicodedata.normalize("NFKD", name.replace("Đ", "D").replace("đ", "d")).encode("ascii", "ignore").decode()
    parts = [p for p in plain.split() if p.lower().strip(".") not in SUFFIXES]
    return parts[-1] if parts else name


def goal(side: str, line: float) -> int:
    """Lo que tiene que hacer para que salga el pick: más de 7,5 → 8 (o más); menos de 10,5 → 10 (o menos)."""
    return math.ceil(line) - 1 if side == "under" else math.floor(line) + 1


def replies(name: str, stat: str, side: str, line: float, vals: list[float], when: str, turn: int) -> list[str]:
    """Tres respuestas (dato, opinión y pregunta). vals: lo que hizo en cada partido, el más nuevo primero. Solo se da un
    dato que apoye el pick; si ninguno lo apoya, la opinión va sola. turn: para que no se repita la frase entre picks."""
    who, over, num = short_name(name), side != "under", goal(side, line)
    say = lambda phrases: phrases[turn % len(phrases)]
    ok = [card.hit(v, side, line) for v in vals]
    word = f" entre {SUMS[stat]}" if stat in SUMS else f" {WORDS[stat][num != 1]}"
    much = f"{num}{word}"  # "7 asistencias", "45 entre puntos, rebotes y asistencias"
    least = f"{num} o {'más' if over else 'menos'}{word}" if stat in SUMS else f"{much} o {'más' if over else 'menos'}"
    out = []

    # el tramo que más le apoya; los 10 últimos antes que los 5
    k, n = next(((sum(ok[:n]), n) for n, need in ((10, 7), (5, 4)) if len(ok) >= n and sum(ok[:n]) >= need), (0, 0))
    span = f"{k} de los últimos {n}" if k < n else f"los últimos {n}"
    if k:
        out.append(say([f"{who} lleva {least} en {span}, ojo {when}", f"Ojo con {who} {when}, {least} en {span}",
                        f"{who} ha llegado a {much} en {span}"] if over else
                       [f"{who} se ha quedado en {least} en {span}", f"Ojo que {who} no ha pasado de {much} en {span}",
                        f"{who} lleva {span} sin pasar de {much}"]))  # fmt: skip

    last, avg = [f"{v:g}" for v in vals[:3]], sum(vals) / len(vals)
    why = ""
    if all(ok[:3]):
        why = f". Viene de {last[0]}, {last[1]} y {last[2]}"
    elif card.hit(avg, side, line):
        why = f". Está en {_n(avg).removesuffix(',0')} de media esta temporada"
    out.append(say([f"Yo veo a {who} con {least} {when}{why}", f"Para mí {who} llega a {much} {when}{why}",
                    f"Yo creo que {who} hace {least} {when}{why}"] if over else
                   [f"Yo no veo a {who} pasando de {much} {when}{why}", f"Para mí {who} se queda en {least} {when}{why}",
                    f"Yo creo que {who} no pasa de {much} {when}{why}"]))  # fmt: skip

    many = "Cuánto" if stat in SUMS else f"Cuánt{'as' if stat == 'ast' else 'os'} {WORDS[stat][1]}"
    total = word if stat in SUMS else ""
    out.append(say([f"¿{many} le ponéis a {who} {when}{total}? ", f"¿{many} hace {who} {when}{total}? ", f"¿{many} creéis que hace {who} {when}{total}? "])
               + say([f"Yo digo {num} o más", f"Yo {num} mínimo", f"Yo creo que llega a {num}"] if over else
                     [f"Yo digo que no pasa de {num}", f"Yo {num} como mucho", f"Yo creo que se queda en {num} o menos"]))  # fmt: skip
    return out


def _season_games(s, pid: int, now: datetime) -> list[dict]:
    """Los partidos que ha jugado esta temporada, del más nuevo al más viejo."""
    season = _season("nba", now.date())
    return [g for g in player_games(s, pid, 100)["games"] if g["minutes"] and g["team_score"] is not None and g["season"] == season]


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
        fact = {"name": player.name, "game": {"home": {"short_name": home.short_name}, "away": {"short_name": away.short_name},
                                              "start_time": game.start_time.replace(tzinfo=UTC).isoformat()}}  # fmt: skip
        fact |= build(_season_games(s, pid, now), away if home.id == player.team_id else home)
        pics = images.for_pick(s, {"game": {"sport": "nba", "home": {"id": home.id}, "away": {"id": away.id}}, "player": {"id": pid}})
        return card.render_fact(fact, **pics)
    except Exception:  # sin imagen el texto sigue valiendo
        log.exception("Fact card render failed")
        return None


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


def streak_text(name: str, hot: bool, last: float, season: float, rival: str, tail: str) -> str:
    """El tuit de la racha del día (buffer.py); tail: los hashtags."""
    lead = f"🔥 {name} está on fire" if hot else f"🥶 {name} no anda fino"
    return (f"{lead}: {_n(last)} pts de media en sus últimos {STREAK_LAST} partidos ({_n(season)} en la temporada)."
                f" Esta noche, contra {rival} 👀{tail}")  # fmt: skip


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
        return {"value": last, "unit": "puntos", "sub": f"De media en sus últimos {STREAK_LAST} partidos", "tag": "Racha caliente" if hot else "Racha fría",
                "good": hot, "big": f"{last - season:+.1f}".replace(".", ","), "big_sub": f"Su media: {_n(season)} puntos", "tiles": [*_tiles(recent, games, "Temporada"), extra],
                "games": ten, "stat": "pts", "side": "over", "line": round(season, 1),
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


def _pick_card(s, lg: PickLog) -> bytes | None:
    def build(games: list[dict], rival: Team) -> dict:
        value = lambda g: card.stat_value(g["stats"], lg.stat)
        mean = lambda gs: sum(map(value, gs)) / len(gs)
        unit, num = discord.STAT_SHORT[lg.market], goal(lg.side, lg.line)
        ten, home = games[:10], s.get(Game, lg.game_id).home_team_id == s.get(Player, lg.player_id).team_id
        hits = sum(card.hit(value(g), lg.side, lg.line) for g in ten)
        good, amount = hits * 2 > len(ten), f"{num} o {'menos' if lg.side == 'under' else 'más'}"
        # en verde, lo que apoya el pick
        tile = lambda label, gs, foot: (label, _n(mean(gs)), foot, card.hit(mean(gs), lg.side, lg.line))
        count = lambda gs: f"en {len(gs)} partido{'s' * (len(gs) > 1)}"
        where, versus = [g for g in games if g["home"] == home], [g for g in games if g["opponent"]["id"] == rival.id]
        top = max(ten, key=value)
        tiles = [tile("Últimos 5", games[:5], "de media"), tile("Temporada", games, count(games))]
        if where:
            tiles.append(tile("En casa" if home else "Fuera de casa", where, count(where)))
        if versus:
            tiles.append(tile(f"Contra {rival.short_name}", versus, count(versus)))
        tiles += [("Su mejor partido", f"{value(top):g}", f"contra {top['opponent']['short_name']}", None), _tiles(games[:5], games, "Temporada")[-1]]
        return {"value": mean(ten), "unit": unit, "sub": f"De media en sus últimos {len(ten)} partidos", "good": good,
                "tag": "Pick de hoy", "big": f"{'-' if lg.side == 'under' else '+'}{lg.line:g}".replace(".", ","), "big_sub": unit, "tiles": tiles,
                "games": ten, "stat": lg.stat, "side": lg.side, "line": lg.line,
                "chart": (f"{unit}, ÚLTIMOS {len(ten)} PARTIDOS".upper(), f"{hits}/{len(ten)} CON {amount}".upper(), good)}  # fmt: skip

    return _fact_card(s, lg.player_id, build)


def send(now: datetime | None = None) -> int:
    """Un mensaje por cada pick gratis de un jugador NBA de las próximas 24 h, y fuera los que ya no valen. Devuelve cuántos manda."""
    now = now or datetime.now(UTC)
    if not (url := alerts._webhook(CHANNEL)):
        return 0
    with SessionLocal() as s:
        # los de la web (board_api.todays_picks), sin los VIP ni los que han perdido su valor
        live = {lg.id: (lg, g) for lg, g in s.execute(
            select(PickLog, Game).join(Game, Game.id == PickLog.game_id).order_by(Game.start_time, PickLog.id).where(
                PickLog.sport == "nba", PickLog.player_id.is_not(None), PickLog.vip.is_not(True), PickLog.withdrawn_at.is_(None),
                PickLog.result.is_(None), Game.start_time > _naive(now), Game.start_time <= _naive(now + WITHIN)))}  # fmt: skip
        done = {}
        for key in list(s.scalars(select(AlertSent.key).where(AlertSent.key.like("xpick:%")))):
            _, pick, mid = key.split(":")
            if int(pick) in live:
                done[int(pick)] = mid
            elif discord.delete_tweet(url, mid):  # también si ya lo quitó el botón "Ya tuiteado"
                s.execute(delete(AlertSent).where(AlertSent.key == key))
                s.commit()
        sent = 0
        for lg, game in live.values():
            if lg.id in done or (lg.stat not in WORDS and lg.stat not in SUMS):
                continue
            if len(games := _season_games(s, lg.player_id, now)) < MIN_GAMES:
                continue
            name = s.get(Player, lg.player_id).name
            start = game.start_time.replace(tzinfo=UTC).astimezone(alerts.MADRID)
            when = "esta noche" if start.hour >= 20 or start.hour < 9 else "hoy"
            options = replies(name, lg.stat, lg.side, lg.line, [card.stat_value(g["stats"], lg.stat) for g in games], when, lg.id)
            teams = "–".join(s.get(Team, t).short_name for t in (game.home_team_id, game.away_team_id))
            body = (f"💬 **{name}** · pick de la web: {(lg.bet or lg.title).removesuffix(name).strip()} ({teams}, {start:%H:%M})\nElige la que pegue con el tuit. La imagen es opcional.\n"
                    + "\n".join(f"```\n{o}\n```" for o in options))  # fmt: skip
            png = _pick_card(s, lg)
            if not (mid := discord.send_tweet(url, body, [("dato.png", png)] if png else [], name)):
                continue  # se reintenta en la siguiente pasada
            alerts._store(s, CHANNEL, [f"xpick:{lg.id}:{mid}"])
            sent += 1
        if sent:
            log.info("X replies sent: %d", sent)
        return sent

"""Lo que suena en el canal gratis de Telegram, a horas en las que se puede leer (Madrid):

- 10:00 los resultados de la jornada de ayer en un solo mensaje con su imagen, también el del VIP;
- 12:00, al acabar una semana o un mes, su balance con el calendario, en silencio;
- 14:00 el pick del día: el gratis que más viene cumpliendo, con su tarjeta y el porqué. Si luego el jugador es baja, su mensaje
  se corrige solo (y en la lista del día sale que no juega).

La lista con todos los picks del día (alerts.refresh_telegram_day) y sus tarjetas, según salen en Discord (alerts.send_telegram_cards), van en silencio. Antes cada cosa llegaba cuando acababa,
entre la 1:00 y las 5:30, y casi nadie lo leía (20/12/2026: 38 miembros, de 2 a 7 visitas por mensaje).
"""

import logging
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import delete, select

from bet321 import tracking
from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, PickLog, Player, Team
from bet321.notify import alerts, card, images, telegram, x_replies

log = logging.getLogger(__name__)

RESULTS_AT, RESULTS_LATEST = time(10), time(12)  # si a las 10:00 falta alguno por liquidar, se espera hasta las 12:00
PICK_AT, PICK_UNTIL = time(14), time(21)  # sin picks a las 14:00, el primero que salga; más tarde ya no da tiempo a verlo


def _keys(s, prefix: str) -> list[str]:
    return list(s.scalars(select(AlertSent.key).where(AlertSent.key.like(f"{prefix}%")).order_by(AlertSent.id)))


def _pick(s, lg: PickLog, game: Game, games: list[dict], now: datetime) -> dict:
    """El pick guardado, como lo piden la tarjeta y el texto."""
    team = lambda t: {"id": t.id, "name": t.name, "short_name": t.short_name}
    price = tracking.price_now(s, lg, now) or lg.price
    return {
        "game": {"id": game.id, "sport": lg.sport, "start_time": game.start_time.replace(tzinfo=UTC).isoformat(),
                 "home": team(s.get(Team, game.home_team_id)), "away": team(s.get(Team, game.away_team_id))},
        "player": {"id": lg.player_id, "name": s.get(Player, lg.player_id).name}, "market": lg.market, "stat": lg.stat,
        "side": lg.side, "line": lg.line, "bookmaker": lg.bookmaker, "price": price, "implied": 1 / price,
        "prob": lg.raw_prob or lg.prob, "prudent_prob": lg.prudent_prob, "units": lg.units, "games": games,
    }  # fmt: skip


def pick_of_day(s, now: datetime) -> bool:
    """El pick del día, sin repetir jugador en x_replies.STREAK_REPEAT_DAYS días. Su clave: tg-pick:<día>:<jugador>:<mensaje>:<pick>."""
    today = now.astimezone(alerts.MADRID).date()
    if _keys(s, f"tg-pick:{today}:"):
        return False
    days = {f"{today - timedelta(days=i)}" for i in range(1, x_replies.STREAK_REPEAT_DAYS)}
    recent = {int(k.split(":")[2]) for k in _keys(s, "tg-pick:") if k.split(":")[1] in days}
    if not (found := x_replies.pick_streak(s, now, recent)):
        return False
    lg, game, games, hits = found
    pick = _pick(s, lg, game, games, now)
    mine = s.get(Player, lg.player_id).team_id
    rival = pick["game"]["away" if game.home_team_id == mine else "home"]
    vals = [(g["opponent"]["id"], card.stat_value(g["stats"], lg.stat)) for g in games]
    detail = x_replies.streak_detail(pick["player"]["name"], lg.stat, lg.side, lg.line, [v for _, v in vals],
                                     [v for t, v in vals if t == rival["id"]], rival["name"])  # fmt: skip
    of = x_replies.STREAK_OF
    why = f"Lo ha cumplido en {hits} de sus últimos {of} partidos." if hits < of else f"Lo ha cumplido en sus últimos {of} partidos."
    png = card.render_pick(pick, **images.for_pick(s, pick))
    mid = telegram.send_pick_of_day(png, telegram.public_pick_caption(pick, f"{why} {detail}".strip(), len(x_replies.live_picks(s, now)) - 1, now))
    if mid:
        alerts._store(s, "TELEGRAM", [f"tg-pick:{today}:{lg.player_id}:{mid}:{lg.id}"])
    return bool(mid)


def correct_out(s, now: datetime) -> None:
    """Un jugador con pick es baja: se dice en la lista del día y, si era el pick del día, en su mensaje. Una vez por pick: tg-out:<pick>.
    shortcut: si al final juega, el mensaje del pick del día no vuelve a como estaba; guardar su texto si llega a pasar."""
    mids = {int(p[4]): int(p[3]) for k in _keys(s, "tg-pick:") if len(p := k.split(":")) == 5}
    done = set(_keys(s, "tg-out:"))
    for lg, game, player in x_replies.out_picks(s, now):
        if lg.vip or (key := f"tg-out:{lg.id}") in done:
            continue
        alerts._refresh_days(s, [lg])
        if lg.id not in mids or telegram.void_pick_of_day(mids[lg.id], player.name, lg.bet or lg.title, x_replies.when_of(game)):
            alerts._store(s, "TELEGRAM", [key])


def results(s, now: datetime) -> bool:
    """Los resultados de la jornada de ayer (de las 8:00 a las 8:00 de Madrid) en un mensaje. Si luego se liquida otro pick, el
    mensaje se cambia en silencio. Su clave: tg-results:<día>:<cuántos>:<mensaje>."""
    madrid = now.astimezone(alerts.MADRID)
    day = madrid.date() - timedelta(days=1)
    lo = datetime.combine(day, time(8), alerts.MADRID)
    hi = datetime.combine(day + timedelta(days=1), time(8), alerts.MADRID)
    logs = list(s.scalars(select(PickLog).join(Game, Game.id == PickLog.game_id).order_by(Game.start_time, PickLog.id)
                          .where(Game.start_time >= tracking._naive(lo), Game.start_time < tracking._naive(hi))))  # fmt: skip
    done = [lg for lg in logs if lg.result]
    old = _keys(s, f"tg-results:{day}:")
    if not done or (old and int(old[-1].split(":")[2]) >= len(done)):
        return False
    if not old and (madrid.time() >= PICK_AT or (len(done) < len(logs) and madrid.time() < RESULTS_LATEST)):
        return False  # falta alguno y aún se puede esperar, o ya es tarde para contar lo de ayer
    done.sort(key=lambda lg: not lg.vip)  # el VIP, el primero; los demás, por hora
    label = f"{day:%d/%m}"
    try:
        png = card.render_summary(label, [(lg.result, ("VIP · " if lg.vip else "") + (lg.bet or lg.title), lg.price, lg.units,
                                           tracking.units_profit(lg)) for lg in done])  # fmt: skip
    except Exception:  # sin imagen, la lista va en el texto
        log.exception("Telegram results card failed")
        png = None
    if not (mid := telegram.send_results(done, label, png, silent=bool(old))):
        return False
    for key in old:
        if telegram.drop_public(int(key.rsplit(":", 1)[-1])):
            s.execute(delete(AlertSent).where(AlertSent.key == key))
    alerts._store(s, "TELEGRAM", [f"tg-results:{day}:{len(done)}:{mid}"])
    return True


def recap(s, now: datetime) -> bool:
    """El balance de la semana o del mes que acabó ayer, con su calendario. Su clave: tg-recap:<día>:<mensaje>."""
    today = now.astimezone(alerts.MADRID).date()
    if not (closed := alerts.just_closed(today)) or _keys(s, f"tg-recap:{today}:") or not (logs := alerts._period_logs(s, *closed[:2])):
        return False
    start, _, title = closed
    if not (images := alerts.period_calendar(s, logs, start, title)) or not (mid := telegram.send_recap(logs, title, images[0][1])):
        return False
    alerts._store(s, "TELEGRAM", [f"tg-recap:{today}:{mid}"])
    return True


def publish(now: datetime | None = None) -> int:
    """Lo que toque a esta hora. Se llama en cada pasada; devuelve cuántos mensajes salen."""
    now = now or datetime.now(UTC)
    madrid, sent = now.astimezone(alerts.MADRID), 0
    with SessionLocal() as s:
        correct_out(s, now)
        if madrid.time() >= RESULTS_AT:  # todo el día, por si se liquida otro
            sent += results(s, now)
        if RESULTS_LATEST <= madrid.time() < PICK_AT:
            sent += recap(s, now)
        if PICK_AT <= madrid.time() < PICK_UNTIL:
            sent += pick_of_day(s, now)
    return sent

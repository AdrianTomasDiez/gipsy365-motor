"""Seguimiento de los picks: apuesta recomendada según la banca, liquidación con los resultados y balance.

Plan de banca (decidido con el usuario el 29/11/2026; unidades revisadas el 30/11): banca inicial de 200 € (1 u = 2 €), unidad = 1 % de la banca
del lunes; cada pick lleva de 0,5 a 3 u con Kelly a 1/4 sobre nuestra probabilidad encogida hacia la del mercado;
como mucho un 10 % de la banca apostado al día.
"""

import json
import math
from collections import defaultdict
import os
from datetime import UTC, datetime, timedelta
from statistics import NormalDist
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from bet321.analysis.insights import hits
from bet321.analysis.value import BOOK_GROUP, SHARP, SPANISH_BOOKS, devig, fair_probs, net_price, poisson_over, sides_for
from bet321.models import AlertSent, Game, Odds, OwnBet, PickBet, PickLog, Player, PlayerGameStats, ValueLog
from bet321.notify.card import stat_value
from bet321.notify.discord import MARKETS, PROPS, bet_text
from bet321.odds_api import FOOTBALL_PROP_STATS, PROP_STATS

UNIT_PCT = 0.01  # 1 u = 1 % de la banca del lunes, lo habitual entre profesionales (antes 2 %)
MIN_UNITS, MAX_UNITS = 0.5, 3.0
DAY_CAP = 0.20  # tope de euros apuntados al día: el mismo 20 % que el de los picks muy buenos (alerts)
STOP = 0.70  # por debajo del 70 % de la banca inicial no se recomienda apostar
NO_STATS_VOID = timedelta(hours=48)  # partido acabado y sin stats del jugador: no jugó, apuesta nula
MADRID = ZoneInfo("Europe/Madrid")
FRESH = timedelta(minutes=5)  # una descarga de una casa tarda menos: más viejo = de una descarga anterior


def _naive(dt: datetime) -> datetime:
    # SQLite guarda sin zona horaria; todo lo que se escribe es UTC
    return dt.astimezone(UTC).replace(tzinfo=None)


# personas que apuestan los picks (id de Discord): solo cuentan sus reacciones ✅; cada una con su banca y su
# canal de balance privado. bank None = lleva solo unidades (sin euros). Van en el secreto GIPSY_BETTORS (JSON)
# para no publicar ids ni bancas en el repositorio público; el primero es el dueño (la web enseña su banca).
BETTORS: dict[str, dict] = json.loads(os.environ.get("GIPSY_BETTORS") or "{}")
OWNER = next(iter(BETTORS), "")
START_BANK = float((BETTORS.get(OWNER) or {}).get("bank") or 100.0)


def _bets(session: Session, user: str):
    return select(PickBet, PickLog).join(PickLog, PickLog.id == PickBet.pick_id).where(PickBet.user_id == user)


def euros_profit(bet: PickBet, lg: PickLog) -> float:
    if bet.stake is None or lg.result is None:
        return 0.0
    price = bet.price or lg.price  # su cuota real si la sabemos (puede no ser la del aviso)
    return round(bet.stake * (price - 1), 2) if lg.result == "win" else (-bet.stake if lg.result == "loss" else 0.0)


def bank(session: Session, user: str = OWNER, before: datetime | None = None) -> float | None:
    """Banca de una persona: la inicial más lo ganado o perdido en los picks que marcó. None si va sin euros."""
    start = BETTORS[user]["bank"]
    if start is None:
        return None
    query = _bets(session, user).where(PickLog.result.is_not(None))
    if before is not None:
        query = query.where(PickLog.settled_at < _naive(before))
    own = select(OwnBet).where(OwnBet.user_id == user, OwnBet.settled_at.is_not(None))
    if before is not None:
        own = own.where(OwnBet.settled_at < _naive(before))
    return start + sum(euros_profit(b, lg) for b, lg in session.execute(query)) + sum(map(own_profit, session.scalars(own)))


def own_profit(b: OwnBet) -> float:
    if b.result == "win":
        return round(b.stake * (b.price - 1), 2)
    return -b.stake if b.result == "loss" and not b.free else 0.0


def apply_own_bets(session: Session, rows: list[dict], now: datetime | None = None) -> int:
    """Apuestas propias del Worker (botón "➕ Apuesta propia"): crea, cambia o borra ("deleted") por id. Solo
    personas de BETTORS con euros. Devuelve cuántas cambian."""
    now = now or datetime.now(UTC)
    changed = 0
    for r in rows:
        user = r.get("discord_id")
        if user not in BETTORS or BETTORS[user].get("bank") is None:
            continue
        bet = session.get(OwnBet, r["id"])
        if r.get("result") == "deleted":
            if bet:
                session.delete(bet)
                changed += 1
            continue
        if bet is None:
            bet = OwnBet(id=r["id"], created_at=datetime.fromisoformat(r["created_at"]).astimezone(UTC))
            session.add(bet)
        before = (bet.user_id, bet.book, bet.what, bet.price, bet.stake, bool(bet.free), bet.result)
        if bet.result != r.get("result"):
            bet.settled_at = now if r.get("result") else None
        bet.user_id, bet.book, bet.what, bet.price, bet.stake, bet.free, bet.result = (
            user, r["book"], r["what"], float(r["price"]), float(r["stake"]), bool(r.get("free")), r.get("result"))
        changed += before != (bet.user_id, bet.book, bet.what, bet.price, bet.stake, bet.free, bet.result)
    session.commit()
    return changed


def week_start(now: datetime) -> datetime:
    local = now.astimezone(MADRID)
    return (local - timedelta(days=local.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)


def unit(session: Session, now: datetime, user: str = OWNER) -> float | None:
    """1 % de la banca que había el lunes: así la apuesta no cambia en mitad de la semana."""
    start = bank(session, user, week_start(now))
    return None if start is None else round(start * UNIT_PCT, 2)


def staked_today(session: Session, now: datetime, user: str = OWNER) -> float:
    midnight = now.astimezone(MADRID).replace(hour=0, minute=0, second=0, microsecond=0)
    query = select(func.coalesce(func.sum(PickBet.stake), 0.0)).where(PickBet.user_id == user,
                                                                     PickBet.placed_at >= _naive(midnight))  # fmt: skip
    own = select(func.coalesce(func.sum(OwnBet.stake), 0.0)).where(OwnBet.user_id == user, OwnBet.free.is_not(True),
                                                                  OwnBet.created_at >= _naive(midnight))  # fmt: skip
    return session.scalar(query) + session.scalar(own)  # lo apostado por su cuenta también es dinero real del día


def euros_for(session: Session, user: str, units: float, now: datetime) -> float | None:
    """Euros de una apuesta de `units` unidades para esa persona, con el tope del 10 % de su banca al día."""
    current, u = bank(session, user), unit(session, now, user)
    if current is None or u is None:
        return None
    room = max(0.0, round(current * DAY_CAP - staked_today(session, now, user), 1))
    return min(round(units * u, 1), room)


TRUST = 0.25  # cuánto nos fiamos de nuestra probabilidad frente a la del mercado (recalibrar con el CLV a los 100 picks)
KELLY_STAKE = 1 / 4  # Kelly a 1/4: lo habitual entre profesionales; Kelly completo arruina si la ventaja está inflada
VIG = 0.045  # margen típico: si no hay consenso de casas, la probabilidad justa es la implícita menos esto
WARNINGS = ("back-to-back",)  # razones en contra que restan media unidad


def conservative_prob(pick: dict) -> float:
    """Nuestra probabilidad encogida hacia la del mercado (Baker y McHale, 2013): las estadísticas sobreestiman la
    ventaja y el mercado sabe cosas que no vemos (bajas, minutos). Con TRUST = 0,25 manda sobre todo el mercado."""
    if pick.get("prudent_prob"):  # 07/12: los picks de la regla de rachas traen la suya (picks.with_min_price)
        return pick["prudent_prob"]
    market = pick.get("market_prob") or (1 / pick["price"]) * (1 - VIG)
    return market + TRUST * (pick["prob"] - market)


def units_for(pick: dict, kelly: float = KELLY_STAKE, cap: float = MAX_UNITS) -> float:
    """Unidades con Kelly a 1/4 sobre la probabilidad conservadora, en pasos de 0,5 entre 0,5 y 3 (1 u = 1 % de la
    banca). Sustituye a los escalones del 29/11, que con probabilidades infladas daban casi siempre 1,5 u."""
    p, price = conservative_prob(pick), pick["price"]
    # (p·cuota − 1) / (cuota − 1): la fracción de la banca que diría Kelly completo
    units = round((p * price - 1) / (price - 1) * kelly / UNIT_PCT * 2) / 2
    if any(w in c for c in pick.get("cons") or [] for w in WARNINGS):
        units -= 0.5
    return min(cap, max(MIN_UNITS, units))


CLV_MIN_N = 10  # picks con CLV de ese mercado o casa para fiarse de su media
TRUSTED_PICKS = 150  # hasta tener tantos picks con CLV y su media positiva, ningún pick pasa de CAP_UNITS
CAP_UNITS = 1.5  # 03/12: los picks de 2 u eran los de peor CLV (−6,5 %)
# 07/12, con 64 picks: el modelo esperaba un 65 % y se acertó un 52 % (lo que daban las cuotas) y CLV 0:
# Kelly con una probabilidad inflada apuesta más justo donde más se equivoca. Stake fijo hasta tener 150 picks con
# CLV medio positivo (None = volver a Kelly)
FLAT_UNITS = 1.0


def _mean(xs: list[float]) -> float | None:
    return sum(xs) / len(xs) if xs else None


def pick_units(session: Session, pick: dict) -> float:
    """Unidades del pick (lo que sale en el mensaje y mide el historial): FLAT_UNITS hasta fiarnos; luego Kelly a 1/4, a 1/8 si su mercado o su casa
    van con CLV negativo (10 picks o más), y como mucho 1,5 u hasta tener 150 picks con CLV medio positivo."""
    rows = session.execute(select(PickLog.market, PickLog.bookmaker, PickLog.clv).where(PickLog.clv.is_not(None))).all()
    groups = ([c for m, _, c in rows if m == pick["market"]], [c for _, b, c in rows if b == pick["bookmaker"]])
    losing = any(len(g) >= CLV_MIN_N and _mean(g) < 0 for g in groups)
    trusted = len(rows) >= TRUSTED_PICKS and _mean([c for *_, c in rows]) > 0
    if FLAT_UNITS and not trusted:
        return FLAT_UNITS
    return units_for(pick, KELLY_STAKE / 2 if losing else KELLY_STAKE, MAX_UNITS if trusted else CAP_UNITS)


def log(session: Session, key: str, pick: dict, now: datetime, where: tuple[str, str] | None = None, vip: bool = False) -> None:
    player = pick["player"]
    title = f"{player['name']} · {pick['label']}" if player else f"{pick['title']} · {pick['label']}"
    session.add(PickLog(
        key=key, sent_at=now, game_id=pick["game"]["id"], sport=pick["game"]["sport"], market=pick["market"],
        player_id=player and player["id"], stat=pick["stat"] if player else None, side=pick["bet_side"],
        line=pick["bet_line"], title=title, bookmaker=pick["bookmaker"], price=pick["price"], prob=pick["prob"],
        raw_prob=pick["prob"], prudent_prob=round(conservative_prob(pick), 4),
        units=pick["units"], stake=0.0, channel_id=where and where[0], message_id=where and where[1],
        bet=bet_text(pick), min_price=round(1 / conservative_prob(pick), 2), vip=vip,
    ))  # fmt: skip


def _last_odds(session: Session, lg: PickLog, at: datetime) -> Odds | None:
    """Última descarga antes de `at` de la cuota del pick en su casa (mismo mercado, lado y línea)."""
    return session.scalar(select(Odds).where(
        Odds.game_id == lg.game_id, Odds.market == lg.market, Odds.bookmaker == lg.bookmaker, Odds.side == lg.side,
        Odds.player_id.is_(None) if lg.player_id is None else Odds.player_id == lg.player_id,
        Odds.line.is_(None) if lg.line is None else Odds.line == lg.line,
        Odds.fetched_at <= _naive(at),
    ).order_by(Odds.fetched_at.desc()).limit(1))  # fmt: skip


def bet_price(session: Session, lg: PickLog, at: datetime) -> float | None:
    """Cuota de la casa del pick en la última descarga antes de `at` (cuando se vio la ✅); None si no hay."""
    return (o := _last_odds(session, lg, at)) and o.price


def pending(session: Session, now: datetime, withdrawn: bool = False) -> list[PickLog]:
    """Picks aún no empezados: los que siguen en pie o, con `withdrawn`, los retirados."""
    return list(session.scalars(
        select(PickLog).join(Game, Game.id == PickLog.game_id)
        .where(PickLog.result.is_(None), Game.start_time > _naive(now),
               PickLog.withdrawn_at.is_not(None) if withdrawn else PickLog.withdrawn_at.is_(None))))  # fmt: skip


def lost_value(session: Session, now: datetime) -> list[tuple[PickLog, float]]:
    """Picks aún no empezados ni retirados cuya casa ya paga menos de min_price: [(pick, cuota de ahora)].
    Solo con la cuota de la última descarga de esa casa: si ya no ofrece la línea, su cuota vieja no cuenta."""
    rows = session.scalars(
        select(PickLog).join(Game, Game.id == PickLog.game_id)
        .where(PickLog.result.is_(None), PickLog.withdrawn_at.is_(None), PickLog.min_price.is_not(None),
               Game.start_time > _naive(now))
    ).all()  # fmt: skip
    out = []
    for lg in rows:
        o = _last_odds(session, lg, now)
        latest = o and session.scalar(select(func.max(Odds.fetched_at)).where(
            Odds.game_id == lg.game_id, Odds.bookmaker == lg.bookmaker, Odds.fetched_at <= _naive(now)))  # fmt: skip
        if o and o.price < lg.min_price and latest - o.fetched_at < FRESH:
            out.append((lg, o.price))
    return out


GONE_BOOKS = ("Winamax", "LeoVegas", "Paf")  # cada descarga trae la página entera: si falta la línea, la han quitado
# shortcut: Bet365, Betway y bwin (OddsPapi) no entran: una descarga suya puede no traer todos los mercados
GONE_AFTER = timedelta(minutes=25)  # que falte en dos pasadas seguidas: Winamax suspende las props un rato a veces


def gone_lines(session: Session, now: datetime) -> list[PickLog]:
    """Picks aún no empezados ni retirados cuya casa ya no ofrece la línea: lleva GONE_AFTER sin salir en las descargas
    del partido (store_odds_snapshot solo mueve fetched_at de las líneas que siguen) y la última es de hace poco."""
    rows = session.scalars(
        select(PickLog).join(Game, Game.id == PickLog.game_id)
        .where(PickLog.result.is_(None), PickLog.withdrawn_at.is_(None), PickLog.bookmaker.in_(GONE_BOOKS),
               Game.start_time > _naive(now))
    ).all()  # fmt: skip
    out = []
    for lg in rows:
        o = _last_odds(session, lg, now)
        latest = o and session.scalar(select(func.max(Odds.fetched_at)).where(
            Odds.game_id == lg.game_id, Odds.bookmaker == lg.bookmaker, Odds.fetched_at <= _naive(now)))  # fmt: skip
        if o and latest - o.fetched_at >= GONE_AFTER and _naive(now) - latest < timedelta(minutes=30):
            out.append(lg)
    return out


def price_now(session: Session, lg: PickLog, now: datetime) -> float | None:
    """Lo que paga ahora la casa del pick, o None si la línea no sale en su última descarga del partido."""
    o = _last_odds(session, lg, now)
    latest = o and session.scalar(select(func.max(Odds.fetched_at)).where(
        Odds.game_id == lg.game_id, Odds.bookmaker == lg.bookmaker, Odds.fetched_at <= _naive(now)))  # fmt: skip
    return o.price if o and latest - o.fetched_at < FRESH else None


def back_in_value(session: Session, now: datetime) -> list[tuple[PickLog, float]]:
    """Picks retirados y aún no empezados que vuelven a valer: su casa ofrece otra vez la línea en la última descarga
    (reciente) y a min_price o más. [(pick, cuota de ahora)]. Es justo lo contrario de lost_value y gone_lines."""
    rows = session.scalars(
        select(PickLog).join(Game, Game.id == PickLog.game_id)
        .where(PickLog.result.is_(None), PickLog.withdrawn_at.is_not(None), Game.start_time > _naive(now))
    ).all()  # fmt: skip
    out = []
    for lg in rows:
        o = _last_odds(session, lg, now)
        latest = o and session.scalar(select(func.max(Odds.fetched_at)).where(
            Odds.game_id == lg.game_id, Odds.bookmaker == lg.bookmaker, Odds.fetched_at <= _naive(now)))  # fmt: skip
        if o and latest - o.fetched_at < FRESH and _naive(now) - latest < timedelta(minutes=30) \
                and (lg.min_price is None or o.price >= lg.min_price):
            out.append((lg, o.price))
    return out


def fix_price(session: Session, text: str, price: float, user: str = OWNER) -> list[str]:
    """Corrige a mano la cuota real de las apuestas de `user` cuyo pick contiene `text` (las más recientes primero).
    Solo cambia si hay exactamente una; si no, devuelve las candidatas para afinar la búsqueda."""
    rows = session.execute(_bets(session, user).where(PickLog.title.ilike(f"%{text}%")).order_by(PickLog.sent_at.desc())).all()
    if len(rows) == 1:
        rows[0][0].price, rows[0][0].locked = price, True  # locked: que una ✅ que falte no la borre
        session.commit()
    return [f"{lg.sent_at:%d/%m} · {lg.title} · {lg.bookmaker} {bet.price or lg.price:.2f}" for bet, lg in rows]


def update_placed(session: Session, reactors, now: datetime | None = None) -> int:
    """Apunta quién ha apostado cada pick según sus reacciones ✅; solo hasta que empieza el partido.

    reactors(canal, mensaje) -> ids de Discord que reaccionaron, o None si no se pudo saber (no se toca nada).
    Solo cuentan las personas de BETTORS. Devuelve cuántas apuestas se añaden o quitan.
    """
    now = now or datetime.now(UTC)
    rows = session.execute(
        select(PickLog).join(Game, Game.id == PickLog.game_id)
        .where(PickLog.message_id.is_not(None), PickLog.result.is_(None), Game.start_time > _naive(now))
    ).scalars().all()  # fmt: skip
    changed = 0
    for lg in rows:
        who = reactors(lg.channel_id, lg.message_id)
        if who is None:
            continue
        have = {b.user_id: b for b in session.scalars(select(PickBet).where(PickBet.pick_id == lg.id))}
        for user in BETTORS:
            if user in who and user not in have:
                session.add(PickBet(pick_id=lg.id, user_id=user, stake=euros_for(session, user, lg.units, now),
                                    price=bet_price(session, lg, now), placed_at=now))
                session.flush()  # para que el tope del día cuente esta apuesta en la siguiente
                changed += 1
            elif user not in who and user in have and not have[user].locked:
                session.delete(have[user])
                changed += 1
        # compatibilidad: la columna antigua sigue reflejando al dueño (también si su apuesta está fijada sin ✅)
        lg.placed = OWNER in who or bool(have.get(OWNER) and have[OWNER].locked)
    session.commit()
    return changed


def apply_web_bets(session: Session, rows: list[dict], now: datetime | None = None) -> int:
    """Lo apuntado en la web por quien vinculó su Discord pasa a su balance de Discord: su cuota y sus euros.

    Solo picks sin liquidar y personas de BETTORS. Quedan fijadas (locked): quitar la ✅ no las borra, porque la
    persona dijo en la web que apostó. Quien lleva solo unidades (banca None) se queda sin euros: solo cambia la cuota.
    """
    now = now or datetime.now(UTC)
    changed = 0
    for r in rows:
        user, pick_id = r.get("discord_id"), r.get("pick_id")
        if user not in BETTORS:
            continue
        lg = session.get(PickLog, pick_id)
        if lg is None or lg.result is not None:
            continue
        stake = None if BETTORS[user].get("bank") is None else r.get("stake")
        bet = session.scalar(select(PickBet).where(PickBet.pick_id == pick_id, PickBet.user_id == user))
        if bet is None:
            session.add(PickBet(pick_id=pick_id, user_id=user, stake=stake, price=r.get("price"), placed_at=now, locked=True))
        elif (bet.stake, bet.price, bet.locked) != (stake, r.get("price"), True):
            bet.stake, bet.price, bet.locked = stake, r.get("price"), True
        else:
            continue
        changed += 1
    session.commit()
    return changed


def apply_bet_edits(session: Session, edits: list[dict], now: datetime | None = None) -> int:
    """Euros y cuota apuntados con el botón "✏️ Mi apuesta" de Discord: igual que lo de la web, la apuesta queda
    fijada (locked) aunque no haya ✅. Quien no está en BETTORS se ignora. Devuelve cuántas apuestas cambian."""
    changed = apply_web_bets(session, edits, now)
    for e in edits:
        if e.get("discord_id") == OWNER and (lg := session.get(PickLog, e.get("pick_id"))) and lg.result is None:
            lg.placed = True  # compatibilidad: la columna antigua refleja al dueño
    session.commit()
    return changed


def add_frozen(session: Session, frozen: dict[str, list[str]], now: datetime | None = None) -> int:
    """Apuestas marcadas con ✅ mientras el PC dormía: el Worker de Cloudflare guardó quién reaccionó antes del partido.

    shortcut: solo añade; quitar la ✅ con el PC apagado no se ve. Si molesta, que el Worker guarde también las bajas.
    """
    now = now or datetime.now(UTC)
    rows = session.execute(
        select(PickLog, Game.start_time).join(Game, Game.id == PickLog.game_id)
        .where(PickLog.message_id.in_(list(frozen)), PickLog.result.is_(None), Game.start_time <= _naive(now))
    ).all()  # fmt: skip
    added = 0
    for lg, start in rows:
        who = set(frozen[lg.message_id])
        have = set(session.scalars(select(PickBet.user_id).where(PickBet.pick_id == lg.id)))
        at = start.replace(tzinfo=UTC)  # cuenta para el tope del día del partido, no del de hoy
        for user in BETTORS:
            if user in who and user not in have:
                session.add(PickBet(pick_id=lg.id, user_id=user, stake=euros_for(session, user, lg.units, at),
                                    price=bet_price(session, lg, at), placed_at=at))
                session.flush()
                added += 1
        lg.placed = bool(lg.placed) or OWNER in who
    session.commit()
    return added


def outcome(market: str, side: str, line: float | None, home: int, away: int) -> tuple[str, float]:
    """(resultado, valor) de un mercado de equipo con el marcador final."""
    if market in ("totals", "team_totals_home", "team_totals_away"):
        total = {"totals": home + away, "team_totals_home": home, "team_totals_away": away}[market]
        return ("push" if total == line else "win" if (total > line) == (side == "over") else "loss"), total
    if side == "draw":  # 1X2 del fútbol (avisos de value)
        return ("win" if home == away else "loss"), home - away
    margin = (home - away) if side == "home" else (away - home)
    if market == "h2h":
        return ("win" if margin > 0 else "loss"), margin
    hcap = line if side == "home" else -line  # spreads: la línea guardada es la del local
    return ("push" if margin + hcap == 0 else "win" if margin + hcap > 0 else "loss"), margin


SHIFT_MAX = 2  # como mucho 2 de diferencia entre la línea de referencia y la del pick
# varianza / media de cada estadística (jugadores con 20+ min, base del 16/12). Poisson supone 1: con los puntos se
# quedaba muy corta y, al bajar de línea, inflaba la probabilidad del «más de»
DISPERSION = {"player_points": 2.7, "player_points_rebounds_assists": 2.5, "player_points_rebounds": 2.6,
              "player_points_assists": 2.5, "player_rebounds_assists": 1.3}


def count_over(mean: float, line: float, ratio: float = 1.0) -> float:
    """P(X > line) de un conteo con esa media y varianza = ratio · media (binomial negativa; Poisson si ratio ≤ 1)."""
    if ratio <= 1:
        return poisson_over(mean, line)
    n, q = mean / (ratio - 1), 1 - 1 / ratio  # binomial negativa: n éxitos, q = prob. de fallo
    pmf = cdf = (1 - q) ** n
    for k in range(math.floor(line)):
        pmf *= (k + n) / (k + 1) * q
        cdf += pmf
    return 1 - cdf


def shifted_over(p_over: float, from_line: float, to_line: float, ratio: float = 1.0) -> float:
    """P(más de to_line) a partir de P(más de from_line), con la dispersión de la estadística (DISPERSION)."""
    lo, hi = 0.01, 200.0  # la media que da p_over en from_line (crece con la media)
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if count_over(mid, from_line, ratio) < p_over else (lo, mid)
    return count_over((lo + hi) / 2, to_line, ratio)


def _other_line(session: Session, log_: PickLog, start: datetime, sharp: bool) -> dict[str, float] | None:
    """Probabilidad justa en la línea del pick a partir de una línea cercana con los dos lados (solo props de jugador):
    la de Pinnacle (sharp) o el consenso del resto de casas. 16/12: los picks en líneas alternativas (solo «más de»)
    se quedaban sin CLV. Última descarga de cada casa entre el pick y el inicio."""
    if not log_.market.startswith("player_") or log_.line is None or log_.player_id is None:
        return None
    rows = session.scalars(select(Odds).where(
        Odds.game_id == log_.game_id, Odds.market == log_.market, Odds.player_id == log_.player_id,
        Odds.bookmaker == SHARP if sharp else Odds.bookmaker != SHARP,
        Odds.line.between(log_.line - SHIFT_MAX, log_.line + SHIFT_MAX),
        Odds.fetched_at < _naive(start), Odds.fetched_at > _naive(log_.sent_at),
    )).all()  # fmt: skip
    latest = {}
    for o in rows:
        latest[o.bookmaker] = max(latest.get(o.bookmaker, o.fetched_at), o.fetched_at)
    lines = defaultdict(lambda: defaultdict(dict))  # línea -> casa -> lado -> cuota
    for o in rows:
        if o.fetched_at == latest[o.bookmaker]:
            lines[o.line][o.bookmaker][o.side] = net_price(o.bookmaker, o.price)
    both = {ln: {b: x for b, x in books.items() if {"over", "under"} <= x.keys()} for ln, books in lines.items()}
    both = {ln: books for ln, books in both.items() if books}
    if not both:
        return None
    line = min(both, key=lambda ln: abs(ln - log_.line))
    fair, _ = fair_probs(both[line], ["over", "under"])
    fair = fair or devig(next(iter(both[line].values())))
    over = shifted_over(fair["over"], line, log_.line, DISPERSION.get(log_.market, 1.0))
    return {"over": over, "under": 1 - over}


def closing(session: Session, log_: PickLog, start: datetime) -> tuple[float | None, float | None]:
    """(cuota de cierre en la casa del pick, probabilidad justa de nuestro lado al cierre) con la última
    descarga de cada casa entre el envío del pick y el inicio. Si Pinnacle está al cierre, manda su
    probabilidad justa sin margen; si no, el consenso de casas (o Pinnacle antes del inicio si no hubo descarga posterior)."""
    rows = session.scalars(select(Odds).where(
        Odds.game_id == log_.game_id, Odds.market == log_.market,
        Odds.player_id.is_(None) if log_.player_id is None else Odds.player_id == log_.player_id,
        Odds.line.is_(None) if log_.line is None else Odds.line == log_.line,
        Odds.fetched_at < _naive(start),
        Odds.fetched_at > _naive(log_.sent_at),  # el cierre es una descarga posterior al pick; si no hay, sin dato
    )).all()  # fmt: skip
    last = {}
    for o in rows:
        last[o.bookmaker] = max(last.get(o.bookmaker, o.fetched_at), o.fetched_at)
    books = {}
    for o in rows:
        if o.fetched_at == last[o.bookmaker]:
            books.setdefault(o.bookmaker, {})[o.side] = net_price(o.bookmaker, o.price)
    sides = sides_for(log_.market, books)
    if SHARP in books and all(s in books[SHARP] for s in sides):
        fair = devig({s: books[SHARP][s] for s in sides})
    elif not (fair := _other_line(session, log_, start, sharp=True)):  # Pinnacle en otra línea cercana, antes que el resto
        fair, _ = fair_probs(books, sides)
    if fair is None:  # una sola casa con los dos lados al cierre posterior al envío: mejor eso que sin CLV
        fair = next((devig({s: b[s] for s in sides}) for b in books.values() if all(s in b for s in sides)), None)
    if fair is None:  # línea alternativa: el resto de casas en la línea principal cercana
        fair = _other_line(session, log_, start, sharp=False)
    return books.get(log_.bookmaker, {}).get(log_.side), fair and fair.get(log_.side)


def _set_clv(session: Session, log_, game: Game) -> None:
    log_.close_price, log_.close_prob = closing(session, log_, game.start_time.replace(tzinfo=UTC))
    if log_.close_prob:  # 16/12: sin probabilidad justa no hay CLV (la cuota a secas lleva el margen y lo inflaba)
        log_.clv = round(log_.price * log_.close_prob - 1, 4)


CLV_RETRY = timedelta(days=3)  # picks liquidados sin CLV: se reintenta unos días (por si mejora el cálculo del cierre)


def _grade(session: Session, log_, game: Game, now: datetime) -> bool:
    """Pone CLV, resultado y valor a un PickLog o ValueLog cuyo partido tiene marcador. False = esperar a las stats."""
    if log_.clv is None:
        _set_clv(session, log_, game)
    if log_.player_id is not None:
        stats = session.scalar(select(PlayerGameStats.stats).where(
            PlayerGameStats.player_id == log_.player_id, PlayerGameStats.game_id == game.id))  # fmt: skip
        if stats is None:
            box_loaded = session.scalar(select(PlayerGameStats.id).where(PlayerGameStats.game_id == game.id).limit(1))
            # con las stats del partido ya cargadas y él fuera, no jugó: nula ya; si faltan todas, esperar
            if not box_loaded and now - game.start_time.replace(tzinfo=UTC) < NO_STATS_VOID:
                return False  # las stats llegan con la sincronización de la mañana
            log_.result, log_.value = "void", None
        else:
            log_.value = stat_value(stats, log_.stat)
            won = hits([log_.value], log_.side, log_.line)[0]
            log_.result = "push" if log_.value == log_.line else "win" if won else "loss"
    else:
        log_.result, log_.value = outcome(log_.market, log_.side, log_.line, game.home_score, game.away_score)
    log_.settled_at = now
    return True


def settle(session: Session, now: datetime | None = None) -> list[PickLog]:
    """Liquida los picks pendientes cuyo partido ya tiene marcador. Devuelve los liquidados ahora."""
    now = now or datetime.now(UTC)
    done = []
    pending = session.execute(
        select(PickLog, Game).join(Game, Game.id == PickLog.game_id)
        .where(PickLog.result.is_(None), Game.home_score.is_not(None))
    ).all()  # fmt: skip
    for log_, game in pending:
        if not _grade(session, log_, game, now):
            continue
        log_.profit = round(log_.stake * (log_.price - 1), 2) if log_.result == "win" else (
            -log_.stake if log_.result == "loss" else 0.0)  # fmt: skip
        done.append(log_)
    retry = session.execute(
        select(PickLog, Game).join(Game, Game.id == PickLog.game_id)
        .where(PickLog.result.is_not(None), PickLog.clv.is_(None), PickLog.settled_at > _naive(now - CLV_RETRY))
    ).all()  # fmt: skip
    for log_, game in retry:
        _set_clv(session, log_, game)
    session.commit()
    return done


# mercados de value que se pueden liquidar con el marcador o las stats del jugador (no 2Up, córners ni tarjetas)
VALUE_TEAM_MARKETS = ("h2h", "totals", "spreads", "team_totals_home", "team_totals_away")


def log_value(session: Session, key: str, bet: dict, now: datetime) -> None:
    """Apunta un aviso de value enviado (sin commit) si su mercado se puede liquidar."""
    player = bet["player"]
    stats = FOOTBALL_PROP_STATS if bet["game"]["sport"] == "football" else PROP_STATS
    stat = player and stats.get(bet["market"])
    if (player and not stat) or (not player and bet["market"] not in VALUE_TEAM_MARKETS):
        return
    if session.get(Game, bet["game"]["id"]) is None or (player and session.get(Player, player["id"]) is None):
        return  # sin su partido o jugador en la base, el commit de alerts_sent fallaría con él
    session.add(ValueLog(
        key=key, sent_at=now, game_id=bet["game"]["id"], sport=bet["game"]["sport"], market=bet["market"],
        player_id=player and player["id"], stat=stat, side=bet["side"], line=bet["line"], bookmaker=bet["bookmaker"],
        price=bet["price"], prob=round(1 / bet["fair_price"], 4),
    ))  # fmt: skip


SHADOW = "shadow:"  # props de fútbol apuntadas sin enviar: se liquidan con el value pero no cuentan en su repaso


TEST = "prueba:"  # props de la NBA de listón amplio (picks.secret_nba), solo para probar reglas más adelante
PROJECTED = "proy:"  # las de la proyección del 22/12: score = proyección − probabilidad justa; prudent_ev = ventaja de precio


def log_shadow(session: Session, rows: list[dict], now: datetime, prefix: str = SHADOW) -> int:
    """Apunta (con commit) las props de `picks.shadow_football` (o de prueba, con `prefix`) que aún no estaban, con la
    cuota de la primera vez."""
    seen = set(session.scalars(select(ValueLog.key).where(ValueLog.key.like(f"{prefix}%"))))
    new = 0
    for a in rows:
        key = f"{prefix}{a['game']['id']}:{a['market']}:{a['player']['id']}:{a['line']}:{a['side']}"
        if key in seen:
            continue
        seen.add(key)
        session.add(ValueLog(
            key=key, sent_at=now, game_id=a["game"]["id"], sport=a["game"]["sport"], market=a["market"],
            player_id=a["player"]["id"], stat=a["stat"], side=a["side"], line=a["line"], bookmaker=a["bookmaker"],
            price=a["price"], prob=round(a["prob"], 4), score=a.get("score"), prudent_ev=a.get("prudent_ev"),
        ))  # fmt: skip
        new += 1
    session.commit()
    return new



# 13/12: errores de línea, en secreto. Una casa española con la línea de un prop de la NBA distinta a la de la mayoría:
# se apunta el lado que esa línea favorece, con la probabilidad justa del consenso trasladada a su línea. En la
# simulación (72 partidos) solo salió en positivo 3 h antes del partido y con la dispersión realista: se mide aquí
LINE = "linea:"
LINE_FROM, LINE_TO = timedelta(hours=2), timedelta(hours=5)  # partidos que empiezan dentro de 2 a 5 h
LINE_MAX_DIFF = 3  # más lejos ya no es la misma apuesta
LINE_PHI = 2.0  # varianza = 2 × media: la Poisson (varianza = media) se queda corta y ve valor en todas las alternativas


def normal_shift(p_over: float, from_line: float, to_line: float, phi: float = LINE_PHI) -> float:
    """P(más de to_line) a partir de P(más de from_line), con una normal de varianza phi × media."""
    def over(mu: float, line: float) -> float:
        return 1 - NormalDist(mu, (phi * mu) ** 0.5).cdf(line)

    lo, hi = 0.01, 200.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if over(mid, from_line) < p_over else (lo, mid)
    return over((lo + hi) / 2, to_line)


def line_errors(books: dict[str, dict[float, dict[str, float]]]) -> list[dict]:
    """books: {casa: {línea: {lado: cuota}}} de un prop. Lados que favorece la línea rara de cada casa española,
    el de más ventaja por casa: {bookmaker, line, side, price, prob, ev, consensus}."""
    mains = defaultdict(list)  # grupo de casas → (línea principal, prob. justa de más)
    for b, lines in books.items():
        both = {ln: s for ln, s in lines.items() if {"over", "under"} <= s.keys()}
        if both:
            ln = min(both, key=lambda x: abs(both[x]["over"] - both[x]["under"]))  # la más pareja
            mains[BOOK_GROUP.get(b, b)].append((ln, devig(both[ln])["over"]))
    out = []
    for b, lines in books.items():
        if b not in SPANISH_BOOKS:
            continue
        others = [v[0] for g, v in mains.items() if g != BOOK_GROUP.get(b, b)]
        if len(others) < 3:
            continue
        cons = sorted(x[0] for x in others)[len(others) // 2]
        at = [p for ln, p in others if ln == cons]
        if len(at) < 2:
            continue
        p_cons, best = sum(at) / len(at), None
        for ln, sides in lines.items():
            if ln == cons or abs(ln - cons) > LINE_MAX_DIFF:
                continue
            side = "over" if ln < cons else "under"
            if side not in sides:
                continue
            p_over = normal_shift(p_cons, cons, ln)
            prob = p_over if side == "over" else 1 - p_over
            e = {"bookmaker": b, "line": ln, "side": side, "price": sides[side], "prob": prob,
                 "ev": sides[side] * prob - 1, "consensus": cons}
            if e["ev"] >= 0 and (best is None or e["ev"] > best["ev"]):
                best = e
        if best:
            out.append(best)
    return out


def log_line_errors(session: Session, now: datetime) -> int:
    """Apunta (con commit) los errores de línea de la NBA de ahora, uno por prop y casa, con la cuota de la primera vez."""
    games = {g.id for g in session.scalars(select(Game).where(
        Game.sport == "nba", Game.start_time > _naive(now + LINE_FROM), Game.start_time <= _naive(now + LINE_TO)))}
    if not games:
        return 0
    rows = session.scalars(select(Odds).where(Odds.game_id.in_(games), Odds.player_id.is_not(None),
                                              Odds.market.in_(PROP_STATS), Odds.fetched_at > _naive(now - LINE_FROM))).all()
    last = {}
    for o in rows:
        k = (o.game_id, o.market, o.player_id, o.bookmaker)
        last[k] = max(last.get(k, o.fetched_at), o.fetched_at)
    props = defaultdict(lambda: defaultdict(lambda: defaultdict(dict)))
    for o in rows:
        if o.fetched_at == last[(o.game_id, o.market, o.player_id, o.bookmaker)]:
            props[(o.game_id, o.market, o.player_id)][o.bookmaker][o.line][o.side] = o.price
    seen = set(session.scalars(select(ValueLog.key).where(ValueLog.key.like(f"{LINE}%"))))
    new = 0
    for (game_id, market, player_id), books in props.items():
        for e in line_errors(books):
            key = f"{LINE}{game_id}:{market}:{player_id}:{e['bookmaker']}"
            if key in seen:
                continue
            seen.add(key)
            session.add(ValueLog(
                key=key, sent_at=now, game_id=game_id, sport="nba", market=market, player_id=player_id,
                stat=PROP_STATS[market], side=e["side"], line=e["line"], bookmaker=e["bookmaker"], price=e["price"],
                prob=round(e["prob"], 4), score=e["consensus"], prudent_ev=e["ev"],
            ))  # fmt: skip
            new += 1
    session.commit()
    return new

# 12/12: ¿es mejor enviar al momento, unas horas antes o justo antes? Los mismos picks de la NBA, en secreto, con la
# primera cuota que cumple la regla dentro de cada plazo; y lo mismo exigiendo buen precio frente a las demás casas
STUDY = "estudio:"
STUDY_WINDOWS = {"36h": timedelta(hours=36), "6h": timedelta(hours=6), "1h": timedelta(hours=1)}
STUDY_MIN_PRICE = 0.97  # cuota × probabilidad justa (1 = precio justo); en la simulación del 12/12, el mejor corte


def _study_log(key: str, a: dict, now: datetime, score: float, edge: float | None) -> ValueLog:
    return ValueLog(key=key, sent_at=now, game_id=a["game"]["id"], sport="nba", market=a["market"],
                    player_id=a["player"]["id"], stat=a["stat"], side=a["side"], line=a["line"], bookmaker=a["bookmaker"],
                    price=a["price"], prob=round(a["prob"], 4), score=score, prudent_ev=edge)  # fmt: skip


def log_versions(session: Session, rows: dict[str, list[dict]], now: datetime) -> int:
    """Apunta (con commit) el primer pick de cada jugador y partido en cada versión de `picks.versions`."""
    seen = set(session.scalars(select(ValueLog.key).where(ValueLog.key.like(f"{STUDY}%"))))
    new = 0
    for name, found in rows.items():
        for a in sorted(found, key=lambda r: -r["score"]):
            key = f"{STUDY}{name}:{a['game']['id']}:{a['player']['id']}"
            if key not in seen:
                seen.add(key)
                session.add(_study_log(key, a, now, a["score"], a["prudent_ev"]))
                new += 1
    session.commit()
    return new


def log_study(session: Session, rows: list[dict], now: datetime) -> int:
    """Apunta (con commit) el pick de cada jugador y partido en cada variante: plazo, y plazo + "precio".
    rows: `picks.study_nba`. En `prudent_ev` va la ventaja frente a la cuota justa del mercado en ese momento."""
    from bet321.picks import rank  # perezoso: ciclo

    seen = set(session.scalars(select(ValueLog.key).where(ValueLog.key.like(f"{STUDY}%"))))
    new = 0
    for a in sorted(rows, key=lambda r: -rank(r)):  # el mejor de cada jugador, primero
        left = datetime.fromisoformat(a["game"]["start_time"]) - now
        edge = a["price"] * a["market_prob"] - 1 if a["market_prob"] else None
        for window, limit in STUDY_WINDOWS.items():
            if left > limit:
                continue
            for variant in (window, f"{window}-precio"):
                key = f"{STUDY}{variant}:{a['game']['id']}:{a['player']['id']}"
                if key in seen or (variant != window and (edge is None or edge < STUDY_MIN_PRICE - 1)):
                    continue
                seen.add(key)
                session.add(_study_log(key, a, now, rank(a), edge))
                new += 1
    session.commit()
    return new


def study_record(session: Session) -> dict[str, dict]:
    """Balance de cada variante del estudio a 1 u fija. CLV solo con la probabilidad justa al cierre, para que todas se
    midan igual (`clv` usa la cuota a secas cuando no la hay, y esa no descuenta el margen)."""
    groups = defaultdict(list)
    for lg in session.scalars(select(ValueLog).where(ValueLog.key.like(f"{STUDY}%"), ValueLog.result.in_(("win", "loss")))):
        groups[lg.key.split(":")[1]].append(lg)
    out = {}
    for variant, logs in sorted(groups.items()):
        won, units = sum(lg.result == "win" for lg in logs), sum(units_profit(lg) for lg in logs)
        clvs = [lg.price * lg.close_prob - 1 for lg in logs if lg.close_prob]
        out[variant] = {"won": won, "lost": len(logs) - won, "units": round(units, 2), "roi": units / len(logs),
                        "clv": _mean(clvs), "clv_n": len(clvs)}  # fmt: skip
    return out


LINEUP_FROM = timedelta(minutes=90)  # las alineaciones salen ~1 h antes: antes no se pregunta a ESPN


def shadow_lineups(session: Session, now: datetime, fetch=None) -> int:
    """Pone titular/suplente/fuera a las props en la sombra de partidos a punto de empezar. Devuelve cuántas."""
    from bet321.collectors.espn_football import game_lineup  # perezoso: el colector importa mucho

    fetch = fetch or game_lineup
    pending = session.execute(
        select(ValueLog, Game).join(Game, Game.id == ValueLog.game_id)
        .where(ValueLog.key.like(f"{SHADOW}%"), ValueLog.lineup.is_(None),
               Game.start_time > _naive(now), Game.start_time <= _naive(now + LINEUP_FROM))
    ).all()  # fmt: skip
    lineups, done = {}, 0
    for log_, game in pending:
        if game.id not in lineups:
            lineups[game.id] = fetch(session, game)
        if lineups[game.id] is not None:
            log_.lineup = lineups[game.id].get(log_.player_id, "out")
            done += 1
    session.commit()
    choose_shadow(session)
    return done


# el usuario (09/12): 10 u por jornada y reserva hasta 20 u para los muy buenos (en la NBA la reserva está quitada)
SHADOW_UNITS, SHADOW_STRONG_UNITS = 10.0, 20.0


def choose_shadow(session: Session) -> int:
    """Picks secretos de fútbol: de las props con alineación, solo titulares, uno por jugador y partido, de mejor a
    peor nota, a 1 u hasta su propio tope por jornada, aparte de la NBA. Devuelve cuántos se eligen ahora."""
    from bet321.notify.alerts import STRONG_EV, matchday  # perezoso: ciclo

    shadow = ValueLog.key.like(f"{SHADOW}%")
    used, taken = defaultdict(float), set()
    for start, game_id, player_id in session.execute(select(Game.start_time, ValueLog.game_id, ValueLog.player_id)
                                                     .join(Game, Game.id == ValueLog.game_id)
                                                     .where(shadow, ValueLog.chosen.is_(True))):  # fmt: skip
        used[matchday(start)] += 1
        taken.add((game_id, player_id))
    rows = session.execute(select(ValueLog, Game.start_time).join(Game, Game.id == ValueLog.game_id)
                           .where(shadow, ValueLog.lineup.is_not(None), ValueLog.chosen.is_(None))).all()  # fmt: skip
    new = 0
    for log_, start in sorted(rows, key=lambda r: (r[1], -(r[0].score or 0))):
        day = matchday(start)
        cap = SHADOW_STRONG_UNITS if (log_.prudent_ev or 0) >= STRONG_EV else SHADOW_UNITS
        log_.chosen = (log_.lineup == "starter" and (log_.game_id, log_.player_id) not in taken
                       and used[day] + ValueLog.units <= cap)  # fmt: skip
        if log_.chosen:
            used[day] += ValueLog.units
            taken.add((log_.game_id, log_.player_id))
            new += 1
    _choose_top(session)
    session.commit()
    return new


def _choose_top(session: Session) -> None:
    """Pick nº1 de fútbol de cada jornada: el elegido de mejor nota (solo por nota, sin mirar resultados; así también
    sirve para las jornadas de antes del 10/12).

    shortcut: como la ⭐ de la NBA, se fija con la primera tanda de alineaciones de la jornada; si un partido de más
    tarde trae uno mejor, no lo cambia (el nº1 tiene que saberse antes de su partido para poder venderlo).
    """
    from bet321.notify.alerts import matchday  # perezoso: ciclo

    rows = session.execute(select(ValueLog, Game.start_time).join(Game, Game.id == ValueLog.game_id)
                           .where(ValueLog.key.like(f"{SHADOW}%"), ValueLog.chosen.is_(True))).all()  # fmt: skip
    done = {matchday(start) for log_, start in rows if log_.top}
    best = {}
    for log_, start in rows:
        day = matchday(start)
        if day not in done and (day not in best or (log_.score or 0) > (best[day].score or 0)):
            best[day] = log_
    for log_ in best.values():
        log_.top = True


def top_record(session: Session) -> dict[str, dict]:
    """Balance del pick nº1 de cada jornada a 1 u fija: NBA = la ⭐ (clave star-of:<id> desde el 07/12), fútbol = el
    nº1 de los picks secretos (ValueLog.top desde el 10/12)."""
    star_ids = [int(k.split(":")[1]) for k in session.scalars(select(AlertSent.key).where(AlertSent.key.like("star-of:%")))]
    groups = {
        "nba": list(session.scalars(select(PickLog).where(PickLog.id.in_(star_ids), PickLog.result.is_not(None)))),
        "football": list(session.scalars(select(ValueLog).where(ValueLog.top.is_(True), ValueLog.result.is_not(None)))),
    }
    out = {}
    for sport, logs in groups.items():
        decided = [lg for lg in logs if lg.result in ("win", "loss")]
        won = sum(lg.result == "win" for lg in decided)
        units = sum(lg.price - 1 if lg.result == "win" else -1.0 if lg.result == "loss" else 0.0 for lg in logs)
        clvs = [lg.clv for lg in logs if lg.clv is not None]
        out[sport] = {"n": len(logs), "won": won, "lost": len(decided) - won, "units": round(units, 2),
                      "roi": units / len(decided) if decided else None, "clv": _mean(clvs)}
    return out


def settle_values(session: Session, now: datetime | None = None) -> list[ValueLog]:
    """Liquida los avisos de value pendientes cuyo partido ya tiene marcador."""
    now = now or datetime.now(UTC)
    done = []
    pending = session.execute(
        select(ValueLog, Game).join(Game, Game.id == ValueLog.game_id)
        .where(ValueLog.result.is_(None), Game.home_score.is_not(None))
    ).all()  # fmt: skip
    for log_, game in pending:
        if _grade(session, log_, game, now):
            done.append(log_)
    session.commit()
    return done


def value_record(session: Session) -> dict:
    """Balance de los avisos de value liquidados, a 1 u fija: avisos, acierto, unidades, ROI y CLV."""
    logs = list(session.scalars(select(ValueLog).where(ValueLog.result.is_not(None), ValueLog.key.like("value:%"))))
    decided = [lg for lg in logs if lg.result in ("win", "loss")]
    won = sum(lg.result == "win" for lg in decided)
    units = sum(units_profit(lg) for lg in logs)
    clvs = [lg.clv for lg in logs if lg.clv is not None]
    return {"n": len(logs), "won": won, "lost": len(decided) - won, "units": round(units, 2),
            "roi": units / len(decided) if decided else None, "clv": _mean(clvs), "clv_n": len(clvs),
            "beat": sum(c > 0 for c in clvs)}


def summary(session: Session, since: datetime | None = None, user: str | None = None) -> dict:
    """Balance de los picks liquidados (desde `since`, o todos).

    Con `user`: solo los que esa persona apostó, con sus euros (si los lleva) y sus unidades. Sin `user`: todos los
    picks (el sistema), en unidades. ROI en euros si la persona lleva euros; si no, en unidades.
    """
    if user:
        query = _bets(session, user).where(PickLog.result.is_not(None))
        if since is not None:
            query = query.where(PickLog.settled_at >= _naive(since))
        pairs = list(session.execute(query))
        logs = [lg for _, lg in pairs]
        euros = BETTORS[user]["bank"] is not None
        profit_eur = sum(euros_profit(b, lg) for b, lg in pairs) if euros else None
        staked_eur = sum(b.stake or 0 for b, lg in pairs if lg.result in ("win", "loss"))
        pending = session.scalar(select(func.count()).select_from(PickBet).join(PickLog, PickLog.id == PickBet.pick_id)
                                 .where(PickBet.user_id == user, PickLog.result.is_(None)))  # fmt: skip
    else:
        query = select(PickLog).where(PickLog.result.is_not(None))
        if since is not None:
            query = query.where(PickLog.settled_at >= _naive(since))
        logs, euros, profit_eur, staked_eur = list(session.scalars(query)), False, None, 0.0
        pending = session.scalar(select(func.count()).where(PickLog.result.is_(None)))
    decided = [lg for lg in logs if lg.result in ("win", "loss")]
    units = sum(units_profit(lg) for lg in logs)
    staked_u = sum(lg.units for lg in decided)
    clvs = [lg.clv for lg in logs if lg.clv is not None]
    roi = (profit_eur / staked_eur if staked_eur else 0.0) if euros else (units / staked_u if staked_u else 0.0)
    return {
        "user": user, "name": BETTORS[user]["name"] if user else None, "euros": euros,
        "picks": len(logs), "won": sum(lg.result == "win" for lg in decided), "lost": sum(lg.result == "loss" for lg in decided),
        "expected": sum(lg.prob for lg in decided), "profit": profit_eur, "units": units, "roi": roi,
        "bank": bank(session, user) if user else None, "start": BETTORS[user]["bank"] if user else None, "unit": unit(session, datetime.now(UTC), user) if user else None,
        "settled_total": session.scalar(select(func.count()).where(PickLog.result.is_not(None))), "pending": pending,
        "clv": sum(clvs) / len(clvs) if clvs else None, "clv_n": len(clvs), "clv_beat": sum(c > 0 for c in clvs),
    }  # fmt: skip


def units_profit(lg: PickLog) -> float:
    """Ganancia en unidades (lo que publica un tipster): +u·(cuota−1) si gana, −u si pierde, 0 si nulo o devuelto."""
    if lg.result == "win":
        return lg.units * (lg.price - 1)
    return -lg.units if lg.result == "loss" else 0.0


GAME_LENGTH = {"nba": timedelta(hours=2, minutes=30), "football": timedelta(hours=1, minutes=55)}  # inicio -> final, aprox.


def end_day(sport: str, start: datetime):
    """Día (hora de Madrid) en que acaba el partido: un NBA de las 22:00 cuenta para el día siguiente."""
    return (start.replace(tzinfo=UTC) + GAME_LENGTH.get(sport, timedelta(hours=2))).astimezone(MADRID).date()


def record(session: Session, since: datetime | None = None) -> dict:
    """Historial de la herramienta con TODOS los picks (apostados o no), en unidades.

    acierto, cuota media y el acierto necesario para no perder con ella, ROI en unidades, % de picks que
    batieron al cierre (CLV) y unidades por día (hora de Madrid) para el calendario.
    """
    query = select(PickLog, Game.start_time).join(Game, Game.id == PickLog.game_id).where(PickLog.result.is_not(None))
    if since is not None:
        query = query.where(PickLog.settled_at >= _naive(since))
    rows = session.execute(query).all()
    logs = [lg for lg, _ in rows]
    decided = [lg for lg in logs if lg.result in ("win", "loss")]
    won = sum(lg.result == "win" for lg in decided)
    staked = sum(lg.units for lg in decided)
    profit = sum(units_profit(lg) for lg in logs)
    avg_price = sum(lg.price for lg in decided) / len(decided) if decided else None
    clvs = [lg.clv for lg in logs if lg.clv is not None]
    days: dict = {}
    for lg, start in rows:
        day = end_day(lg.sport, start)
        days[day] = days.get(day, 0.0) + units_profit(lg)
    return {
        "picks": len(logs), "won": won, "lost": len(decided) - won, "hit": won / len(decided) if decided else None,
        "avg_price": avg_price, "breakeven": 1 / avg_price if avg_price else None, "units": profit,
        "roi": profit / staked if staked else None, "clv_beat": sum(c > 0 for c in clvs) / len(clvs) if clvs else None,
        "days": days,
    }  # fmt: skip


if __name__ == "__main__":
    # Corregir la cuota real de una apuesta: uv run python -m bet321.tracking "Sengun" 1.85 [--persona nombre]
    import argparse

    from bet321.db import SessionLocal

    parser = argparse.ArgumentParser()
    parser.add_argument("texto", help="parte del título del pick (jugador o partido)")
    parser.add_argument("cuota", type=float)
    parser.add_argument("--persona", help="nombre en GIPSY_BETTORS (por defecto, el dueño)")
    args = parser.parse_args()
    who = next((u for u, b in BETTORS.items() if b["name"] == args.persona), None) if args.persona else OWNER
    if who is None:
        parser.error(f"no hay ninguna persona llamada {args.persona}")
    with SessionLocal() as s:
        found = fix_price(s, args.texto, args.cuota, who)
    print("Corregida:" if len(found) == 1 else "Ninguna coincide." if not found else "Varias coinciden, afina el texto:")
    print("\n".join(found))


ALERT_CLV, ALERT_LAST = -0.02, 30  # aviso en #estado si el CLV medio de los últimos 30 picks baja del −2 %


def _health_row(name: str, logs: list[PickLog]) -> dict:
    clvs = [lg.clv for lg in logs if lg.clv is not None]
    return {"name": name, "picks": len(logs), "clv_n": len(clvs), "clv": _mean(clvs), "beat": sum(c > 0 for c in clvs),
            "units": round(sum(units_profit(lg) for lg in logs), 2)}


def health(session: Session) -> dict:
    """CLV y unidades de los picks liquidados: total, últimos 30 con CLV, por casa, por mercado y por unidades."""
    logs = list(session.scalars(select(PickLog).where(PickLog.result.is_not(None)).order_by(PickLog.sent_at)))
    last = [lg for lg in logs if lg.clv is not None][-ALERT_LAST:]

    def by(key) -> list[dict]:
        groups = defaultdict(list)
        for lg in logs:
            groups[key(lg)].append(lg)
        return sorted((_health_row(k, v) for k, v in groups.items()), key=lambda r: -r["picks"])

    recent = _health_row("Últimos 30", last)
    return {"total": _health_row("Total", logs), "last30": recent,
            "alert": len(last) >= ALERT_LAST and recent["clv"] < ALERT_CLV,
            "by_book": by(lambda lg: lg.bookmaker),
            "by_market": by(lambda lg: PROPS.get(lg.market) or MARKETS.get(lg.market, lg.market)),
            "by_units": by(lambda lg: f"{lg.units:g} u".replace(".", ","))}  # fmt: skip

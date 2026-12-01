import itertools
import logging
from datetime import UTC, datetime, time, timedelta
from zoneinfo import ZoneInfo

from apscheduler.schedulers.background import BackgroundScheduler
from sqlalchemy import select

from bet321 import power
from bet321.collectors import espn, espn_football, odds, oddspapi, rss
from bet321.collectors.nba import sync_current
from bet321.db import SessionLocal
from bet321.models import Game, Injury
from bet321.notify.alerts import check_placed, safe_send_alerts, send_balance, send_summary, settle_and_report

log = logging.getLogger(__name__)

MADRID = ZoneInfo("Europe/Madrid")
NBA = "basketball_nba"
LEAGUE_SPORTS = {"nba": NBA} | {league: key for key, league in odds.FOOTBALL_LEAGUES.items()}
# 1 petición por casa trae todos los partidos próximos: 2 por franja ≈ 210 de 250 al mes.
# Bet365 (la que más usa el usuario) en todas; Betway y bwin se turnan la segunda.
ODDSPAPI_ALWAYS = "bet365.es"
ODDSPAPI_TURNS = itertools.cycle(["betway.es", "bwin.es"])
CLUSTER_GAP = timedelta(minutes=60)
LEAD = timedelta(minutes=45)  # antes del inicio: alineaciones y bajas ya publicadas


def merge_close(slots: list[tuple[datetime, set[str]]]) -> list[tuple[datetime, set[str]]]:
    """Ordena y quita franjas a 45 min o menos de la anterior; sus deportes pasan a la que queda."""
    kept = []
    for at, sports in sorted(slots, key=lambda slot: slot[0]):
        if kept and at - kept[-1][0] <= LEAD:
            kept[-1][1].update(sports)
        else:
            kept.append((at, set(sports)))
    return kept


def plan_slots(kickoffs: list[tuple[str, datetime]], day) -> list[tuple[datetime, set[str]]]:
    """Franjas de refresco del día (hora de Madrid) y los deportes que las provocan."""
    next_day = day + timedelta(days=1)
    noon, midnight = datetime.combine(day, time(12), MADRID), datetime.combine(next_day, time(0), MADRID)
    night = datetime.combine(next_day, time(0, 30), MADRID), datetime.combine(next_day, time(6), MADRID)
    slots = [(datetime.combine(day, time(10, 5), MADRID), set(odds.FEATURED))]
    first = None
    for start, sport in sorted((k.astimezone(MADRID), sport) for sport, k in kickoffs):
        if noon <= start < midnight:
            # el grupo se mide desde su primer partido: encadenar juntaría toda la tarde en una franja
            if first is None or start - first > CLUSTER_GAP:
                first = start
                slots.append((start - LEAD, set()))
            slots[-1][1].add(sport)
    if any(sport == NBA and night[0] <= k.astimezone(MADRID) <= night[1] for sport, k in kickoffs):
        slots.append((datetime.combine(next_day, time(0, 15), MADRID), {NBA}))
    return merge_close(slots)


def _winamax(full: bool) -> None:
    try:
        # import perezoso: el recolector de Winamax puede no existir todavía
        from bet321.collectors import winamax
    except ImportError:
        log.warning("bet321.collectors.winamax not available: skipping Winamax")
        return
    winamax.sync(full=full)


def _step(fn, *args) -> None:
    try:
        fn(*args)
    except Exception:  # cada fuente falla por su cuenta: las demás y las alertas siguen
        log.exception("Refresh step %s failed", fn.__name__)


@power.busy
def refresh_slot(sports: set[str]) -> None:
    _step(oddspapi.run_scheduled, [ODDSPAPI_ALWAYS, next(ODDSPAPI_TURNS)])
    for sport in sorted(sports):
        _step(odds.run_scheduled, sport)
    _step(_winamax, True)
    _step(espn.sync_injuries)  # las bajas, antes de los avisos de la actualización
    news()


SERIOUS = ("Out", "Doubtful")
WINAMAX_AFTER_INJURY = timedelta(minutes=30)  # como mucho una lectura extra de Winamax cada 30 min
_last_injury_winamax: datetime | None = None


def news() -> None:
    # RSS gratis: cada 30 min mientras el PC está encendido
    _step(rss.sync_news)
    _step(safe_send_alerts)


def _serious_injuries() -> set[tuple[int, str]]:
    with SessionLocal() as s:
        return set(s.execute(select(Injury.player_id, Injury.status).where(Injury.status.in_(SERIOUS))).all())


def injuries() -> None:
    """Parte de lesiones de ESPN (gratis): cada 5 min por la tarde y la noche, cuando salen las bajas.

    Las bajas no se publican en Discord: las usan los picks ("sin compañero"). Con una baja nueva se relee
    Winamax enseguida (como mucho cada 30 min) y se buscan picks con las cuotas que aún no se han movido.
    """
    global _last_injury_winamax
    before = _serious_injuries()
    _step(espn.sync_injuries)
    new = _serious_injuries() - before
    now = datetime.now(MADRID)
    if new and (_last_injury_winamax is None or now - _last_injury_winamax >= WINAMAX_AFTER_INJURY):
        _last_injury_winamax = now
        _step(_winamax, True)
        _step(safe_send_alerts)


def plan_today(scheduler) -> list[tuple[datetime, set[str]]]:
    """Registra como jobs de una vez las franjas que quedan hoy, sustituyendo las de un plan anterior."""
    now = datetime.now(MADRID)
    day = (now - timedelta(hours=10, minutes=2)).date()  # antes de las 10:02 sigue el plan de ayer (su franja de las 00:15)
    start = datetime.combine(day, time(12), MADRID)
    with SessionLocal() as s:
        games = s.execute(select(Game.league, Game.start_time).where(
            Game.start_time.between(start.astimezone(UTC), (start + timedelta(hours=18)).astimezone(UTC))
        ))  # fmt: skip
        kickoffs = [(LEAGUE_SPORTS[league], t if t.tzinfo else t.replace(tzinfo=UTC)) for league, t in games if league in LEAGUE_SPORTS]
    slots = [(at, sports) for at, sports in plan_slots(kickoffs, day) if at > now]
    for job in scheduler.get_jobs():
        if job.id.startswith("slot-"):
            job.remove()
    for at, sports in slots:
        scheduler.add_job(refresh_slot, "date", run_date=at, args=[sports], id=f"slot-{at:%Y%m%d-%H%M}")
    log.info("Planned refresh slots: %s", [(f"{at:%d %H:%M}", sorted(sports)) for at, sports in slots])
    return slots


def start_scheduler() -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="Europe/Madrid")
    # 10:00 en España: los partidos de la noche americana ya han terminado.
    # APScheduler registra en el log las excepciones del job sin propagarlas.
    scheduler.add_job(power.busy(sync_current), "cron", hour=10, minute=0)
    # fútbol: resultados de los últimos 3 días y calendario de los próximos 7 (antes de plan_today, a las 10:02)
    scheduler.add_job(power.busy(espn_football.sync_recent), "cron", hour=10, minute=0, second=30)
    # 10:02, con los partidos ya creados; next_run_time: también al arrancar, por si se reinicia a media jornada
    scheduler.add_job(power.busy(plan_today), "cron", hour=10, minute=2, args=[scheduler], next_run_time=datetime.now(MADRID))
    # Winamax solo dentro de refresh_slot: descargado suelto, sin referencias a la vez, MAX_SKEW lo
    # convierte en la cuota más nueva y deja fuera las demás casas hasta la siguiente franja
    # id "news-*": el PC no se despierta para ellas (ver power.NOT_WAKING)
    scheduler.add_job(power.busy(news), "cron", hour="0-1,9-23", minute="*/30", id="news-30")
    # los ids "news-…" no despiertan el PC ni impiden que hiberne (power.NOT_WAKING)
    scheduler.add_job(power.busy(injuries), "cron", hour="17-23,0-1", minute="*/5", id="news-injuries-5")
    scheduler.add_job(power.busy(injuries), "cron", hour="9-16", minute="*/15", id="news-injuries-15")
    # reacciones ✅ de los picks (apostados): con la misma frecuencia, sin despertar el PC
    scheduler.add_job(power.busy(check_placed), "cron", hour="17-23,0-1", minute="2-59/5", id="news-placed-5")
    scheduler.add_job(power.busy(check_placed), "cron", hour="9-16", minute="2-59/15", id="news-placed-15")
    # resultados de la noche (NBA y fútbol se sincronizan a las 10:00): liquidar picks antes del resumen
    scheduler.add_job(power.busy(settle_and_report), "cron", hour=10, minute=20)
    scheduler.add_job(power.busy(send_balance), "cron", day_of_week="mon", hour=10, minute=25)
    scheduler.add_job(power.busy(send_summary), "cron", hour=10, minute=30)
    if power.enabled():  # encendido de 9:55 (BIOS) a 1:30, después de la franja NBA de las 00:15
        scheduler.add_job(power.night_shutdown, "cron", hour=1, minute=30, id="news-night-shutdown")
    scheduler.start()
    return scheduler

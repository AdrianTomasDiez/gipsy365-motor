"""Gipsy365 en la nube: una pasada que el Worker de Cloudflare lanza cada 2 min (antes 5; 16/12), las 24 horas.

Uso: python -m bet321.cloud tick
En cada pasada:
- la primera después de las 5:00 (hora de Madrid): resultados y calendario (ESPN), liquidar, cierres del historial
  (semana y mes) y limpieza del foro de fútbol;
- el resumen de cada jornada en #historial en cuanto acaba (1 h después de su último partido);
- en cuanto debería haber acabado el partido de algún pick pendiente: sus resultados (ESPN) y liquidar;
- si un grupo de partidos empieza en la próxima hora: actualización completa de cuotas (OddsPapi, The Odds API,
  Winamax) y bajas;
- si no: Winamax, LeoVegas, Paf, Kirolbet, DAZN Bet y bajas, que son gratis, para ver antes los cambios de cuota;
- siempre: confirmar con OddsPapi los picks de sus casas si su descarga es vieja, retirar (tachar) los picks que han perdido valor, picks nuevos, las ✅ que guardó el Worker de Cloudflare y el panel de balance de cada persona.
Las marcas "cloud:..." en alerts_sent evitan repetir una tarea si GitHub lanza dos pasadas seguidas.
"""

import argparse
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, time, timedelta

from sqlalchemy import delete, func, select, update

from bet321 import combos, picks, radar, tracking
from bet321 import scheduler as sch
from bet321.collectors import daznbet, espn, espn_football, espn_nba, kambi, kirolbet, winamax
from bet321.db import Base, SessionLocal, add_missing_columns, engine
from bet321.models import AlertSent, Game, Odds, PickBet, PickLog, ValueLog
from bet321.notify import alerts, bet_buttons, buffer, images, own_bets, tg_channel, tiktok, worker, x_answers, x_replies

log = logging.getLogger(__name__)

NBA_CLEAN = time(19, 0)  # el usuario: los hilos de la NBA de anoche se ven hasta las 19:00, antes de la jornada nueva
ROSTERS = time(18, 0)  # el usuario: mirar los traspasos cada día antes de la noche; también en MORNING
BEFORE = timedelta(hours=2)  # si hoy se juega por la tarde, esas dos cosas se hacen este rato antes del primer partido
MORNING = time(5, 0)  # hora de Madrid: el fútbol de ayer ya acabó; antes del primer resumen diario de la semana
AHEAD = timedelta(minutes=5)  # se actualiza en una pasada de los 5 min antes de la franja (una sola: cloud:slot)
LATE = timedelta(minutes=15)  # o en la primera después, si GitHub se retrasó
ODDSPAPI_TURNS = ["betway.es", "bwin.es"]  # se turnan la segunda casa de OddsPapi (Bet365 va siempre)
# casas de prueba (solo referencia): 1 petición al día rotando para ver en cuál salen más picks antes de abrir cuenta
ODDSPAPI_TRIAL = ["888sport.es", "codere.es", "pokerstars.es"]
# prueba del usuario (07-09/12): sin Bet365, 2 casas por franja rotando entre estas 5 (mismo gasto)
ODDSPAPI_TEST = ["betway.es", "bwin.es", "888sport.es", "codere.es", "pokerstars.es"]
ODDSPAPI_TEST_UNTIL = datetime(2026, 12, 10).date()


def _oddspapi_books(day, slots: int, trial_done: bool) -> list[str]:
    """Casas de OddsPapi para una franja; slots = franjas ya hechas (para turnarlas)."""
    if day < ODDSPAPI_TEST_UNTIL:
        return [ODDSPAPI_TEST[(2 * slots + i) % len(ODDSPAPI_TEST)] for i in range(2)]
    books = ["bet365.es", ODDSPAPI_TURNS[slots % 2]]
    if not trial_done:
        books.append(ODDSPAPI_TRIAL[day.toordinal() % len(ODDSPAPI_TRIAL)])
    return books


# conexiones cortas: Neon corta una conexión que se queda abierta sin hacer nada mientras se sincroniza (1/12)
def _done(key: str) -> bool:
    with SessionLocal() as s:
        return s.scalar(select(AlertSent.id).where(AlertSent.key == key)) is not None


def _is_time(madrid: datetime, at: time) -> bool:
    with SessionLocal() as s:
        return x_replies.is_time(s, madrid, at, BEFORE)


def _mark(key: str) -> None:
    if _done(key):  # la clave es única: apuntarla dos veces tumbaba la pasada (08/12)
        return
    with SessionLocal() as s:
        alerts._store(s, "CLOUD", [key])


def _slots(now: datetime) -> list[tuple[datetime, set[str]]]:
    """Franjas de actualización del día, igual que las planificaba el PC (scheduler.plan_slots)."""
    madrid = now.astimezone(sch.MADRID)
    day = (madrid - timedelta(hours=10, minutes=2)).date()  # antes de las 10:02 sigue la jornada de ayer
    start = datetime.combine(day, time(12), sch.MADRID)
    with SessionLocal() as s:
        games = s.execute(select(Game.league, Game.start_time).where(
            Game.start_time.between(start.astimezone(UTC).replace(tzinfo=None), (start + timedelta(hours=18)).astimezone(UTC).replace(tzinfo=None))
        ))  # fmt: skip
        kickoffs = [(sch.LEAGUE_SPORTS[lg], t.replace(tzinfo=UTC)) for lg, t in games if lg in sch.LEAGUE_SPORTS]
    return sch.plan_slots(kickoffs, day)


def _finished(now: datetime) -> set[str]:
    """Deportes con algún pick pendiente (publicado o secreto) cuyo partido ya debería haber acabado (de las últimas 48 h).
    Los secretos también: si no, los de los partidos que acaban después de la pasada de la mañana esperan un día."""
    rows = []
    with SessionLocal() as s:
        for model in (PickLog, ValueLog):
            rows += s.execute(select(model.sport, Game.start_time).join(Game, Game.id == model.game_id).where(
                model.result.is_(None), Game.start_time.between(tracking._naive(now - tracking.NO_STATS_VOID), tracking._naive(now))
            )).all()  # fmt: skip
    return {sp for sp, start in rows if start.replace(tzinfo=UTC) + tracking.GAME_LENGTH.get(sp, timedelta(hours=2)) <= now}


def settle_now(now: datetime) -> bool:
    """Resultados de hoy y ayer (ESPN) solo de los deportes con partidos acabados, y liquidar."""
    finished = _finished(now) | combos.pending_sports(now)
    today = now.date()
    if "nba" in finished:
        sch._step(espn_nba.sync_recent, 1, 0)
    if "football" in finished:
        sch._step(espn_football.sync_range, today - timedelta(days=1), today)
    if finished:
        sch._step(alerts.settle_and_report)
    return bool(finished)


KEEP_ODDS = timedelta(days=3)  # el CLV y las retiradas solo miran cuotas de antes del partido; las viejas sobran
# 07/12: de cada cuota se guardan para siempre dos fotos, la de 3 h antes del partido y la de cierre, para repetir la
# simulación de picks con más semanas (antes se borraba todo y solo había 7 días de copias)
ARCHIVE_LEAD = timedelta(hours=3)
PRUNE_WINDOW = timedelta(days=7)  # solo se repasan los partidos de esta franja: los más viejos ya están limpios


def _archived(rows: list, start: datetime) -> set[int]:
    """Ids de las filas que se guardan: por cuota (mercado, jugador, línea, lado, casa), la última antes del inicio y
    la que valía 3 h antes. rows: (id, mercado, jugador, línea, lado, casa, descargada).
    `descargada` es la última vez que se vio ese precio (se mueve mientras no cambia), así que a las 3 h valía la primera
    fila de esa hora en adelante; si no hay, la última anterior."""
    keep, lead = {}, start - ARCHIVE_LEAD
    for id_, *key, at in sorted(rows, key=lambda r: r[-1]):
        if at < start:
            before = keep.get((*key, "close"))  # (id, última vez que se vio) de la fila anterior de esta cuota
            keep[(*key, "close")] = (id_, at)
            if before is None or before[1] < lead:
                keep[(*key, "lead")] = (id_, at)
    return {id_ for id_, _ in keep.values()}


def prune_odds(now: datetime) -> int:
    """Limpia las cuotas de partidos que empezaron hace más de 3 días (la base es un archivo que se sube en cada
    pasada): solo quedan las dos fotos de `_archived`."""
    n = 0
    with SessionLocal() as s:
        old = s.execute(select(Game.id, Game.start_time).where(
            Game.start_time < tracking._naive(now - KEEP_ODDS),
            Game.start_time >= tracking._naive(now - KEEP_ODDS - PRUNE_WINDOW))).all()  # fmt: skip
        for game_id, start in old:
            rows = s.execute(select(Odds.id, Odds.market, Odds.player_id, Odds.line, Odds.side, Odds.bookmaker,
                                    Odds.fetched_at).where(Odds.game_id == game_id)).all()  # fmt: skip
            keep = _archived(rows, start)
            gone = [r[0] for r in rows if r[0] not in keep]
            for i in range(0, len(gone), 500):  # SQLite limita las variables por consulta
                n += s.execute(delete(Odds).where(Odds.id.in_(gone[i:i + 500]))).rowcount
        # marcas que solo sirven un rato y son cientos al día; el resto de "cloud:" se cuenta o se consulta después
        s.execute(delete(AlertSent).where(AlertSent.key.like("cloud:books:%") | AlertSent.key.like("cloud:news:%"),
                                          AlertSent.sent_at < tracking._naive(now - KEEP_ODDS)))  # fmt: skip
        s.commit()
    if engine.dialect.name == "sqlite" and n:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as c:
            c.exec_driver_sql("VACUUM")  # que el archivo encoja de verdad
    return n


def report_status() -> bool:
    """Pasa al Worker las peticiones de OddsPAPI del mes para su panel de estado (GET /account no gasta cuota)."""
    from bet321.collectors import oddspapi

    try:
        used, limit = oddspapi.account()
    except Exception:  # sin el dato, el panel sigue enseñando la pasada
        log.exception("OddsPapi account failed")
        return False
    return worker.status({"used": used, "limit": limit})


def morning(now: datetime) -> None:
    sch._step(espn_nba.sync_recent)
    sch._step(espn_nba.sync_rosters)
    sch._step(espn_football.sync_recent)
    sch._step(alerts.settle_and_report)
    sch._step(alerts.close_history, now)  # antes que los diarios: el cierre se queda arriba del canal
    sch._step(prune_odds, now)


CLOSE_BEFORE = timedelta(minutes=15)  # pasada cada 5 min: la petición sale entre 15 y 10 min antes del partido


def closing_lines(now: datetime) -> int:
    """Cierre con Pinnacle para el CLV: antes de cada partido NBA con pick, sus props (solo los mercados de esos
    picks: 1 crédito de The Odds API por mercado). Sin ella el CLV de las props sale del resto de casas. Respeta el
    ritmo de créditos del mes (pace_ok). Devuelve cuántos partidos ha pedido."""
    if not os.environ.get("ODDS_API_KEY"):
        return 0
    with SessionLocal() as s:
        rows = s.execute(select(Game.id, PickLog.market).join(PickLog, PickLog.game_id == Game.id).where(
            Game.sport == "nba", PickLog.market.like("player_%"), PickLog.result.is_(None),
            Game.start_time > tracking._naive(now), Game.start_time <= tracking._naive(now + CLOSE_BEFORE),
        )).all()  # fmt: skip
        linked = {g.id for g in s.scalars(select(Game).where(Game.id.in_({g for g, _ in rows}))) if (g.external_ids or {}).get("oddsapi")}
    games = {}
    for game, market in rows:
        if game in linked and not _done(f"cloud:close:{game}"):
            games.setdefault(game, set()).add(market)
    done = 0
    for game, markets in sorted(games.items()):
        sch.odds._get("/sports")  # gratis: trae los créditos de ahora para pace_ok
        if not sch.odds.pace_ok(sch.odds.credits.get("used", 0), sch.odds.credits.get("remaining", 0), now):
            break
        _mark(f"cloud:close:{game}")  # antes de pedir: si falla, no se repite (cada intento gasta)
        sch.odds.fetch_event_props(game, manual=False, markets=",".join(sorted(markets)))
        done += 1
    return done


WEB_DAYS = timedelta(days=7)  # la web enseña y liquida las apuestas de los picks de la última semana


def web_pick_rows(session, now: datetime) -> list[dict]:
    """Picks enviados de los últimos días (y los pendientes) como los guarda el Worker para las cuentas de la web."""
    since = (now - WEB_DAYS).replace(tzinfo=None)
    rows = session.execute(select(PickLog, Game.start_time).join(Game, Game.id == PickLog.game_id)
                           .where((PickLog.sent_at >= since) | PickLog.result.is_(None))).all()  # fmt: skip
    ms = lambda d: d and int(d.replace(tzinfo=UTC).timestamp() * 1000)  # noqa: E731
    return [{"id": lg.id, "key": lg.key, "sport": lg.sport, "title": lg.bet or lg.title, "bookmaker": lg.bookmaker,
             "price": lg.price, "units": lg.units, "sent_at": ms(lg.sent_at), "kickoff": ms(start), "result": lg.result,
             "value": lg.value, "withdrawn": lg.withdrawn_at is not None} for lg, start in rows]  # fmt: skip


def discord_bets(session) -> dict:
    """Lo apostado en Discord (✅) por cada persona y su banca inicial: la web lo enseña a quien vincula su Discord."""
    bets = session.scalars(select(PickBet).where(PickBet.user_id.in_(tracking.BETTORS))).all()
    return {"bettors": {k: v.get("bank") for k, v in tracking.BETTORS.items()},
            "bets": [{"discord_id": b.user_id, "pick_id": b.pick_id, "price": b.price, "stake": b.stake} for b in bets]}


def sync_web_picks(now: datetime) -> None:
    with SessionLocal() as s:
        if worker.web_picks(web_pick_rows(s, now)):  # primero los picks: las apuestas de Discord los necesitan
            linked = worker.linked_bets()
            if linked:  # lo cambiado en la web por quien vinculó Discord pasa a su balance de Discord
                tracking.apply_web_bets(s, linked, now)
            worker.discord_bets(discord_bets(s))


# 12/12: entre estos dos commits el motor calculó mal la cuota mínima de los picks de jugador (la tachaba al salir)
BAD_MIN_FROM = datetime(2026, 12, 11, 21, 20, 51)  # UTC: commit 661337a, publicado con el motor 9ca1940
BAD_MIN_UNTIL = datetime(2026, 12, 12, 16, 43, 54)  # UTC: commit del arreglo, publicado con el motor 51f0097


def repair_min_prices(session) -> dict:
    """Una vez (12/12): picks de jugador enviados con la cuota mínima mal calculada.

    En esa franja `conservative_prob` ignoraba `prudent_prob`: la mínima salía por encima de la cuota de salida y la
    pasada tachaba el pick nada más nacer. Se recalcula la mínima de la regla de rachas (cuota / 1,10) y se quita el
    tachado; la pasada siguiente decide otra vez con la cuota de ahora (si de verdad bajó, se vuelve a tachar).
    """
    from bet321.picks import RULE_ROI  # perezoso: picks importa medio proyecto

    rows = session.scalars(select(PickLog).where(
        PickLog.player_id.is_not(None), PickLog.sent_at >= BAD_MIN_FROM.replace(tzinfo=None),
        PickLog.sent_at < BAD_MIN_UNTIL.replace(tzinfo=None),
        PickLog.withdrawn_at.is_not(None) | PickLog.result.is_(None),
    )).all()  # fmt: skip
    restored = 0
    for lg in rows:
        prob = (1 + RULE_ROI) / lg.price
        lg.prudent_prob, lg.min_price = round(prob, 4), round(1 / prob, 2)
        if lg.withdrawn_at is not None:
            lg.withdrawn_at = None
            restored += 1
    session.commit()
    return {"picks": len(rows), "restored": restored}


def sync_books(quick: bool) -> None:
    """Las casas que se leen de su web, gratis. Se bajan a la vez (24/12: una detrás de otra eran casi 3 min) y cada una
    a su ritmo de siempre; se guardan de una en una, que SQLite solo deja escribir a uno.
    quick: Winamax y Kambi (LeoVegas, Paf...), solo la NBA de las próximas 36 h, que es de donde salen los picks."""
    # DAZN Bet por el Worker, que desde el 17/12 corre junto a Madrid (antes daba 403 desde la nube).
    # Bet777 no: por el mismo puente su lista sale, pero cada partido da 403 desde la nube (desde el PC sí va; 17/12)
    with ThreadPoolExecutor() as pool:
        jobs = [(winamax, pool.submit(winamax.fetch, True, quick)), (kambi, pool.submit(kambi.fetch, quick)),
                (kirolbet, pool.submit(kirolbet.fetch)), (daznbet, pool.submit(daznbet.fetch))]  # fmt: skip

    def store(book, job) -> None:
        book.store(*job.result())

    for book, job in jobs:
        sch._step(store, book, job)


def tick(now: datetime | None = None) -> list[str]:
    """Una pasada. Devuelve lo que ha hecho (para el log de GitHub)."""
    now = now or datetime.now(UTC)
    madrid = now.astimezone(sch.MADRID)
    did = []
    sch._step(x_answers.send, now)  # lo primero, que corre prisa: respuestas a los tuits que el dueño manda por privado al bot
    key = f"cloud:morning:{madrid.date()}"
    if madrid.time() >= MORNING and not _done(key):
        morning(now)
        _mark(key)
        did.append("mañana")
    elif settle_now(now):
        did.append("liquidar")
    sch._step(alerts.post_daily_history, now)  # el resumen de cada jornada, en cuanto acaba
    if not _done(clean := f"cloud:forum-nba:{madrid.date()}") and _is_time(madrid, NBA_CLEAN):
        sch._step(alerts.clean_forum, now, "nba")
        _mark(clean)
    if not _done(rosters := f"cloud:rosters:{madrid.date()}") and _is_time(madrid, ROSTERS):
        sch._step(espn_nba.sync_rosters)
        _mark(rosters)
    due = [(at, sports) for at, sports in _slots(now) if now - LATE <= at < now + AHEAD
           and not _done(f"cloud:slot:{at.isoformat()}")]  # fmt: skip
    if due:
        sports = set().union(*(sp for _, sp in due))
        with SessionLocal() as s:
            slots = s.scalar(select(func.count()).select_from(AlertSent).where(AlertSent.key.like("cloud:slot:%")))
        trial_key = f"cloud:trial:{madrid.date()}"
        books = _oddspapi_books(madrid.date(), slots, _done(trial_key))
        if any(b in ODDSPAPI_TRIAL for b in books):
            _mark(trial_key)
        sch._step(sch.oddspapi.run_scheduled, books)
        for sport in sorted(sports):
            sch._step(sch.odds.run_scheduled, sport)
        for at, _ in due:
            _mark(f"cloud:slot:{at.isoformat()}")
        did.append(f"franja {', '.join(f'{at.astimezone(sch.MADRID):%H:%M}' for at, _ in due)}")
    sch._step(closing_lines, now)  # Pinnacle justo antes de cada partido NBA con pick (CLV)
    every = f"cloud:books:{madrid:%Y-%m-%d-%H}:{madrid.minute // 10}"  # todo, cada 10 min; entre medias, la NBA cercana
    sch._step(sync_books, bool(quick := _done(every)))
    if not quick:
        _mark(every)
    sch._step(alerts.books_report)  # 🚨 en #estado si una de estas casas se queda sin cuotas (y ✅ cuando vuelve)
    sch._step(espn.sync_injuries)
    if not _done(news := f"cloud:news:{madrid:%Y-%m-%d-%H}:{madrid.minute // 30}"):  # noticias RSS cada 30 min
        sch._step(sch.rss.sync_news)
        _mark(news)
    sch._step(alerts.withdraw_lost)  # antes de los picks nuevos: los retirados dejan hueco
    sch._step(alerts.restore_back)  # y los retirados que vuelven a valer se destachan
    sch._step(alerts.explain_rises)  # si la cuota de un pick sube: por qué y si sigue valiendo
    sch._step(alerts.update_values)  # avisos de value: si su cuota cambia, se dice encima
    sch._step(x_replies.send)  # 🚑 respuestas para X: una baja que beneficia a un pick que ya está en la web
    sch._step(x_replies.send_out)  # y si es baja alguien que ya tuiteamos, se dice en X citando el tuit
    sch._step(x_answers.send)  # otra vez, por si ha mandado un tuit mientras tanto
    sch._step(x_replies.send_guide)  # 📋 y la guía diaria para responder en X
    sch._step(alerts.safe_send_alerts)  # picks nuevos en cada pasada (los de Bet365, Betway o bwin, confirmados con OddsPapi)
    sch._step(buffer.publish, now)  # tuits con Buffer: resumen, picks y cómo acaban los de la tarde (sin BUFFER_API_KEY, nada)
    sch._step(buffer.week_report, now)  # los lunes, cómo fue la semana en X
    sch._step(tg_channel.publish, now)  # Telegram gratis: a las 10:00 los resultados de ayer y a las 14:00 el pick del día
    sch._step(tiktok.send, now)  # 🎬 y el vídeo del día para TikTok: lo hace otro workflow y lo publica el dueño
    sch._step(tiktok.warn_out, now)  # 🚑 si un vídeo sin publicar habla de alguien que al final no juega
    sch._step(tiktok.publish_timed, now)  # ⏰ el que el dueño haya pedido que salga solo a una hora
    sch._step(tiktok.clean, now)  # y fuera de su canal los publicados y los caducados
    sch._step(bet_buttons.post_buttons, now)  # botón ✏️ Mi apuesta en los picks nuevos
    sch._step(own_bets.post_button, now)  # botón ➕ Apuesta propia en cada canal de balance (una vez)
    sch._step(alerts.no_vip_notice)  # canal VIP de Telegram: avisa los días sin pick VIP
    sch._step(radar.send)  # lo que casi es pick: el Worker lo mira cada minuto
    sch._step(alerts.check_placed)  # ✅ en vivo y las que guardó el Worker con el PC apagado
    sch._step(own_bets.track, now)  # las subidas con captura: enlazar sus partidos y poner el resultado, antes de pasarlas
    sch._step(own_bets.apply, now)  # apuestas propias del Worker, antes del panel que las enseña
    sch._step(alerts.update_panels)  # el panel de balance de cada uno, con lo que tiene en juego
    sch._step(bet_buttons.apply_edits, now)  # euros y cuota del botón, antes de subirlos a la web
    sch._step(sync_web_picks, now)  # picks y resultados para las cuentas de la web
    sch._step(images.fill_football_photos)  # fotos de futbolistas para la web, 12 por pasada
    sch._step(combos.settle, now)  # combinadas publicadas: ✅/❌ y balance de las fun bets
    sch._step(alerts.clean_channels, now)  # fuera de los canales los avisos de partidos ya empezados y lo viejo
    sch._step(report_status)  # el panel de estado del Worker enseña las peticiones de OddsPAPI que quedan
    return did + ["Winamax", "LeoVegas y Paf", "bajas", "picks", "✅", "limpieza"]


def fix_clv_1612() -> None:
    """Una vez (marca en alerts_sent): fuera el CLV medido con la cuota a secas y, para los picks sin probabilidad
    justa, recalcularlo con las líneas cercanas (tracking._other_line). shortcut: borrar tras la primera pasada."""
    with SessionLocal() as s:
        if s.scalar(select(AlertSent.id).where(AlertSent.key == "cloud:fix-clv-1612")):
            return
        for table in (PickLog, ValueLog):
            s.execute(update(table).where(table.close_prob.is_(None), table.clv.is_not(None)).values(clv=None))
        for lg in s.scalars(select(PickLog).where(PickLog.result.is_not(None), PickLog.close_prob.is_(None))):
            tracking._set_clv(s, lg, s.get(Game, lg.game_id))
        s.add(AlertSent(key="cloud:fix-clv-1612", channel="cloud", sent_at=datetime.now(UTC)))
        s.commit()


WEB_EVERY = timedelta(minutes=5)  # 17/12 (antes 15): desde el 24/12 la sube otro trabajo, a la vez que la pasada siguiente


def web_due(now: datetime, path: str = "web_due") -> bool:
    """Si toca subir la web (cada WEB_EVERY), deja el archivo `path` para el trabajo "web" del workflow y lo apunta."""
    with SessionLocal() as s:
        last = s.scalar(select(func.max(AlertSent.sent_at)).where(AlertSent.key == "cloud:web"))
        if last is not None and tracking._naive(now) - last < WEB_EVERY - timedelta(minutes=1):  # 1 min de holgura
            return False
        s.execute(delete(AlertSent).where(AlertSent.key == "cloud:web"))
        s.add(AlertSent(key="cloud:web", channel="cloud", sent_at=tracking._naive(now)))
        s.commit()
    with open(path, "w") as f:
        f.write(now.isoformat())
    return True


UNVIP = ("pick:1602:423",)  # 14/12: Cedric Coward, mandado como VIP a mano (promote_vip); perdido


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s: %(message)s")
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["tick", "settle", "combo", "repair", "vip", "unvip"])  # settle: solo liquidar (madrugada); combo: publicar la combinada (env COMBO); repair: una vez, arreglar las mínimas del 12/12
    command = parser.parse_args().command
    Base.metadata.create_all(engine)
    add_missing_columns()
    fix_clv_1612()
    if command == "combo":
        print("Combinada:", combos.publish(os.environ.get("COMBO", "")))
    elif command == "settle":
        print("Liquidar:", "hecho" if settle_now(datetime.now(UTC)) else "ningún partido acabado")
    elif command == "vip":  # a mano: el mejor pick ya publicado de la jornada sale como VIP (alerts.promote_vip)
        print("VIP:", alerts.promote_vip())
    elif command == "unvip":  # 15/12: el VIP forzado a mano el 14/12 vuelve a ser un pick normal (no cuenta en el VIP)
        with SessionLocal() as s:
            done = s.execute(update(PickLog).where(PickLog.key.in_(UNVIP), PickLog.vip.is_(True)).values(vip=False)).rowcount
            s.commit()
            print("Quitar VIP:", done, "· mensajes de Telegram borrados:", sum(alerts.drop_telegram(s, k) for k in UNVIP))
    elif command == "repair":
        with SessionLocal() as s:
            print("Reparar mínimas:", repair_min_prices(s))
    else:
        picks.share_rows()
        print("Hecho:", ", ".join(tick()))
    if command != "combo":
        print("Web:", "toca subirla" if web_due(datetime.now(UTC)) else "aún no")

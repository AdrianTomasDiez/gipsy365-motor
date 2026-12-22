import argparse
import logging
import os
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import delete, func, select
from sqlalchemy.orm import aliased

from bet321.analysis.value import SPANISH_BOOKS
from bet321 import links
from bet321.collectors import moviodds
from bet321.db import Base, SessionLocal, engine
from bet321.models import AlertSent, Game, Injury, Odds, OwnBet, PickLog, Player, Team
from bet321.notify import card, discord, images, telegram, worker
from bet321.odds_api import (
    FOOTBALL_PROP_STATS,
    PROP_STATS,
    list_arbitrage,
    value_bets,
)
from bet321 import tracking
from bet321.picks import find_picks, rank, secret_nba, shadow_football, short_handed
from bet321.players_api import player_games

log = logging.getLogger(__name__)

VALUE_MIN_EV = 0.05  # 07/12: con +3 % ganaban ~0,30 € por 10 € y hacían ruido; se miden en value_log
ERROR_MIN_EV = 0.25  # por encima casi siempre es un fallo de datos: no sale (el canal de errores se borró el 03/12)
MIN_BOOKS = 5
MIN_PROB = 0.40  # perfil equilibrado: EV positivo no basta, la apuesta tiene que acertarse a menudo (cuota justa ≤ 2.50)
SUREBET_MIN_PROFIT = 0.25  # el usuario: solo las que de verdad compensan (10 € → +2,50 €), típicas de los superaumentos
MAX_PER_CHANNEL = 10
MADRID = ZoneInfo("Europe/Madrid")
CHANNELS = {"nba": "NBA_VALUE", "football": "FOOTBALL_VALUE"}
VALUE_ALERTS = False  # 13/12/2026: el usuario borró los canales de value (no los apostaba); True para volver a enviarlos
SUREBET_ALERTS = False  # 22/12/2026: el usuario borró #surebets y los canales de fútbol; True para volver a enviarlas
PICK_CHANNELS = {"nba": "PICKS_NBA"}  # un deporte que no está aquí no publica picks (ni VIP ni Telegram)
# tope de los picks por jornada (ver matchday) sumando NBA y fútbol, en unidades (1 u = 1 % de la banca): hasta el 10 %
# de la banca; por encima, hasta el 20 %, solo los muy buenos, para no dejar pasar uno así que salga por la tarde (01/12)
# 07/12: con 1 u fija, 10 u = 10 picks por jornada (los 10 mejores de la simulación ganaron +10,5 %). Sin la
# ampliación a 20 u: el "valor prudente" que la decidía no predecía nada
UNITS_PER_DAY, STRONG_UNITS_PER_DAY = 15.0, 15.0  # 15/12: de 10 a 15 (simulación: el tope de 10 dejaba fuera picks buenos)
STRONG_EV = 0.06  # valor prudente (tracking.conservative_prob) de un pick muy bueno
# 13/12/2026: con 82 picks decididos, los de menos de +5 % de EV del modelo iban 3-9 (−7 u) y se comían el resto
# (sobre todo la regla de rachas a cuota 1,50-1,67). Ningún pick sale por debajo
PICK_MIN_EV = 0.05
VIP_MIN_EV = 0.075  # mínimo de EV estadístico real para salir como Pick VIP de la jornada (14/12: de 8 % a 7,5 %, a petición del usuario)
VIP_MULTI_MIN_EV = 0.15  # si hay casi empate por encima de este EV, pueden entrar hasta 3 VIP
VIP_TIE_GAP = 0.015  # diferencia máxima de EV respecto al nº1 para entrar en el empate VIP
VIP_MAX_PER_SPORT = 3
# 13/12/2026: el VIP se decide 6 h antes del primer partido de la jornada (antes: el primer pick con +8 %, que casi
# siempre era del primer partido con cuotas). Hasta entonces los candidatos (+8 %) no se publican: como los picks se
# recalculan en cada pasada con la cuota de ese momento, al decidir se comparan todos con su cuota de ahora.
# Simulación con 16 jornadas: decidir pronto −2,1 u; 6 h antes +4,1 u (muestra pequeña: medirlo).
VIP_DECIDE_BEFORE = timedelta(hours=6)


def _key(kind: str, item: dict, *extra) -> str:
    player = item["player"] and item["player"]["id"]
    return ":".join(map(str, (kind, item["game"]["id"], item["market"], player, item["line"], *extra)))


def _kickoff(item: dict) -> int:
    """Cuándo empieza el partido del aviso: el mensaje del canal deja de servir en ese momento."""
    return int(datetime.fromisoformat(item["game"]["start_time"]).timestamp())


def candidates(session) -> dict[str, list[tuple[str, float, dict]]]:
    """Canal -> [(clave, EV o beneficio, embed)] de partidos no empezados, sin mirar duplicados ni límites."""
    out = defaultdict(list)
    session.info["markets"] = {}  # Neon gratis: 5 GB de descarga al mes; las cuotas se leen una vez (02/12)
    try:
        return _candidates(session, out)
    finally:
        session.info.pop("markets", None)


def _candidates(session, out: defaultdict) -> dict:
    for bet in value_bets(session, min_ev=VALUE_MIN_EV) if VALUE_ALERTS else []:  # solo partidos no empezados
        if bet["n_books"] < MIN_BOOKS or 1 / bet["fair_price"] < MIN_PROB:
            continue
        # nombre exacto: "Winamax (FR)" no se puede apostar desde España; un error de cuota ahí tampoco sirve
        if bet["bookmaker"] not in SPANISH_BOOKS:
            continue
        if bet["ev"] >= ERROR_MIN_EV:
            continue
        out[CHANNELS[bet["game"]["sport"]]].append((_key("value", bet, bet["side"], bet["bookmaker"]), bet["ev"], bet))
    for pick in find_picks(session):  # uno por jugador y partido: otra línea del mismo jugador no se repite
        if pick["game"]["sport"] not in PICK_CHANNELS or _vip_ev(pick) < PICK_MIN_EV:
            continue
        key = f"pick:{pick['game']['id']}:{pick['player']['id'] if pick['player'] else 'team'}"
        out[PICK_CHANNELS[pick["game"]["sport"]]].append((key, rank(pick), pick))
    for arb in list_arbitrage(session) if SUREBET_ALERTS else []:
        if arb["profit"] >= SUREBET_MIN_PROFIT and all(leg["bookmaker"] in SPANISH_BOOKS for leg in arb["legs"]):
            out["SUREBETS"].append((_key("surebet", arb), arb["profit"], arb))
    return out


def _with_freshness(session, item: dict) -> dict:
    book = item.get("bookmaker")
    if not book or "fetched_at" in item or session is None:
        return item
    cache = session.info.setdefault("book_fetched", {})
    if book not in cache:
        cache[book] = session.scalar(select(func.max(Odds.fetched_at)).where(Odds.bookmaker == book))
    return {**item, "fetched_at": cache[book]} if cache[book] else item


def _embed(channel: str, item: dict, session=None) -> dict:
    item = _with_freshness(session, item)
    if session is not None and channel in PICK_CHANNELS.values():
        item = {**item, "url": links.pick_url(session, item)}
    if channel == "SUREBETS":
        return discord.surebet_embed(item)
    if channel in PICK_CHANNELS.values():
        return discord.pick_embed(item)
    return discord.bet_embed(item)


def _image(session, channel: str, item: dict, vip: bool = False) -> bytes | None:
    """Tarjeta PNG para picks y value; en props lleva los últimos 10 partidos del jugador."""
    if channel in PICK_CHANNELS.values():
        try:
            return card.render_pick(item, **images.for_pick(session, item), vip=vip)
        except Exception:
            log.exception("Pick card render failed")
            return None
    if channel not in CHANNELS.values():
        return None
    try:
        games, stat = None, None
        if item["player"]:
            stat = (FOOTBALL_PROP_STATS if item["game"]["sport"] == "football" else PROP_STATS).get(item["market"])
            games = stat and player_games(session, item["player"]["id"], 10)["games"]
        return card.render_value(item, **images.for_bet(session, item), games=games, stat=stat)
    except Exception:  # sin imagen el aviso sigue valiendo
        log.exception("Card render failed")
        return None


def _webhook(channel: str) -> str | None:
    url = os.environ.get(f"DISCORD_WEBHOOK_{channel}")
    if not url:
        log.warning("DISCORD_WEBHOOK_%s not set: skipping channel", channel)
    return url


def matchday(start: datetime | str) -> date:
    """Jornada de un partido: su día en Madrid restando 8 h, para que la madrugada de la NBA (1:00-4:30)
    cuente como la noche anterior. Con el día del calendario, a las 0:00 salían 5 picks más para la misma noche."""
    start = datetime.fromisoformat(start) if isinstance(start, str) else start.replace(tzinfo=start.tzinfo or UTC)
    return (start.astimezone(MADRID) - timedelta(hours=8)).date()


def _units_by_matchday(session) -> defaultdict:
    """Unidades ya enviadas por jornada (todos los deportes). Un retirado solo cuenta si el dueño lo marcó con ✅:
    ese dinero ya está en juego; si no lo apostó, deja hueco para otro pick (08/12)."""
    used = defaultdict(float)
    rows = select(Game.start_time, PickLog.units).join(PickLog, PickLog.game_id == Game.id).where(
        PickLog.withdrawn_at.is_(None) | PickLog.placed.is_(True))
    for start, units in session.execute(rows):
        used[matchday(start)] += units
    return used


def _store(session, channel: str, keys: list[str]) -> None:
    """Apunta claves ya enviadas; las que ya estaban se saltan. 17/12: el 2.º VIP del día repetía "vip:nba:<día>", el
    error deshacía su registro tras enviarlo y la pasada siguiente lo mandó también al canal gratis."""
    now, keys = datetime.now(UTC), list(dict.fromkeys(keys))
    have = set(session.scalars(select(AlertSent.key).where(AlertSent.key.in_(keys)))) if keys else set()
    session.add_all(AlertSent(key=k, channel=channel, sent_at=now) for k in keys if k not in have)
    session.commit()


def _store_tg(session, key: str, sent: list[tuple[str, int]]) -> None:
    """Apunta los mensajes de Telegram de un pick ("tg:<clave>:<chat>:<id>") para poder borrarlos luego."""
    if sent:
        _store(session, "TELEGRAM", [f"tg:{key}:{chat}:{mid}" for chat, mid in sent])


def drop_telegram(session, key: str) -> int:
    """Borra de Telegram los mensajes apuntados de un pick (tarjeta VIP, aviso del canal gratis, resultado). Cuántos borró.
    Telegram solo deja borrar en las 48 h siguientes; los más viejos hay que quitarlos a mano."""
    dropped = 0
    for k in list(session.scalars(select(AlertSent.key).where(AlertSent.key.like(f"tg:{key}:%")))):
        chat, mid = k.removeprefix(f"tg:{key}:").rsplit(":", 1)
        if telegram.delete_message(chat, int(mid)):
            session.execute(delete(AlertSent).where(AlertSent.key == k))
            dropped += 1
    session.commit()
    return dropped


def _vip_ev(pick: dict) -> float:
    return pick["prob"] * pick["price"] - 1


def vip_ready(session, now: datetime | None = None):
    """(deporte, jornada) -> ¿ya se puede decidir su VIP? Sí desde VIP_DECIDE_BEFORE antes de su primer partido."""
    now = now or datetime.now(UTC)
    firsts: dict[tuple[str, date], datetime] = {}
    rows = session.execute(select(Game.sport, Game.start_time).where(
        Game.start_time > tracking._naive(now - timedelta(days=1)), Game.start_time < tracking._naive(now + timedelta(days=3))))
    for sport, start in rows:
        start = start.replace(tzinfo=UTC) if start.tzinfo is None else start
        k = (sport, matchday(start))
        firsts[k] = min(firsts.get(k, start), start)

    def ready(sport: str, day: date) -> bool:
        first = firsts.get((sport, day))
        return first is None or now >= first - VIP_DECIDE_BEFORE

    return ready


def select_vip(session, items: list[tuple[str, float, dict]], seen: set[str], ready=None) -> list[tuple[str, float, dict]]:
    """Elige 1 (o hasta 3 si hay casi empate muy bueno) picks VIP por deporte y jornada, ordenados por EV real.
    Con `ready` (ver vip_ready), solo las jornadas cuya hora de decidir ya llegó."""
    by_day = defaultdict(list)
    for key, score, pick in sorted(items, key=lambda i: (-_vip_ev(i[2]), -i[1])):
        by_day[(pick["game"]["sport"], matchday(pick["game"]["start_time"]))].append((key, score, pick))
    chosen = []
    for (sport, day), group in by_day.items():
        if f"vip:{sport}:{day}" in seen or (ready and not ready(sport, day)):
            continue
        best_ev = _vip_ev(group[0][2])
        if best_ev < VIP_MIN_EV:
            continue
        picked = [group[0]]
        if best_ev >= VIP_MULTI_MIN_EV:
            for item in group[1:]:
                ev = _vip_ev(item[2])
                if ev >= VIP_MULTI_MIN_EV and best_ev - ev <= VIP_TIE_GAP:
                    picked.append(item)
                if len(picked) >= VIP_MAX_PER_SPORT:
                    break
        chosen.extend(picked)
    return chosen


def vip_record(session, now: datetime | None = None) -> dict:
    """Cómo va el VIP este mes (hora de Madrid): aciertos, decididos, unidades y el último liquidado."""
    first = (now or datetime.now(UTC)).astimezone(MADRID).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    logs = list(session.scalars(select(PickLog).where(PickLog.vip.is_(True), PickLog.result.is_not(None),
                                                      PickLog.settled_at >= tracking._naive(first)).order_by(PickLog.settled_at)))
    decided = [lg for lg in logs if lg.result in ("win", "loss")]
    last = logs[-1] if logs else None
    return {"won": sum(lg.result == "win" for lg in decided), "decided": len(decided),
            "units": sum(tracking.units_profit(lg) for lg in logs), "last": last,
            "last_units": tracking.units_profit(last) if last else 0.0}


NO_VIP_LEAD = timedelta(hours=3)  # la NBA de las 02:00 avisa a las 23:00, no de madrugada


def no_vip_notice(now: datetime | None = None) -> int:
    """Canal VIP de Telegram: 3 h antes del primer partido con picks de la jornada, si ese deporte no tiene VIP, se
    avisa de que hoy no hay (una vez por jornada y deporte).

    shortcut: si después sale un VIP para un partido más tardío de la misma jornada, el aviso ya se mandó.
    """
    now = now or datetime.now(UTC)
    sent = 0
    with SessionLocal() as s:
        rows = s.execute(select(PickLog.sport, PickLog.game_id, PickLog.vip, Game.start_time).join(Game, Game.id == PickLog.game_id)
                         .where(Game.start_time > tracking._naive(now - timedelta(hours=12)),
                                Game.start_time < tracking._naive(now + timedelta(hours=36)))).all()  # fmt: skip
        days = defaultdict(list)
        for sport, game_id, vip, start in rows:
            days[(sport, matchday(start.replace(tzinfo=UTC)))].append((game_id, bool(vip), start.replace(tzinfo=UTC)))
        seen = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like("vip:%") | AlertSent.key.like("novip:%"))))
        for (sport, day), picks in days.items():
            first = min(start for _, _, start in picks)
            if not first - NO_VIP_LEAD <= now < first or any(vip for _, vip, _ in picks):
                continue
            if f"vip:{sport}:{day}" in seen or f"novip:{sport}:{day}" in seen:
                continue
            if telegram.send_no_vip(sport, len({g for g, _, _ in picks}), silent=discord.quiet()):
                _store(s, "VIP_PRIVATE", [f"novip:{sport}:{day}"])
                sent += 1
    return sent


def _send_vip(session, found_now: dict, seen: set[str], moved: set[str], used: dict, dry_run: bool, ready=None) -> set[str]:
    """Reserva y envía los picks VIP a Telegram VIP (tarjeta dorada), Telegram público (teaser) y #vip-privado en Discord."""
    vip_keys: set[str] = set()
    now = datetime.now(UTC)
    vip_url = _webhook("VIP_PRIVATE")
    for channel in PICK_CHANNELS.values():
        items = [i for i in found_now.get(channel, []) if i[0] not in seen and i[0] not in moved]
        for key, _, pick in select_vip(session, items, seen, ready):
            pick["units"] = tracking.pick_units(s := session, pick)
            day = matchday(pick["game"]["start_time"])
            strong = _vip_ev(pick) >= STRONG_EV
            if used[day] + pick["units"] > (STRONG_UNITS_PER_DAY if strong else UNITS_PER_DAY):
                continue
            vip_keys.add(key)
            used[day] += pick["units"]
            if dry_run:
                continue
            where = None
            if vip_url:
                item_url = {**pick, "url": links.pick_url(s, pick)}
                vip_png = _image(s, channel, pick, vip=True)
                where = discord.send_one(vip_url, discord.pick_embed(item_url) | {"title": f"★ VIP · {discord.bet_text(pick)}"}, vip_png, loud=True)
                if where:
                    discord.react(*where)
            else:
                vip_png = _image(s, channel, pick, vip=True)
            teaser_png = card.render_vip_teaser(pick)
            priv_ok, _, tg = telegram.send_vip_pick(pick, vip_png, teaser_png, vip_record(s), silent=discord.quiet())
            if where or priv_ok:
                tracking.log(s, key, pick, now, where, vip=True)
                _store(s, "VIP_PRIVATE", [key, f"vip:{pick['game']['sport']}:{day}"])
            _store_tg(s, key, tg)
    return vip_keys



def promote_vip(sport: str = "nba") -> str:
    """A mano (cloud.py vip): el mejor pick ya publicado de la jornada sin VIP, de un partido sin empezar, sale como VIP.
    14/12/2026: el mejor se quedó en 7,98 % con el mínimo en 8 % y el usuario pidió mandarlo igual."""
    with SessionLocal() as s:
        seen = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like("vip:%"))))
        sent = {lg.key: lg for lg in s.scalars(select(PickLog).where(
            PickLog.sport == sport, PickLog.result.is_(None), PickLog.withdrawn_at.is_(None), PickLog.vip.is_not(True)))}
        items = [(key, pick) for key, _, pick in candidates(s).get(PICK_CHANNELS[sport], []) if key in sent
                 and f"vip:{sport}:{matchday(pick['game']['start_time'])}" not in seen]  # fmt: skip
        if not items:
            return "ningún pick publicado sin VIP"
        key, pick = max(items, key=lambda i: _vip_ev(i[1]))
        lg, day = sent[key], matchday(pick["game"]["start_time"])
        pick["units"] = lg.units
        vip_png = _image(s, PICK_CHANNELS[sport], pick, vip=True)
        if vip_url := _webhook("VIP_PRIVATE"):
            item_url = {**pick, "url": links.pick_url(s, pick)}
            if where := discord.send_one(vip_url, discord.pick_embed(item_url) | {"title": f"★ VIP · {discord.bet_text(pick)}"}, vip_png, loud=True):
                discord.react(*where)
        priv_ok, pub_ok, tg = telegram.send_vip_pick(pick, vip_png, card.render_vip_teaser(pick), vip_record(s))
        _store_tg(s, key, tg)
        if not priv_ok:
            return f"{key}: Telegram VIP falló"
        lg.vip = True
        _store(s, "VIP_PRIVATE", [f"vip:{sport}:{day}"])
        return f"{key} ({discord.bet_text(pick)}, ventaja {_vip_ev(pick):+.1%}) enviado como VIP; público: {pub_ok}"

def send_alerts(dry_run: bool = False, found: dict | None = None) -> dict[str, list[str]]:
    """Canal -> claves enviadas (o que se enviarían con dry_run). Como mucho MAX_PER_CHANNEL por canal.
    Con dry_run y `found`, apunta en él clave -> lo que se enviaría."""
    result, sent_picks = {}, []
    with SessionLocal() as s:
        seen = set(s.scalars(select(AlertSent.key)))
        found_now = candidates(s)
        moved = set() if dry_run else _moved(s, found_now)
        if not dry_run and _confirm(s, found_now, seen, moved=moved):  # cuotas de OddsPapi recién pedidas: buscar otra vez
            found_now = candidates(s)
            moved = _moved(s, found_now)
        if not dry_run:
            moved |= _stale(s, found_now)
        used = _units_by_matchday(s)
        ready = vip_ready(s)
        vip_keys = _send_vip(s, found_now, seen, moved, used, dry_run, ready)
        if dry_run and vip_keys:
            result["VIP_PRIVATE"] = sorted(vip_keys)

        def held(channel: str, pick: dict) -> bool:
            """Candidato a VIP de una jornada aún sin decidir: no se publica (sale en la pasada que decida)."""
            if channel not in PICK_CHANNELS.values() or _vip_ev(pick) < VIP_MIN_EV:
                return False
            sport, day = pick["game"]["sport"], matchday(pick["game"]["start_time"])
            return f"vip:{sport}:{day}" not in seen and not ready(sport, day)

        for channel, items in found_now.items():
            items = sorted((i for i in items if i[0] not in seen and i[0] not in moved and i[0] not in vip_keys
                            and not held(channel, i[2])), key=lambda i: -i[1])  # fmt: skip
            if channel in PICK_CHANNELS.values():  # los de más ventaja hasta el tope de unidades de la jornada
                shown = []
                for item in items:
                    pick = item[2]
                    pick["units"] = tracking.pick_units(s, pick)  # stake en unidades; los euros, al marcar ✅
                    day = matchday(pick["game"]["start_time"])
                    strong = tracking.conservative_prob(pick) * pick["price"] - 1 >= STRONG_EV
                    if used[day] + pick["units"] <= (STRONG_UNITS_PER_DAY if strong else UNITS_PER_DAY):
                        shown.append(item)
                        used[day] += pick["units"]
                extra = 0
            else:
                shown, extra = items[:MAX_PER_CHANNEL], len(items) - MAX_PER_CHANNEL
            if not shown:
                continue
            if dry_run:
                result[channel] = [k for k, _, _ in shown]
                if found is not None:
                    found.update({k: item for k, _, item in shown})
                continue
            if not (url := _webhook(channel)):
                continue
            is_pick = channel in PICK_CHANNELS.values()
            now = datetime.now(UTC)
            if is_pick:  # un mensaje por pick, con la reacción del bot para que el usuario marque si lo apuesta
                result[channel], cards = [], defaultdict(list)
                for key, _, pick in shown:
                    # foro: cada pick es una publicación con lo sencillo; los detalles, dentro
                    img = _image(s, channel, pick)
                    where = discord.send_one(url, _embed(channel, pick, s), img, thread_name=discord.pick_title(pick))
                    if where is None:
                        break  # el resto se reintenta en la próxima ejecución
                    discord.send_one(url, discord.pick_details_embed(pick), thread_id=where[0])
                    discord.react(*where)
                    tracking.log(s, key, pick, now, where)
                    pick["log_id"] = s.scalar(select(PickLog.id).where(PickLog.key == key))  # para #tweets
                    result[channel].append(key)
                    sent_picks.append((channel, pick))
                    if img:
                        cards[pick["game"]["sport"], matchday(pick["game"]["start_time"])].append((pick["log_id"], img))
                _store(s, channel, result[channel])  # su commit guarda también los picks
                for sport, day in {(p["game"]["sport"], matchday(p["game"]["start_time"])) for c, p in sent_picks if c == channel}:
                    refresh_telegram_day(s, sport, day)
                    send_telegram_cards(s, sport, day, cards[sport, day])
                _register(s)  # que el Worker lea las ✅ aunque el PC se duerma
                continue
            # value y surebets: un mensaje por aviso, con su tarjeta, como en los canales de picks
            result[channel] = []
            marks = []  # el id de cada mensaje y su hora de inicio, para borrarlo en cuanto empiece (clean_channels)
            for i, (key, _, item) in enumerate(shown):
                content = f"…y {extra} más en la web" if extra and i == len(shown) - 1 else None
                where = discord.send_one(url, _embed(channel, item, s), _image(s, channel, item), content=content)
                if where is None:
                    break  # el resto se reintenta en la próxima ejecución
                result[channel].append(key)
                marks.append(f"msg:{channel}:{where[1]}:{_kickoff(item)}")
                if key.startswith("value:"):  # para editarlo si la cuota cambia (update_values)
                    marks.append(f"valmsg:{where[1]}:{item['price']}:{item['fair_price']}:{key}")
                    tracking.log_value(s, key, item, now)  # para medir si el value gana (value_log)
            _store(s, channel, result[channel] + marks)
        if not dry_run and sent_picks:
            _post_star(s, sent_picks)
            post_tweets(s, sent_picks)
        if not dry_run:
            try:
                tracking.log_shadow(s, shadow_football(s), datetime.now(UTC))
                tracking.shadow_lineups(s, datetime.now(UTC))
            except Exception:  # solo es para medir: nunca debe parar la pasada
                s.rollback()
                log.exception("Shadow football props failed")
            try:
                study, test, projected, rival = secret_nba(s)
                tracking.log_study(s, study, datetime.now(UTC))
                tracking.log_shadow(s, test, datetime.now(UTC), tracking.TEST)
                tracking.log_shadow(s, projected, datetime.now(UTC), tracking.PROJECTED)
                tracking.log_versions(s, rival, datetime.now(UTC))
            except Exception:  # solo es para medir: nunca debe parar la pasada
                s.rollback()
                log.exception("NBA study and test picks failed")
            try:
                tracking.log_line_errors(s, datetime.now(UTC))
            except Exception:  # solo es para medir: nunca debe parar la pasada
                s.rollback()
                log.exception("NBA line errors failed")
    return result


def _madrid_day(start) -> date:
    start = datetime.fromisoformat(start) if isinstance(start, str) else start
    return (start if start.tzinfo else start.replace(tzinfo=UTC)).astimezone(MADRID).date()


def _open_tweet(session, sport: str, url: str) -> tuple[str | None, list[dict]]:
    """El último mensaje de #tweets que sigue en el canal (sin "Ya tuiteado"): su id y sus picks, para juntarle los
    nuevos. (None, []) si no hay o no se puede rehacer (uno de antes de juntar, o falla Discord)."""
    key = session.scalar(select(AlertSent.key).where(AlertSent.key.like(f"tweet:{sport}:%")).order_by(AlertSent.id.desc()))
    return read_tweet(session, key, url) if key else (None, [])


def read_tweet(session, key: str, url: str) -> tuple[str | None, list[dict]]:
    """El mensaje de #tweets de esa clave (tweet:deporte:id:picks): su id y sus picks, o (None, [])."""
    mid, ids = key.split(":", 3)[2:]
    ids = [int(i) for i in ids.split(",") if i]
    if not ids or session.scalar(select(AlertSent.id).where(AlertSent.key == f"tweet-deleted:{mid}")):
        return None, []
    if not (msg := discord.get_tweet(url, mid)):
        return None, []
    lines = [ln for ln in msg.get("content", "").splitlines() if ln.startswith("🎯")]
    cards = {a["filename"]: a["url"] for a in msg.get("attachments", [])}
    logs = {lg.id: lg for lg in session.scalars(select(PickLog).where(PickLog.id.in_(ids)))}
    if len(lines) != len(ids) or set(logs) != set(ids) or any(f"pick{i}.png" not in cards for i in ids):
        return None, []
    entries = []
    for line, i in zip(lines, ids, strict=True):
        lg, game = logs[i], session.get(Game, logs[i].game_id)
        if not (png := discord.download(cards[f"pick{i}.png"])):
            return None, []
        away = session.get(Team, game.away_team_id)
        pick = {"game": {"sport": lg.sport, "home": {"id": game.home_team_id}, "away": {"id": game.away_team_id}},
                "player": {"id": lg.player_id} if lg.player_id else None,
                "chart_team": away.name if lg.side == "away" and away else None}  # fmt: skip
        entries.append({"id": i, "line": line, "card": png, "day": _madrid_day(game.start_time), "pick": pick,
                        "bet": lg.bet or lg.title, "price": lg.price, "bookmaker": lg.bookmaker, "units": lg.units})  # fmt: skip
    return mid, entries


def tweet_title(label: str, group: list[dict]) -> str:
    """El día en que se juegan (el de la tarjeta), no la jornada: la NBA de las 00:30 es del día siguiente."""
    days = sorted({e["day"] for e in group})
    return f"PICKS {label} ({days[0]:%d/%m}" + (f"–{days[-1]:%d/%m}" if len(days) > 1 else "") + ")"


def tweet_files(session, title: str, group: list[dict]) -> list[tuple[str, bytes]]:
    """Las imágenes de un tweet de picks: el resumen (solo si hay 2 o más: con uno repite su tarjeta) y las tarjetas."""
    files = []
    if len(group) > 1:
        try:
            rows = []
            for e in group:
                ph = images.for_pick(session, e["pick"])  # foto de jugador = no es uno de los escudos (misma caché, mismo objeto)
                rows.append({"photo": ph["photo"], "face": all(ph["photo"] is not x for x in (None, ph["home_logo"], ph["away_logo"])),
                             "bet": e["bet"], "price": e["price"], "bookmaker": e["bookmaker"], "units": e["units"]})  # fmt: skip
            files.append(("resumen.png", card.render_pick_list(title, rows)))
        except Exception:  # sin resumen, el tweet sale igual
            log.exception("Pick list image failed")
    return files + [(f"pick{e['id']}.png", e["card"]) for e in group if e["card"]]  # por id: para rehacerlo después


def post_tweets(session, sent: list[tuple[str, dict]]) -> None:
    """#tweets-nba y #tweets-futbol (solo el dueño): un mensaje por tweet con el texto para copiar, la imagen resumen
    (solo si hay 2 picks o más) y la tarjeta de cada pick. Los picks nuevos se juntan con el último mensaje aún sin
    tuitear (se rehace con todos) hasta llenar los 280 caracteres de X; los que no caben, a un mensaje nuevo."""
    for sport, label in (("nba", "NBA"), ("football", "FÚTBOL")):
        if sport == "nba" and os.environ.get("BUFFER_API_KEY"):
            continue  # en X salen solo tres al día (buffer.py); el resto, en la web y en Telegram
        items = sorted(((c, p) for c, p in sent if p["game"]["sport"] == sport), key=lambda i: -i[1]["edge"])
        if not items or not (url := _webhook(f"TWEETS_{sport.upper()}")):
            continue
        old_mid, old = _open_tweet(session, sport, url)
        new = [{"id": p.get("log_id"), "line": discord.tweet_pick_line(p), "card": _image(session, c, p), "pick": p,
                "day": _madrid_day(p["game"]["start_time"]), "bet": discord.bet_text(p), "price": p["price"],
                "bookmaker": p["bookmaker"], "units": p.get("units")} for c, p in items]  # fmt: skip

        groups = [old]
        for e in new:
            g = groups[-1] + [e]
            full = len(g) > discord.TWEET_CARDS or discord.tweet_len(discord.pick_tweet(tweet_title(label, g), [x["line"] for x in g])) > discord.TWEET_MAX
            if groups[-1] and full:
                groups.append([e])
            else:
                groups[-1] = g
        for n, group in enumerate(groups):
            if n == 0 and len(group) == len(old):
                continue  # el mensaje abierto ya estaba lleno (o no hay): se queda como está
            title = tweet_title(label, group)
            text = discord.pick_tweet(title, [e["line"] for e in group])
            mid = discord.send_tweet(url, f"```\n{text}\n```", tweet_files(session, title, group))
            if isinstance(mid, str):  # para juntarle picks y borrarlo cuando acaben todos (clean_tweets)
                human = discord.human_pick_tweet([e["pick"] for e in group])
                if human:
                    discord.send_one(url, {"content": f"💬 **Texto humano para X:**\n```\n{discord.with_tags(human, sport)}\n```"})
                keys = [f"tweet:{sport}:{mid}:{','.join(str(e['id']) for e in group if e['id'])}"]
                if n == 0 and old_mid and discord.delete_tweet(url, old_mid):  # el de antes, rehecho en este
                    keys.append(f"tweet-deleted:{old_mid}")
                _store(session, f"TWEETS_{sport.upper()}", keys)


def clean_tweets() -> int:
    """Borra de #tweets-nba y #tweets-futbol los mensajes cuyos picks ya están todos liquidados (los que el dueño marcó
    con "Ya tuiteado" ya los borró el Worker: aquí dan 404 y cuentan como borrados)."""
    gone = 0
    with SessionLocal() as s:
        keys = list(s.scalars(select(AlertSent.key).where(AlertSent.key.like("tweet:%"))))
        done = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like("tweet-deleted:%"))))
        for key in keys:
            _, sport, mid, ids = key.split(":", 3)
            ids = [int(i) for i in ids.split(",") if i]
            if f"tweet-deleted:{mid}" in done or not ids:
                continue
            pending = s.scalar(select(func.count()).where(PickLog.id.in_(ids), PickLog.result.is_(None)))
            if not pending and (url := _webhook(f"TWEETS_{sport.upper()}")) and discord.delete_tweet(url, mid):
                _store(s, f"TWEETS_{sport.upper()}", [f"tweet-deleted:{mid}"])
                gone += 1
    return gone


def _post_star(session, sent: list[tuple[str, dict]]) -> None:
    """⭐ El mejor pick de cada jornada y deporte (el de más ventaja entre los enviados); uno por jornada y deporte.
    Cuenta como pick nº1 (tracking) y nada más. Desde el 13/12/2026 no hay canales de estrella: se
    elige igual pero no se publica (si vuelve a existir DISCORD_WEBHOOK_STAR_*, se publica allí).

    shortcut: elige entre los picks de la primera tanda de la jornada; si luego sale uno mejor, no lo cambia.
    """
    by_day = defaultdict(list)
    for channel, pick in sent:
        by_day[(pick["game"]["sport"], matchday(pick["game"]["start_time"]))].append((channel, pick))
    for (sport, day), items in by_day.items():
        key = f"star:{sport}:{day}"
        star = "STAR_NBA" if sport == "nba" else "STAR_FOOTBALL"
        if session.scalar(select(AlertSent.id).where(AlertSent.key == key)):
            continue
        best = max(items, key=lambda i: rank(i[1]))
        channel, pick = best
        url = os.environ.get(f"DISCORD_WEBHOOK_{star}")  # sin _webhook: que falte es lo normal, no un aviso
        title = {"title": f"⭐ PICK ESTRELLA · {discord.bet_text(pick)}"} if url else {}
        if where := (discord.send_one(url, discord.pick_embed(pick) | title, _image(session, channel, pick)) if url else (None, "0")):
            # un canal, una estrella: la de la jornada anterior se borra (ya se jugó)
            for old in list(session.scalars(select(AlertSent.key).where(AlertSent.key.like(f"star-msg:{sport}:%")))):
                if not url or discord.delete_message(url, old.rsplit(":", 1)[-1]):
                    session.execute(delete(AlertSent).where(AlertSent.key == old))
            mine = [f"star-of:{pick['log_id']}:{sport}:{day}:{where[1]}"] if pick.get("log_id") else []
            _store(session, star, [key, f"star-msg:{sport}:{where[1]}", *mine])


def _drop_star(session, lg: PickLog) -> None:
    """Si el pick retirado era la ⭐ de su jornada, la estrella se borra y la jornada puede tener otra."""
    for key in list(session.scalars(select(AlertSent.key).where(AlertSent.key.like(f"star-of:{lg.id}:%")))):
        _, _, sport, day, mid = key.split(":")
        url = os.environ.get("DISCORD_WEBHOOK_STAR_NBA" if sport == "nba" else "DISCORD_WEBHOOK_STAR_FOOTBALL")
        if not url or discord.delete_message(url, mid):  # sin canal de estrella solo hay que olvidarla
            gone = [key, f"star-msg:{sport}:{mid}", f"star:{sport}:{day}"]
            session.execute(delete(AlertSent).where(AlertSent.key.in_(gone)))
            session.commit()


def history_tweet(session, done: list, now: datetime) -> tuple[str, str, list[tuple[str, bytes]]]:
    """Resumen de unos picks liquidados: el día («18/12»), el texto para X y sus imágenes (resumen y calendario del mes)."""
    now = now.astimezone(MADRID)
    first = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month = tracking.record(session, first)
    starts = dict(session.execute(select(Game.id, Game.start_time).where(Game.id.in_({lg.game_id for lg in done}))).all())
    ends = sorted({tracking.end_day(lg.sport, starts[lg.game_id]) for lg in done})
    label = f"{ends[0]:%d/%m}" + (f"–{ends[-1]:%d/%m}" if len(ends) > 1 else "")
    tweet = discord.tweet_text(done, label)
    images = []
    try:
        rows = [(lg.result, lg.bet or lg.title, lg.price, lg.units, tracking.units_profit(lg))
                for lg in sorted(done, key=lambda lg: starts[lg.game_id])]  # fmt: skip
        images.append(("resumen.png", card.render_summary(label, rows)))
        days = {d.day: u for d, u in month["days"].items() if (d.year, d.month) == (now.year, now.month)}
        images.append(("calendario.png", card.render_calendar(now.year, now.month, days, month["units"], "Historial Gipsy365")))
    except Exception:  # sin imágenes el texto sigue valiendo
        log.exception("History images failed")
    return label, tweet, images


def post_history(session, done: list, now: datetime | None = None) -> bool:
    """Canal de historial: texto listo para X (copiable) con la imagen del resumen y el calendario del mes.

    Cada pick cuenta para el día en que acabó su partido.
    """
    if not done or not (url := _webhook("HISTORY")):
        return False
    label, tweet, images = history_tweet(session, done, now or datetime.now(UTC))
    if not (mid := discord.send_files(url, f"```\n{tweet}\n```", images)):
        return False
    # un mensaje por día: el resumen de ese mismo día que ya estaba (con los números de antes) se borra
    for old in list(session.scalars(select(AlertSent.key).where(AlertSent.key.like(f"history:{label}:%")))):
        if discord.delete_message(url, old.rsplit(":", 1)[-1]):
            session.execute(delete(AlertSent).where(AlertSent.key == old))
    _store(session, "HISTORY", [f"history:{label}:{mid}"])
    return True  # en Telegram, los resultados salen a las 10:00 (tg_channel)


def _day_rows(session, sport: str, day: date) -> tuple[list[tuple[PickLog, datetime, str]], set[int]]:
    """Los picks de una jornada que no son VIP, [(pick, inicio, "LAL-BOS")] por hora, y los ids de los que no juegan."""
    home, away = aliased(Team), aliased(Team)
    lo = datetime.combine(day, time(8), MADRID)  # la jornada va de las 8:00 de Madrid a las 8:00 del día siguiente
    hi = datetime.combine(day + timedelta(days=1), time(8), MADRID)
    rows = session.execute(
        select(PickLog, Game.start_time, home.short_name, away.short_name)
        .join(Game, Game.id == PickLog.game_id).join(home, home.id == Game.home_team_id)
        .join(away, away.id == Game.away_team_id)
        .where(PickLog.sport == sport, PickLog.vip.is_not(True), Game.start_time >= tracking._naive(lo),
               Game.start_time < tracking._naive(hi))
        .order_by(Game.start_time, PickLog.id)
    ).all()  # fmt: skip
    hurt = set(session.scalars(select(Injury.player_id).where(Injury.status == "Out")))
    return [(lg, start, f"{h}-{a}") for lg, start, h, a in rows], {lg.id for lg, *_ in rows if lg.player_id in hurt and not lg.result}


ALBUM = 8  # tarjetas por mensaje: el texto de debajo va hasta 1024 letras


def _cards_text(sport: str, day: date, rows: list, out: set[int], ids: set[int]) -> str:
    return telegram.public_day_text(sport, day, [r for r in rows if r[0].id in ids], out, "🆕 Picks nuevos", 1024)


def send_telegram_cards(session, sport: str, day: date, cards: list[tuple[int, bytes]]) -> None:
    """Los picks recién salidos en Discord, también en el canal gratis de Telegram (22/12, lo pidió el usuario): sus tarjetas [(pick, png)], las
    de cada pasada juntas y sin sonido. Su clave: tg-cards:<deporte>:<día>:<mensaje>:<picks>."""
    rows, out = _day_rows(session, sport, day)
    for i in range(0, len(cards), ALBUM):
        ids, pngs = zip(*cards[i:i + ALBUM], strict=True)
        if mid := telegram.send_cards(list(pngs), _cards_text(sport, day, rows, out, set(ids))):
            _store(session, "TELEGRAM", [f"tg-cards:{sport}:{day}:{mid}:{','.join(map(str, ids))}"])


def refresh_telegram_day(session, sport: str, day: date) -> bool:
    """Canal público de Telegram: un mensaje por deporte y jornada con todos sus picks (no VIP), que se rehace desde PickLog y se
    edita cada vez que sale, se retira, vuelve o se liquida uno; el texto de las tarjetas, igual."""
    rows, out = _day_rows(session, sport, day)
    if not rows:
        return False
    for key in session.scalars(select(AlertSent.key).where(AlertSent.key.like(f"tg-cards:{sport}:{day}:%")).order_by(AlertSent.id)):
        _, _, _, album, ids = key.split(":")
        telegram.edit_cards(int(album), _cards_text(sport, day, rows, out, {int(i) for i in ids.split(",")}))
    text = telegram.public_day_text(sport, day, rows, out)
    prefix = f"tg-day:{sport}:{day}:"
    old = session.scalar(select(AlertSent.key).where(AlertSent.key.like(f"{prefix}%")).order_by(AlertSent.id.desc()).limit(1))
    mid = old and int(old.rsplit(":", 1)[-1])
    new = telegram.send_public_day(text, mid, silent=True)  # lo que suena es el pick del día (tg_channel)
    if new and new != mid:  # mensaje nuevo (el primero, o el de antes ya no existía)
        if old:
            session.execute(delete(AlertSent).where(AlertSent.key == old))
        _store(session, "TELEGRAM", [f"{prefix}{new}"])
    return bool(new)


def _refresh_days(session, logs: list[PickLog]) -> None:
    starts = dict(session.execute(select(Game.id, Game.start_time).where(Game.id.in_({lg.game_id for lg in logs}))).all())
    for sport, day in {(lg.sport, matchday(starts[lg.game_id])) for lg in logs if not lg.vip}:
        refresh_telegram_day(session, sport, day)


WEEKS = 3  # cierres semanales por mes (días 1-7, 8-14 y 15-21); del 22 al final va todo al cierre del mes
MONTHS_ES = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre",
             "Noviembre", "Diciembre"]


def open_from(day: date) -> date:
    """Primer día del tramo del historial que sigue abierto (con resúmenes diarios) el día `day`."""
    return day.replace(day=7 * min((day.day - 1) // 7, WEEKS) + 1)


def just_closed(day: date) -> tuple[date, date, str] | None:
    """La semana o el mes que acabó el día antes de `day`: (primer día, último, título). None si no acabó ninguno."""
    if open_from(day) != day:
        return None
    end = day - timedelta(days=1)
    if day.day == 1:
        return end.replace(day=1), end, f"{MONTHS_ES[end.month - 1]} {end.year}"
    start = open_from(end)
    return start, end, f"Semana del {start:%d/%m} al {end:%d/%m}"


def _period_logs(session, start: date, end: date) -> list[PickLog]:
    """Picks liquidados cuyo partido acabó entre `start` y `end` (hora de Madrid), por orden de inicio."""
    since = datetime.combine(start - timedelta(days=1), time(), UTC)
    until = datetime.combine(end + timedelta(days=2), time(), UTC)
    rows = session.execute(select(PickLog, Game.start_time).join(Game, Game.id == PickLog.game_id).where(
        PickLog.result.is_not(None), Game.start_time >= tracking._naive(since), Game.start_time < tracking._naive(until)
    ).order_by(Game.start_time)).all()  # fmt: skip
    return [lg for lg, st in rows if start <= tracking.end_day(lg.sport, st) <= end]


def _is_inside(key: str, start: date, end: date) -> bool:
    """¿Es de ese tramo el resumen diario de la clave history:dd/mm[–dd/mm]:id? (cuenta su primer día)"""
    label = key.split(":")[1]
    return int(label[3:5]) == start.month and start.day <= int(label[:2]) <= end.day


def period_calendar(session, logs: list[PickLog], start: date, title: str) -> list[tuple[str, bytes]]:
    """El calendario con las unidades de cada día de un tramo; [] si no sale (el texto sigue valiendo sin él)."""
    days = defaultdict(float)
    starts = dict(session.execute(select(Game.id, Game.start_time).where(Game.id.in_({lg.game_id for lg in logs}))).all())
    for lg in logs:
        days[tracking.end_day(lg.sport, starts[lg.game_id]).day] += tracking.units_profit(lg)
    try:
        return [("calendario.png", card.render_calendar(start.year, start.month, dict(days), sum(days.values()), title))]
    except Exception:
        log.exception("History close image failed")
        return []


def close_history(now: datetime | None = None) -> int:
    """📊 historial: al acabar una semana (días 1-7, 8-14 y 15-21) sus resúmenes diarios se cambian por uno semanal, y
    al acabar el mes, todo el mes (diarios y semanales) por uno mensual. Como se publica antes que los diarios
    siguientes, el canal queda: cierres de meses, cierres de semanas del mes y los días de la semana en curso.

    shortcut: un pick liquidado después de cerrar su semana no sale en el semanal; sí en el mensual.
    """
    if not (url := _webhook("HISTORY")):
        return 0
    today = (now or datetime.now(UTC)).astimezone(MADRID).date()
    first = today.replace(day=1)
    prev = (first - timedelta(days=1)).replace(day=1)
    todo = [(f"history-month:{prev:%Y-%m}", prev, first - timedelta(days=1), f"{MONTHS_ES[prev.month - 1]} {prev.year}")]
    for k in range(WEEKS):
        start = first + timedelta(days=7 * k)
        if today >= start + timedelta(days=7):
            todo.append((f"history-week:{first:%Y-%m}:{k + 1}", start, start + timedelta(days=6),
                         f"Semana {k + 1} · {start:%d/%m}–{start + timedelta(days=6):%d/%m}"))
    done = 0
    with SessionLocal() as s:
        for key, start, end, title in todo:
            if s.scalar(select(AlertSent.id).where(AlertSent.key.like(f"{key}:%"))):
                continue
            mid = "-"  # tramo sin picks: no se publica nada, pero queda cerrado
            if logs := _period_logs(s, start, end):
                if not (mid := discord.send_files(url, f"```\n{discord.period_text(logs, title)}\n```", period_calendar(s, logs, start, title))):
                    continue  # se reintenta en la próxima pasada
            # fuera lo que este cierre resume: los diarios del tramo y, si es el mes, sus cierres semanales
            olds = [k for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("history:%"))) if _is_inside(k, start, end)]
            if key.startswith("history-month:"):
                olds += s.scalars(select(AlertSent.key).where(AlertSent.key.like(f"history-week:{start:%Y-%m}:%")))
            for old in olds:
                old_mid = old.rsplit(":", 1)[-1]
                if old_mid == "-" or discord.delete_message(url, old_mid):
                    s.execute(delete(AlertSent).where(AlertSent.key == old))
            _store(s, "HISTORY", [f"{key}:{mid}"])
            done += 1
    return done


def _wx(lg: PickLog, game: Game, player: str | None) -> dict | None:
    """El mercado del pick en Winamax, para que el Worker siga su cuota; None si el partido no está enlazado."""
    from bet321.collectors.winamax import MARKETS  # perezoso: solo hace falta aquí

    match = (game.external_ids or {}).get("winamax")
    markets = [mid for (sport, mid), key in MARKETS.items() if sport == lg.sport and key == lg.market]
    if not match or not markets:
        return None
    return {"match": match, "markets": markets, "kind": lg.market, "side": lg.side, "line": lg.line, "player": player}


def _register(s) -> None:
    """Pasa al Worker de Cloudflare los picks que aún no han empezado (se repite: no pasa nada)."""
    rows = s.execute(
        select(PickLog, Game, Player.name).join(Game, Game.id == PickLog.game_id)
        .outerjoin(Player, Player.id == PickLog.player_id)
        .where(PickLog.message_id.is_not(None), PickLog.result.is_(None), Game.start_time > datetime.now(UTC).replace(tzinfo=None))
    ).all()  # fmt: skip
    worker.register([{"message_id": lg.message_id, "channel_id": lg.channel_id, "price": lg.price, "min_price": lg.min_price,
                      "kickoff": int(game.start_time.replace(tzinfo=UTC).timestamp() * 1000), "wx": _wx(lg, game, name),
                      "kb": _kb(s, lg)} for lg, game, name in rows])  # fmt: skip


def _kb(s, lg: PickLog) -> dict | None:
    """La apuesta del pick en Kambi (LeoVegas, Paf), para que el Worker siga su cuota; None si es de otra casa."""
    from bet321.collectors.kambi import BOOKS  # perezoso: solo hace falta aquí

    code = next((c for c, book in BOOKS.items() if book == lg.bookmaker), None)
    o = code and tracking._last_odds(s, lg, datetime.now(UTC))
    if not o or not o.ref:
        return None
    offer, outcome, line = o.ref.split(":")
    return {"book": code, "name": lg.bookmaker, "offer": offer, "outcome": outcome, "line": None if line == "None" else int(line)}


def _frozen(s) -> int:
    """Las ✅ que el Worker vio antes del partido mientras el PC dormía."""
    frozen = worker.placed()
    return tracking.add_frozen(s, frozen) if frozen else 0


def check_placed() -> int:
    """Lee las reacciones ✅ de los picks que aún no han empezado, y las que el Worker guardó de los ya empezados."""
    with SessionLocal() as s:
        changed = tracking.update_placed(s, discord.reactors)
        _register(s)
        changed += _frozen(s)
    if changed:
        log.info("Placed picks changed: %d", changed)
    return changed


def _c(x: float) -> str:
    return f"{x:.2f}".replace(".", ",")  # coma solo en la cuota ("Jr." se queda)


def _post_name(lg: PickLog) -> str:
    """El título con que salió la publicación del pick en el foro (sin las unidades)."""
    return f"{lg.bet or lg.title} · {_c(lg.price)} {lg.bookmaker}"


ROLE_SINCE = datetime(2026, 12, 22)  # picks de antes de la regla de bajas: salieron sin ella y no se retiran por ella


def withdraw_lost(now: datetime | None = None) -> int:
    """Marca los picks cuya cuota ha bajado de la mínima con valor, o cuya casa ya no ofrece la apuesta: siguen
    publicados, sin tachar y con el aviso (18/12), y dejan hueco para otro pick."""
    now = now or datetime.now(UTC)
    done = []
    with SessionLocal() as s:
        for lg, price in tracking.lost_value(s, now):
            if not lg.message_id:
                continue
            reason = (f"📉 **Ha bajado la cuota: ya no compensa.** Salió a {_c(lg.price)} y {lg.bookmaker} paga ahora "
                      f"{_c(price)}; por debajo de {_c(lg.min_price)} no sale a cuenta. Se queda aquí por si la quieres igual. "
                      "Si ya la apostaste, márcala con ✅ y seguirá contando.")
            if discord.note_pick(lg.channel_id, lg.message_id, f"📉 {_post_name(lg)}", reason):
                lg.withdrawn_at = now
                s.commit()
                _drop_star(s, lg)
                done.append(lg)
        for lg in tracking.gone_lines(s, now):
            if not lg.message_id:
                continue
            reason = (f"📉 **{lg.bookmaker} ya no ofrece esta apuesta** (la ha quitado o ha cambiado la línea). Salió a "
                      f"{_c(lg.price)} y se queda aquí por si vuelve. Si ya la apostaste, márcala con ✅ y seguirá contando.")
            if discord.note_pick(lg.channel_id, lg.message_id, f"📉 {_post_name(lg)}", reason):
                lg.withdrawn_at = now
                s.commit()
                _drop_star(s, lg)
                done.append(lg)
        for lg in short_handed(s, [lg for lg in tracking.pending(s, now) if lg.sent_at >= ROLE_SINCE]):
            if not lg.message_id:
                continue
            reason = ("🚑 **Con las bajas de su equipo ya no lo recomendamos.** Faltan compañeros importantes y a este jugador le toca "
                      "hacer más, malo para un «menos de». Si ya lo apostaste, márcalo con ✅ y seguirá contando.")
            if discord.note_pick(lg.channel_id, lg.message_id, f"🚑 {_post_name(lg)}", reason):
                lg.withdrawn_at = now
                s.commit()
                _drop_star(s, lg)
                done.append(lg)
        if done:
            _refresh_days(s, done)
    if done:
        log.info("Withdrawn picks: %d", len(done))
    return len(done)


def restore_back(now: datetime | None = None) -> int:
    """Quita el aviso a los picks retirados que vuelven a valer (la casa los ofrece otra vez o la cuota ha subido).
    shortcut: la ⭐ que se borró al retirarlo no vuelve; si la cuota baila en el límite, se pone y se quita cada pasada."""
    now = now or datetime.now(UTC)
    done = []
    with SessionLocal() as s:
        blocked = {lg.id for lg in short_handed(s, tracking.pending(s, now, withdrawn=True))}
        for lg, price in tracking.back_in_value(s, now):
            if not lg.message_id or lg.id in blocked:  # la cuota vuelve, pero las bajas siguen
                continue
            reason = (f"✅ **Vuelve a valer: {lg.bookmaker} paga {_c(price)}**"
                      + (f" (mínimo {_c(lg.min_price)})" if lg.min_price else "") + ". Se puede apostar otra vez.")
            if discord.note_pick(lg.channel_id, lg.message_id, _post_name(lg), reason):
                lg.withdrawn_at = None
                s.commit()
                done.append(lg)
        if done:
            _refresh_days(s, done)
    if done:
        log.info("Restored picks: %d", len(done))
    return len(done)


BEST_FIELD = "📈 Mejor cuota"
RISE = 0.05  # la mejor cuota sube al menos esto sobre la de salida (o sobre el último aviso): se explica en el pick
RISE_FRESH = timedelta(minutes=40)  # solo cuotas de las últimas descargas (Winamax, Kambi y Kirolbet: cada 5 min)
INJURY_ES = {"Out": "baja", "Doubtful": "duda", "Questionable": "duda", "Day-To-Day": "día a día"}


def _line_prices(session, lg: PickLog, now: datetime) -> dict[str, tuple[float | None, float]]:
    """Casa -> (cuota al salir el pick o None, cuota ahora) para la misma apuesta, solo casas españolas con cuota fresca."""
    rows = session.scalars(select(Odds).where(
        Odds.game_id == lg.game_id, Odds.market == lg.market, Odds.side == lg.side, Odds.bookmaker.in_(SPANISH_BOOKS),
        Odds.player_id.is_(None) if lg.player_id is None else Odds.player_id == lg.player_id,
        Odds.line.is_(None) if lg.line is None else Odds.line == lg.line,
    ).order_by(Odds.fetched_at)).all()  # fmt: skip
    before, last = {}, {}
    for o in rows:
        if o.fetched_at <= lg.sent_at or o.bookmaker not in before:
            before[o.bookmaker] = o.price  # la última antes de salir el pick; si no hay, la primera después
        last[o.bookmaker] = o
    fresh = tracking._naive(now - RISE_FRESH)
    return {b: (before.get(b), o.price) for b, o in last.items() if o.fetched_at >= fresh}


def _rise_text(session, lg: PickLog, prices: dict[str, tuple[float | None, float]], book: str, price: float) -> str:
    """El aviso dentro del pick: dónde sube, por qué puede ser, bajas y si sigue valiendo."""
    moved = {b: now - was for b, (was, now) in prices.items() if was is not None}
    up = [b for b, d in moved.items() if d >= 0.02]
    down = [b for b, d in moved.items() if d <= -0.02]
    lines = [f"📈 **Ha subido la cuota: {_c(price)} en {book}** (salió a {_c(lg.price)} en {lg.bookmaker})."]
    lines.append("Casas ahora: " + " · ".join(
        f"{b} {_c(now)}" + (f" ({'+' if now > was else ''}{_c(now - was)})" if was is not None and abs(now - was) >= 0.005 else "")
        for b, (was, now) in sorted(prices.items(), key=lambda i: -i[1][1])))  # fmt: skip
    market_wide = len(up) >= 2 and len(up) > len(down)
    if market_wide:
        lines.append("**Por qué:** sube en casi todas las casas: el mercado la ve **menos probable**. Suele ser por "
                     "noticias (bajas, minutos, descansos): míralo antes de apostar más.")
    elif down:
        lines.append(f"**Por qué:** solo sube en {book}; {', '.join(down)} la bajan. No parece una noticia: es {book} "
                     "que va por libre, y eso es justo una cuota mejor.")
    else:
        lines.append(f"**Por qué:** sube en {book} y el resto casi no se mueve: suele ser la casa ajustando su margen, "
                     "no una noticia.")
    if lg.player_id:
        team = session.scalar(select(Player.team_id).where(Player.id == lg.player_id))
        hurt = session.execute(select(Player.name, Injury.status).join(Injury, Injury.player_id == Player.id)
                               .where(Injury.team_id == team)).all() if team else []  # fmt: skip
        if hurt:
            lines.append("Bajas de su equipo: " + ", ".join(f"{n} ({INJURY_ES.get(st, st)})" for n, st in hurt[:6]) + ".")
    if lg.prudent_prob and lg.min_price:
        edge = lg.prudent_prob * price - 1
        if price >= lg.min_price and not market_wide:
            lines.append(f"✅ **Sigue valiendo la pena** en {book} a {_c(price)}: ventaja {edge:+.0%} (mínimo {_c(lg.min_price)}).")
        elif price >= lg.min_price:
            lines.append(f"⚠️ **Con cuidado:** a {_c(price)} la ventaja sería {edge:+.0%}, pero si el mercado entero la ve "
                         "menos probable, nuestra probabilidad también baja. Mejor no subir la apuesta.")
    return "\n".join(lines)


def _show_best(session, lg: PickLog, prices: dict[str, tuple[float | None, float]], book: str, price: float) -> None:
    """El campo "Mejor cuota ahora" del mensaje principal, al día: sigue a la cuota y se quita si ya no mejora la de salida."""
    if not (url := _webhook(PICK_CHANNELS[lg.sport])):
        return
    value = None
    if price > lg.price + 0.005:
        worth = "Sigue valiendo" in _rise_text(session, lg, prices, book, price)  # lo mismo que dice el mensaje de dentro
        value = f"**{_c(price)} en {book}** (salió a {_c(lg.price)} en {lg.bookmaker})" + (
            f" · ✅ sigue valiendo (mínimo {_c(lg.min_price)})" if worth else " · ⚠️ con cuidado: mira el hilo")
    key = f"risenow:{lg.id}:{value or '-'}"  # lo que enseña ahora el mensaje: solo se edita si cambia
    row = session.scalar(select(AlertSent).where(AlertSent.key.like(f"risenow:{lg.id}:%")))
    if row and row.key == key:
        return
    if discord.set_field(url, lg.message_id, BEST_FIELD, f"{BEST_FIELD} ahora", value,
                         thread_id=lg.channel_id if lg.channel_id == lg.message_id else None):
        if row:
            row.key = key
            session.commit()
        else:
            _store(session, "PICKS", [key])


def explain_rises(now: datetime | None = None) -> int:
    """Si la mejor cuota de un pick abierto sube RISE o más, explica dentro del pick por qué y si sigue valiendo
    (también de los retirados: otra casa puede volver a darle valor). Un aviso por cada nueva subida de RISE."""
    now = now or datetime.now(UTC)
    told = 0
    with SessionLocal() as s:
        open_ = s.scalars(select(PickLog).join(Game, Game.id == PickLog.game_id).where(
            PickLog.result.is_(None), PickLog.message_id.is_not(None), Game.start_time > tracking._naive(now))).all()  # fmt: skip
        for lg in open_:
            prices = _line_prices(s, lg, now)
            book, price = max(((b, p) for b, (_, p) in prices.items()), key=lambda i: i[1], default=("", 0.0))
            done = [float(k.rsplit(":", 1)[1]) for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like(f"rise:{lg.id}:%")))]
            if price >= max([lg.price, *done]) + RISE - 1e-9:
                if discord.post_in_thread(lg.channel_id, _rise_text(s, lg, prices, book, price)):
                    _store(s, "PICKS", [f"rise:{lg.id}:{price:.2f}"])
                    done.append(price)
                    told += 1
            if done:
                _show_best(s, lg, prices, book, price)
    return told


def _value_text(book: str, sent: float, fair: float, now: float | None) -> str:
    """Lo que se pone encima de un aviso de value cuando su cuota cambia."""
    when = datetime.now(MADRID).strftime("%H:%M")
    if now is None:
        return f"❌ **{book} ya no ofrece esta apuesta** (salió a {_c(sent)}) · {when}"
    worth = now / fair - 1 >= VALUE_MIN_EV
    icon, verb = ("📈", "Ha subido") if now > sent else ("📉", "Ha bajado")
    tail = "sigue con valor" if worth else f"**ya no tiene valor** (por debajo de {_c(fair * (1 + VALUE_MIN_EV))})"
    return f"{icon} **{verb}: {book} paga {_c(now)}** (salió a {_c(sent)}) · {tail} · {when}"


def update_values(now: datetime | None = None) -> int:
    """Avisos de value aún no empezados: si la cuota de su casa cambia (o la quita), se dice encima del aviso.
    Los avisos salen en cuanto se ven (el usuario, 06/12: mejor tener margen y comprobarla él)."""
    if not VALUE_ALERTS:
        return 0
    now = now or datetime.now(UTC)
    edited = 0
    with SessionLocal() as s:
        shown = {}
        for k in s.scalars(select(AlertSent.key).where(AlertSent.key.like("valnow:%"))):
            _, mid, price = k.split(":")
            shown[mid] = price
        since = tracking._naive(now - timedelta(days=2))
        rows = s.execute(select(AlertSent.key, AlertSent.channel).where(
            AlertSent.key.like("valmsg:%"), AlertSent.sent_at >= since)).all()  # fmt: skip
        for key, channel in rows:
            _, mid, sent, fair, ref = key.split(":", 4)
            _, game, market, player, line, side, book = ref.split(":")
            start = s.scalar(select(Game.start_time).where(Game.id == int(game)))
            if start is None or start <= tracking._naive(now) or not (url := _webhook(channel)):
                continue
            o = s.scalar(select(Odds).where(
                Odds.game_id == int(game), Odds.market == market, Odds.side == side, Odds.bookmaker == book,
                Odds.player_id.is_(None) if player == "None" else Odds.player_id == int(player),
                Odds.line.is_(None) if line == "None" else Odds.line == float(line),
            ).order_by(Odds.id.desc()).limit(1))  # fmt: skip
            latest = s.scalar(select(func.max(Odds.fetched_at)).where(Odds.game_id == int(game), Odds.bookmaker == book))
            gone = o is None or (book in tracking.GONE_BOOKS and latest - o.fetched_at > tracking.GONE_AFTER)
            now_price = None if gone else o.price
            mark = "gone" if gone else f"{now_price:.2f}"
            if mark == shown.get(mid, f"{float(sent):.2f}"):
                continue
            if discord.edit_content(url, mid, _value_text(book, float(sent), float(fair), now_price)):
                s.execute(delete(AlertSent).where(AlertSent.key == f"valnow:{mid}:{shown.get(mid)}"))
                _store(s, channel, [f"valnow:{mid}:{mark}"])
                edited += 1
    return edited


REPORTS_FROM = datetime(2026, 12, 1, 12, tzinfo=UTC)  # lo liquidado antes ya salió en el aviso de las 10:00


def settle_and_report() -> int:
    """Liquida los picks cuyo partido ya tiene resultado (se llama en cada pasada en cuanto acaba alguno).

    Cada publicación del foro pasa a decir su resultado (✅/❌/➖ en el título y un mensaje dentro); se borran por la
    mañana (clean_forum). Cada persona recibe sus resultados al acabar su último partido de la jornada (report_results).
    """
    with SessionLocal() as s:
        _frozen(s)  # antes de liquidar, las ✅ que el Worker vio justo antes del partido
        done = tracking.settle(s)
        for lg in done:
            if lg.message_id:
                icon, text = discord.RESULT_ICON[lg.result], discord.RESULT_ES[lg.result]
                value = "" if lg.value is None else f" ({lg.value:g})"
                discord.note_pick(lg.channel_id, lg.message_id, f"{icon} {text.upper()} · {_post_name(lg)}",
                                  f"{icon} **{text}**{value} · {_c(lg.price)} {lg.bookmaker} · {discord.units_text(lg.units)}")
        if vips := [lg for lg in done if lg.vip]:
            record = vip_record(s)
            for lg in vips:
                _store_tg(s, lg.key, telegram.send_vip_result(lg, record, silent=discord.quiet()))
        report_results(s)
        if done:
            _refresh_days(s, done)  # ✅/❌ en el mensaje de la jornada de Telegram
            health_report(s)
        if tracking.settle_values(s):
            value_report(s)
    clean_tweets()  # los tweets cuyos picks ya acabaron salen de #tweets
    log.info("Settled %d picks", len(done))
    return len(done)


REVIEW_EVERY = 50  # cada 50 picks con CLV, un repaso en #estado (y apuntar lo que se decida en Decisiones)


def _clv_line(r: dict) -> str:
    clv = "—" if r["clv"] is None else f"{r['clv'] * 100:+.1f} %".replace(".", ",")
    units = f"{r['units']:+.2f} u".replace(".", ",")
    return f"**{r['name']}**: CLV {clv} · {r['beat']}/{r['clv_n']} batieron · {units}"


def health_report(s) -> None:
    """#estado: aviso si el CLV de los últimos 30 picks baja del −2 % (uno cada 10 picks nuevos mientras siga) y un
    repaso por casa y mercado cada 50 picks con CLV."""
    if not (url := _webhook("STATUS")):
        return
    h = tracking.health(s)
    n, seen = h["total"]["clv_n"], set(s.scalars(select(AlertSent.key).where(AlertSent.key.like("health:%"))))
    todo = []
    if h["alert"] and (key := f"health:alert:{n // 10}") not in seen:
        todo.append((key, {"title": "🚨 CLV de los últimos 30 picks por debajo del −2 %", "color": 0xE74C3C,
                           "description": _clv_line(h["last30"]) + "\nMira en la web (Resultados → Frente al cierre) qué casas y mercados van en rojo."}))
    if n >= REVIEW_EVERY and (key := f"health:review:{n // REVIEW_EVERY}") not in seen:
        rows = [_clv_line(h["total"]), "", "**Por casa**", *map(_clv_line, h["by_book"]), "", "**Por mercado**",
                *map(_clv_line, h["by_market"])]
        todo.append((key, {"title": f"📊 Repaso del CLV ({n} picks)", "color": 0x3498DB, "description": "\n".join(rows)[:4000]}))
    for key, embed in todo:
        if discord.send(url, [embed]):
            _store(s, "STATUS", [key])


VALUE_REVIEW_EVERY = 25  # cada 25 avisos de value liquidados, su balance en #estado


def value_report(s) -> None:
    """#estado: cómo van los avisos de 💰 value (a 1 u fija), cada VALUE_REVIEW_EVERY liquidados."""
    r = tracking.value_record(s)
    key = f"health:value:{r['n'] // VALUE_REVIEW_EVERY}"
    if r["n"] < VALUE_REVIEW_EVERY or s.scalar(select(AlertSent.key).where(AlertSent.key == key)) or not (url := _webhook("STATUS")):
        return
    roi = "—" if r["roi"] is None else f"{r['roi'] * 100:+.1f} %".replace(".", ",")
    units = f"{r['units']:+.2f}".replace(".", ",")
    text = "\n".join((f"{r['won']} acertados y {r['lost']} fallados · {units} u (ROI {roi})",
                      _clv_line({**r, "name": "Cierre"}), "Medido a 1 u por aviso, como si se hubieran apostado todos."))
    if discord.send(url, [{"title": f"💰 Repaso del value ({r['n']} avisos)", "color": 0x2ECC71, "description": text}]):
        _store(s, "STATUS", [key])


def clean_forum(now: datetime | None = None, sport: str | None = None) -> int:
    """Borra del foro los picks (de `sport`, o todos) liquidados hace más de 1 h: el foro queda con lo apostable."""
    now = now or datetime.now(UTC)
    gone = 0
    with SessionLocal() as s:
        told = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like("forum-deleted:%"))))
        rows = s.scalars(select(PickLog).where(PickLog.message_id.is_not(None), PickLog.settled_at < tracking._naive(now - timedelta(hours=1)),
                                               PickLog.settled_at > tracking._naive(REPORTS_FROM), PickLog.sport == sport if sport else True)).all()  # fmt: skip
        for lg in rows:
            url = _webhook(PICK_CHANNELS.get(lg.sport, ""))
            if f"forum-deleted:{lg.id}" not in told and url and discord.delete_pick(url, lg.channel_id, lg.message_id):
                _store(s, PICK_CHANNELS[lg.sport], [f"forum-deleted:{lg.id}"])
                gone += 1
    return gone


BALANCE_DAYS = 2  # en los canales de balance se ve el panel de ahora y los resultados de los últimos días
ALERT_DAYS = 2  # respaldo: un aviso con más de 2 días es de un partido ya jugado (los nuevos se borran al empezar)


def clean_channels(now: datetime | None = None) -> int:
    """Deja cada canal con lo que todavía sirve: los avisos con tarjeta (💰 value y ✅ surebets) se borran en cuanto
    empieza su partido, y de los canales de balance salen los paneles y resultados viejos. 📊 historial va aparte
    (close_history)."""
    now = now or datetime.now(UTC)
    gone = 0
    with SessionLocal() as s:
        rows = s.execute(select(AlertSent.key, AlertSent.channel).where(AlertSent.key.like("msg:%"))).all()
        for key, _ in rows:
            _, channel, mid, kickoff = key.split(":")  # msg:canal:id_del_mensaje:hora_de_inicio
            if int(kickoff) > now.timestamp():
                continue  # el partido aún no ha empezado: el aviso sigue valiendo
            url = _webhook(channel)
            if not url or discord.delete_message(url, mid):  # sin webhook el canal se borró y el mensaje con él
                s.execute(delete(AlertSent).where(AlertSent.key == key))
                gone += 1
        s.commit()
    # ⭐ estrella: respaldo por si una se queda colgada (lo normal es que la borre la estrella siguiente)
    retention = [*((channel, ALERT_DAYS) for channel in (*(["SUREBETS"] if SUREBET_ALERTS else []), *(CHANNELS.values() if VALUE_ALERTS else ()),
                                                         *(c for c in ("STAR_NBA", "STAR_FOOTBALL") if os.environ.get(f"DISCORD_WEBHOOK_{c}")))),
                 *((who["channel"], BALANCE_DAYS) for who in tracking.BETTORS.values())]  # fmt: skip
    removed = [mid for channel, days in retention for mid in _clean_old(channel, now, days)]
    gone += len(removed)
    if removed:  # las claves de los mensajes que ya no están sobran (panel:id, history:día:id...)
        with SessionLocal() as s:
            for mid in removed:
                s.execute(delete(AlertSent).where(AlertSent.key.like(f"%:{mid}")))
            s.commit()
    if gone:
        log.info("Old messages removed: %d", gone)
    return gone


def _clean_old(channel: str, now: datetime, days: int) -> list[str]:
    """Borra de un canal los mensajes con más de `days` días (y devuelve sus ids): el panel viejo, un resumen de la
    semana pasada, cualquier aviso que se quedara sin borrar (los nuevos llevan su hora de inicio)."""
    url = _webhook(channel)
    cid = url and discord.channel_of(url)
    r = cid and discord._bot("GET", f"/channels/{cid}/messages?limit=100")
    if r is None or not r.is_success:
        return []
    # el botón "➕ Apuesta propia" (own_bets.post_button) se queda siempre: solo se publica una vez
    old = [m for m in r.json() if datetime.fromisoformat(m["timestamp"]) < now - timedelta(days=days) and "own:new" not in str(m.get("components"))]
    return [m["id"] for m in old if discord.delete_message(url, m["id"])]


def report_results(s) -> int:
    """Cuando a una persona ya no le queda ninguna apuesta pendiente de las jornadas con resultados sin avisar, su
    panel de balance se vuelve a publicar abajo (para que le llegue el aviso). Devuelve cuántas personas."""
    sent = 0
    for user, who in tracking.BETTORS.items():
        rows = s.execute(tracking._bets(s, user).add_columns(Game.start_time).join(Game, Game.id == PickLog.game_id)
                         .where(PickLog.result.is_(None) | (PickLog.settled_at > tracking._naive(REPORTS_FROM)))).all()  # fmt: skip
        told = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like(f"result:{user}:%"))))
        open_days = {matchday(start) for _, lg, start in rows if lg.result is None}
        ready = [(b, lg) for b, lg, start in rows if lg.result is not None and f"result:{user}:{b.id}" not in told
                 and matchday(start) not in open_days]  # fmt: skip
        if ready and (url := _webhook(who["channel"])) and _panel(s, user, url, repost=True):
            _store(s, who["channel"], [f"result:{user}:{b.id}" for b, _ in ready])
            sent += 1
    return sent


DAYS_ES = ["Lun", "Mar", "Mié", "Jue", "Vie", "Sáb", "Dom"]


def _day(d: date) -> str:
    return f"{DAYS_ES[d.weekday()]} {d:%d/%m}"


def _open_picks(s, mine: set[int], now: datetime) -> str:
    """Picks sin empezar que la persona aún no ha marcado: hora, la mejor cuota ahora frente a la mínima y enlace."""
    rows = s.execute(select(PickLog, Game.start_time).join(Game, Game.id == PickLog.game_id).where(
        PickLog.result.is_(None), PickLog.message_id.is_not(None), Game.start_time > tracking._naive(now),
    ).order_by(Game.start_time)).all()  # fmt: skip
    out = []
    for lg, start in rows:
        if lg.id in mine:
            continue  # ya está en "En juego"
        ts = int(start.replace(tzinfo=UTC).timestamp())
        out.append(f"<t:{ts}:t> · <#{lg.channel_id}> · {lg.bet or lg.title}\n   {_price_state(s, lg, now)}")
    return "\n".join(out)[:4000]


def _price_state(s, lg: PickLog, now: datetime) -> str:
    """La mejor cuota de ahora entre las casas españolas frente a la mínima del pick."""
    prices = _line_prices(s, lg, now)
    if not prices:
        return "❌ ya no se ofrece"
    book, (_, price) = max(prices.items(), key=lambda i: i[1][1])
    if lg.min_price and price < lg.min_price:
        return f"❌ {_c(price)} en {book}, ya sin valor (mín. {_c(lg.min_price)})"
    return f"✅ **{_c(price)} en {book}**" + (f" (mín. {_c(lg.min_price)})" if lg.min_price else "")


def panel_embeds(s, user: str, now: datetime | None = None) -> list[dict]:
    """El panel de balance de una persona, en un mensaje: resumen con una línea por día arriba, apuestas en juego y
    el detalle solo de la última jornada (el usuario, 08/12: el de 7 jornadas no se leía)."""
    now = now or datetime.now(UTC)
    who = tracking.BETTORS[user]
    euros = who["bank"] is not None
    rows = s.execute(tracking._bets(s, user).add_columns(Game.start_time).join(Game, Game.id == PickLog.game_id)).all()

    def money(x_eur: float, x_u: float) -> str:
        return discord._eur(x_eur, True) if euros else discord._u(x_u)

    def line(b, lg) -> str:
        stake = f" · {discord._eur(b.stake)}" if euros and b.stake is not None else ""
        return f"{lg.bet or lg.title} @ {_c(b.price or lg.price)} · {discord.units_text(lg.units)}{stake}"

    pending = sorted(((b, lg, st) for b, lg, st in rows if lg.result is None), key=lambda r: r[2])
    open_lines, last = [], None
    for b, lg, st in pending:
        if (d := matchday(st)) != last:
            open_lines.append(f"**{_day(d)}**")
            last = d
        open_lines.append(f"· {line(b, lg)}" + (f"\n   ahora: {_price_state(s, lg, now)}" if st > tracking._naive(now) else ""))
    days = defaultdict(list)
    for b, lg, st in rows:
        if lg.result is not None:
            days[matchday(st)].append((b, lg))

    def head(d: date) -> str:
        pairs = days[d]
        won, lost = sum(lg.result == "win" for _, lg in pairs), sum(lg.result == "loss" for _, lg in pairs)
        total = money(sum(tracking.euros_profit(b, lg) for b, lg in pairs), sum(tracking.units_profit(lg) for _, lg in pairs))
        return f"**{_day(d)}** · {won}-{lost} · {total}"

    by_day = ""
    for d in sorted(days, reverse=True):
        if len(by_day) + len(head(d)) > 1000:  # límite de un campo de Discord (1024): los días más viejos se quedan fuera
            break
        by_day += ("\n" if by_day else "") + head(d)
    text = ""
    if days:
        last_day = max(days)
        text = "\n".join([head(last_day)] + [
            f"{discord.RESULT_ICON[lg.result]} {line(b, lg)} · {money(tracking.euros_profit(b, lg), tracking.units_profit(lg))}"
            for b, lg in days[last_day]])[:4000]  # fmt: skip
    week, total = tracking.summary(s, tracking.week_start(now), user), tracking.summary(s, None, user)

    def result(x: dict) -> str:
        roi = f"{x['roi']:+.1%}".replace(".", ",")
        return f"{x['won']}-{x['lost']} · {money(x['profit'] or 0.0, x['units'])} · ROI {roi}"

    in_play = f"**{len(pending)}** apuestas · {discord._n(sum(lg.units for _, lg, _ in pending))} u"
    if euros:
        in_play += f" · {discord._eur(sum(b.stake or 0 for b, _, _ in pending))}"
    fields = [{"name": "Banca", "value": f"**{discord._eur(total['bank'])}** (empezó con {discord._eur(total['start'])})"}] if euros else []
    fields += [{"name": "Esta semana", "value": result(week), "inline": True},
               {"name": "Desde el inicio", "value": result(total), "inline": True},
               {"name": "En juego", "value": in_play}]  # fmt: skip
    if by_day:
        fields.append({"name": "📆 Por día", "value": by_day})
    mine = {lg.id for _, lg, _ in rows}
    return [
        {"title": f"💰 Balance de {who['name']}", "color": discord.SUMMARY, "fields": fields,
         "footer": {"text": f"Se actualiza solo · {now.astimezone(MADRID):%d/%m %H:%M}"}},
        {"title": "⏳ En juego", "color": 0xF59E0B,
         "description": "\n".join(open_lines)[:4000] or "Nada pendiente. Marca ✅ en un pick para apuntarlo."},
        {"title": "📅 Última jornada", "color": discord.VALUE, "description": text or "Aún no hay apuestas liquidadas.",
         "footer": discord.FOOTER},
        {"title": "🎯 Picks abiertos sin marcar", "color": discord.PICK,
         "description": _open_picks(s, mine, now) or "Ningún pick abierto ahora mismo."},
    ] + ([_own_embed(s, user, now)] if euros else [])  # fmt: skip


def _own_embed(s, user: str, now: datetime) -> dict:
    """Apuestas propias (fuera de los picks): las pendientes y lo ganado con ellas. Ya cuentan en la banca."""
    bets = s.scalars(select(OwnBet).where(OwnBet.user_id == user).order_by(OwnBet.created_at)).all()
    monday = tracking._naive(tracking.week_start(now))
    week = sum(tracking.own_profit(b) for b in bets if b.settled_at and b.settled_at.replace(tzinfo=None) >= monday)
    lines = [f"Esta semana {discord._eur(week, True)} · Total {discord._eur(sum(map(tracking.own_profit, bets)), True)}"]
    lines += [f"· {b.book} · {b.what} @ {_c(b.price)} · {discord._eur(b.stake)}" for b in bets if b.result is None]
    return {"title": "🧾 Apuestas propias", "color": discord.SUMMARY, "description": "\n".join(lines)[:1500]}  # el mensaje entero no puede pasar de 6000


def _panel(s, user: str, url: str, repost: bool = False) -> bool:
    """Edita el panel de la persona; con repost (o si no existe), lo borra y lo publica de nuevo abajo."""
    embeds = panel_embeds(s, user)
    key = s.scalar(select(AlertSent.key).where(AlertSent.key.like(f"panel:{user}:%")).order_by(AlertSent.id.desc()))
    old = key and key.rsplit(":", 1)[1]
    if old and not repost and discord.edit_message(url, old, embeds):
        return True
    if not (new := discord.post_message(url, embeds)):
        return False
    if old:
        discord.delete_message(url, old)
    _store(s, tracking.BETTORS[user]["channel"], [f"panel:{user}:{new}"])
    return True


def update_panels() -> int:
    """En cada pasada: el panel de balance de cada persona al día (✅ nuevas, liquidaciones). Devuelve cuántos."""
    with SessionLocal() as s:
        return sum(bool((url := _webhook(who["channel"])) and _panel(s, user, url)) for user, who in tracking.BETTORS.items())


JORNADA_MARGIN = timedelta(hours=1)  # el usuario: por si corrigen alguna estadística (un rebote mal contado)
JORNADA_STUCK = timedelta(hours=12)  # un pick sin stats puede tardar 48 h en liquidarse: no frena el resumen


def post_daily_history(now: datetime | None = None) -> bool:
    """#historial en cuanto acaba una jornada de un deporte: 1 h después de su último partido con pick, con todo
    liquidado (o 12 h después aunque quede alguno colgado). Sale el resumen de cada día (en que acabaron los partidos)
    de esa jornada; si ese día ya tenía resumen, se cambia por uno con todo (post_history borra el de antes). Así la
    NBA de madrugada sale hacia las 6:00 y el fútbol hacia medianoche. Los días de una semana o un mes ya cerrados no
    salen: ya están en su cierre (close_history)."""
    now = now or datetime.now(UTC)
    opened = open_from(now.astimezone(MADRID).date())
    posted = False
    with SessionLocal() as s:
        rows = s.execute(select(PickLog, Game.start_time).join(Game, Game.id == PickLog.game_id)
                         .where(Game.start_time > tracking._naive(now - timedelta(days=3)))).all()  # fmt: skip
        jornadas = defaultdict(list)
        for lg, start in rows:
            jornadas[(lg.sport, matchday(start))].append((lg, start))
        for (sport, day), picks in sorted(jornadas.items()):
            end = max(start.replace(tzinfo=UTC) for _, start in picks) + tracking.GAME_LENGTH.get(sport, timedelta(hours=2))
            settled = [(lg, start) for lg, start in picks if lg.result is not None]
            if not settled or now < end + (JORNADA_MARGIN if len(settled) == len(picks) else JORNADA_STUCK):
                continue
            key = f"jornada:{sport}:{day}:{len(settled)}"  # si luego se liquida otro, sale otra vez con él
            if s.scalar(select(AlertSent.id).where(AlertSent.key == key)):
                continue
            days = sorted({d for lg, start in settled if (d := tracking.end_day(sport, start)) >= opened})
            if all([post_history(s, _period_logs(s, d, d), now) for d in days]):
                _store(s, "HISTORY", [key])
                posted = True
    return posted


def send_balance(now: datetime | None = None) -> bool:
    """Balance de la semana pasada y total, una vez por semana (lunes)."""
    now = now or datetime.now(UTC)
    monday = tracking.week_start(now)
    sent = False
    with SessionLocal() as s:
        since = monday - timedelta(days=7)
        for user, who in tracking.BETTORS.items():  # un balance por persona, en su canal privado
            key = f"balance:{who['name']}:{monday.date()}"
            if s.scalar(select(AlertSent.id).where(AlertSent.key == key)) or not (url := _webhook(who["channel"])):
                continue
            week = discord.balance_embed(tracking.summary(s, since, user), tracking.summary(s, since), "Balance de la semana")
            total = discord.balance_embed(tracking.summary(s, None, user), tracking.summary(s), "Balance desde el inicio")
            try:
                image = card.render_balance(tracking.summary(s, since, user), tracking.summary(s, since), "Balance de la semana")
            except Exception:  # sin imagen el balance sigue valiendo
                log.exception("Balance image failed")
                image = None
            if discord.send(url, [week, total], images=[image, None]):
                _store(s, who["channel"], [key])
                sent = True
    return sent


CONFIRM_AFTER = timedelta(minutes=10)  # igual que STALE_AFTER: lo que se confirma es lo que si no, no saldría
STALE_AFTER = timedelta(minutes=10)
STALE_BOOKS = ("bwin", "Betway")  # solo por OddsPapi y sin alarma de MoviOdds: una cuota vieja ya puede no estar
# un pick tampoco sale con una cuota vieja de Bet365 (MoviOdds no ve todos sus mercados): si no se pudo reconfirmar
# (sin peticiones o fallo de OddsPapi), espera a la próxima descarga
PICK_STALE_BOOKS = (*STALE_BOOKS, "Bet365")
CONFIRM_SLACK = -10  # solo si vamos 10 peticiones por debajo del ritmo del mes: las franjas de partidos van antes


def _moved(s, found: dict) -> set[str]:
    """Claves de los avisos y picks de Bet365 (NBA) cuyo mercado ha movido Bet365 (según MoviOdds) después de nuestra
    última descarga de bet365.es: su cuota ya no es la de la casa. Una petición a MoviOdds, solo si hay alguno."""
    items = [(key, item) for channel, rows in found.items() if channel != "SUREBETS" for key, _, item in rows
             if item.get("bookmaker") == "Bet365" and item["game"]["sport"] == "nba"]  # fmt: skip
    last = items and s.scalar(select(func.max(Odds.fetched_at)).where(Odds.bookmaker == "Bet365"))
    if not last or not (matches := moviodds.snapshot()):
        return set()
    last = last.replace(tzinfo=UTC)
    return {key for key, item in items if (t := moviodds.last_change(matches, item)) and t > last}


def _stale(s, found: dict, now: datetime | None = None) -> set[str]:
    """Claves de los avisos y picks de bwin o Betway (y picks de Bet365) cuya última descarga de esa casa tiene más de
    10 min."""
    now = now or datetime.now(UTC)
    last = {}
    for book in PICK_STALE_BOOKS:
        t = s.scalar(select(func.max(Odds.fetched_at)).where(Odds.bookmaker == book))
        last[book] = t and t.replace(tzinfo=UTC)
    picks_ = set(PICK_CHANNELS.values())
    return {key for channel, rows in found.items() if channel != "SUREBETS" for key, _, item in rows
            if item.get("bookmaker") in (PICK_STALE_BOOKS if channel in picks_ else STALE_BOOKS)
            and (last[item["bookmaker"]] is None or now - last[item["bookmaker"]] > STALE_AFTER)}


def _confirm(s, found: dict, seen: set[str], now: datetime | None = None, moved: set[str] = frozenset()) -> bool:
    """Antes de mandar un pick de una casa de OddsPapi (Bet365, Betway, bwin: solo se descargan antes de cada grupo de
    partidos), vuelve a pedir esa casa si su última descarga tiene más de 30 min: así el pick sale con la cuota de
    ahora, o no sale si ya no tiene valor. También si MoviOdds dice que Bet365 lo ha movido (`moved`). Una vez por pick
    y dentro del ritmo del mes. True si se pidió alguna."""
    from bet321.collectors import oddspapi  # perezoso: solo hace falta aquí

    now = now or datetime.now(UTC)
    slugs = {book: slug for slug, book in oddspapi.BOOKS.items()}
    todo = {}
    for channel in PICK_CHANNELS.values():
        for key, _, pick in found.get(channel, []):
            book = pick["bookmaker"]
            if book in slugs and key not in seen and f"confirm:{key}" not in seen:
                last = s.scalar(select(func.max(Odds.fetched_at)).where(Odds.bookmaker == book))
                if last is None or now - last.replace(tzinfo=UTC) > CONFIRM_AFTER or key in moved:
                    todo.setdefault(slugs[book], []).append(key)
    if not todo or not os.environ.get("ODDSPAPI_KEY"):
        return False
    _store(s, "CONFIRM", [f"confirm:{k}" for keys in todo.values() for k in keys])  # antes: un fallo no se repite
    done = False
    for slug in todo:
        try:
            if oddspapi.budget_ok(*oddspapi.account(), now, CONFIRM_SLACK):
                oddspapi.sync_book(slug)
                done = True
        except Exception:  # sin confirmar, el pick sale con la cuota que había
            log.exception("OddsPapi confirm failed for %s", slug)
    return done


def safe_send_alerts() -> dict[str, list[str]]:
    # se llama tras cada sincronización: un fallo aquí no debe romper el sync ni la respuesta del endpoint
    try:
        sent = send_alerts()
        log.info("Discord alerts sent: %s", {c: len(k) for c, k in sent.items()})
        return sent
    except Exception:
        log.exception("Discord alerts failed")
        return {}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true", help="no envía ni guarda en alerts_sent")
    args = parser.parse_args()
    Base.metadata.create_all(engine)
    for channel, keys in send_alerts(args.dry_run).items():
        print(f"{channel}: {len(keys)}", *keys, sep="\n  ")


# Casas que leemos de su web cada pasada y los deportes que dan. Winamax estuvo del 10 al 17/12 sin cuotas en la nube
# sin que nadie se enterase: si una lleva BOOK_STALE sin cuotas nuevas mientras otras sí traen de su deporte, aviso.
WATCHED_BOOKS = {"Winamax": ("nba", "football"), "LeoVegas": ("nba", "football"), "Paf": ("nba", "football"), "Kirolbet": ("nba",),
                 "DAZN Bet": ("nba",)}
BOOK_STALE, BOOK_FRESH = timedelta(hours=3), timedelta(minutes=30)


def books_report(now: datetime | None = None) -> None:
    """#estado: «🚨 X lleva 3 h sin cuotas» (una vez) y «✅ X vuelve a dar cuotas» cuando se recupera."""
    now = now or datetime.now(UTC)
    if not (url := _webhook("STATUS")):
        return
    utc = lambda t: t if t.tzinfo else t.replace(tzinfo=UTC)
    with SessionLocal() as s:
        rows = s.execute(select(Odds.bookmaker, Game.sport, func.max(Odds.fetched_at))
                         .join(Game, Game.id == Odds.game_id).group_by(Odds.bookmaker, Game.sport)).all()  # fmt: skip
        last = {(b, sp): utc(t) for b, sp, t in rows}
        # lo que traen las demás, solo de partidos en las próximas 24 h: todas las casas los cubren (Kirolbet, 48 h)
        soon = s.execute(select(Odds.bookmaker, Game.sport).join(Game, Game.id == Odds.game_id)
                         .where(Odds.fetched_at > now - BOOK_FRESH, Game.start_time.between(now, now + timedelta(hours=24)))
                         .distinct()).all()  # fmt: skip
        down = set(s.scalars(select(AlertSent.key).where(AlertSent.key.like("books:down:%"))))
        for book, sports in WATCHED_BOOKS.items():
            mine = max((t for (b, sp), t in last.items() if b == book and sp in sports), default=None)
            others = any(b != book and sp in sports for b, sp in soon)
            key = f"books:down:{book}"
            if key not in down and others and (mine is None or mine < now - BOOK_STALE):
                since = f"desde las {mine.astimezone(MADRID):%H:%M del %d/%m}" if mine else "desde hace tiempo"
                embed = {"title": f"🚨 {book} lleva más de 3 h sin cuotas", "color": 0xE74C3C,
                         "description": f"No llegan cuotas nuevas de {book} {since} (hora de Madrid), y las demás casas sí traen. "
                                        "Puede que su web haya cambiado o que no nos deje leerla."}  # fmt: skip
                if discord.send(url, [embed]):
                    _store(s, "STATUS", [key])
            elif key in down and mine and mine > now - BOOK_FRESH and discord.send(
                url, [{"title": f"✅ {book} vuelve a dar cuotas", "color": 0x2ECC71}]
            ):
                s.execute(delete(AlertSent).where(AlertSent.key == key))
                s.commit()

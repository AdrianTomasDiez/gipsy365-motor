"""API de la web estilo Outlier: tabla de props, insights, picks del día e historial de la banca."""

import logging
import math
import time
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from bet321 import links, odds_api, tracking
from bet321.analysis.value import SPANISH_BOOKS
from bet321.db import SessionLocal
from bet321.models import Game, PickLog, Player, PlayerGameStats, Team
from bet321.notify.alerts import matchday
from bet321.notify.images import nba_photo_url, team_logo_url
from bet321.picks import _prop_rows, find_team_picks, prop_rows, stars_missing, team_insight_cards
from bet321.players_api import SessionDep

router = APIRouter(prefix="/api")
Sport = Literal["nba", "football"]
TTL = 600  # s: analizar todas las props tarda varios segundos y las cuotas cambian cada pocas horas
WINDOW = timedelta(days=2)
_cache: dict[str, tuple[float, list[dict]]] = {}
_index: dict[str, tuple] = {}  # deporte -> (la tabla de _cache, por clave, por partido, jugador y mercado)
log = logging.getLogger(__name__)


def _key(a: dict) -> str:
    return f"{a['game']['id']}:{a['player']['id']}:{a['market']}:{a['line']:g}:{a['side']}"


def _compute(session, name: str) -> list[dict]:
    """Calcula y guarda en la caché la tabla de props de un deporte ("nba", "football"), los picks de equipo ("team")
    o las tarjetas de equipo de Insights ("cards:nba", "cards:football")."""
    if name == "team":
        rows = find_team_picks(session)
    elif name.startswith("cards:"):
        rows = team_insight_cards(session, name[6:], WINDOW)
    else:
        # "PICK" solo en los ya publicados y nunca en el VIP: marcar los que cumplen la regla lo enseñaba gratis (27/12)
        sent = set(session.execute(select(PickLog.game_id, PickLog.player_id, PickLog.market, PickLog.line, PickLog.side)
                                   .where(PickLog.result.is_(None), PickLog.vip.is_not(True))).tuples())  # fmt: skip
        rows = [a | {"key": _key(a), "is_pick": (a["game"]["id"], a["player"]["id"], a["market"], a["line"], a["side"]) in sent}
                for a, _ in prop_rows(session, name, WINDOW)]
    _cache[name] = (time.monotonic(), rows)
    return rows


def _rows(session, name: str) -> list[dict]:
    hit = _cache.get(name)
    if hit and time.monotonic() - hit[0] < TTL:
        return hit[1]
    return _compute(session, name)


def warm_forever() -> None:
    """Hilo del backend: rehace las tablas antes de que caduquen, así ninguna visita espera."""
    while True:
        for name in ("nba", "football", "team", "cards:nba", "cards:football"):
            try:
                with SessionLocal() as s:
                    _compute(s, name)
            except Exception:  # una base a medio bajar no tumba el hilo: se reintenta en la siguiente vuelta
                log.exception("Cache warm-up failed (%s)", name)
        time.sleep(TTL / 2)


def _game(g: dict) -> dict:
    return {"id": g["id"], "sport": g["sport"], "league": g["league"], "start_time": g["start_time"],
            "home": g["home"], "away": g["away"]}  # fmt: skip


def _row(a: dict) -> dict:
    """Fila ligera de la tabla (sin partidos ni frases)."""
    opp = a["opponent"]
    return {
        "key": a["key"], "game": _game(a["game"]), "player": a["player"], "market": a["market"], "stat": a["stat"],
        "line": a["line"], "side": a["side"], "label": a["label"], "bookmaker": a["bookmaker"], "price": a["price"],
        "implied": a["implied"], "prob": a["prob"], "edge": a["edge"], "is_pick": a["is_pick"], "books": a.get("books", []),
        "opponent": opp and {"name": opp["name"], "rank": opp["rank"], "of": opp["of"]},
        "rates": {k: [h, n] for k, h, n in a["rates"]}, "average": a["average"], "strip": a["strip"],
    }  # fmt: skip


def _main_lines(rows: list[dict]) -> list[dict]:
    """Por jugador y mercado, la línea más equilibrada (cuota del over más cerca de 2), como la línea principal."""
    best = {}
    for a in rows:
        k = (a["game"]["id"], a["player"]["id"], a["market"])
        score = abs(math.log(a["price"] / 2))
        if a["side"] == "over" and (k not in best or score < best[k][0]):
            best[k] = (score, a["line"])
    return [a for a in rows if (a["game"]["id"], a["player"]["id"], a["market"]) in best
            and a["line"] == best[(a["game"]["id"], a["player"]["id"], a["market"])][1]]  # fmt: skip


@router.get("/props")
def list_props(session: SessionDep, sport: Sport = "nba", alt_lines: bool = False):
    rows = _rows(session, sport)
    return [_row(a) for a in (rows if alt_lines else _main_lines(rows))]


@router.get("/props/{key}")
def prop_detail(session: SessionDep, key: str, sport: Sport = "nba"):
    rows = _rows(session, sport)
    if _index.get(sport, (None,))[0] is not rows:  # la tabla ha cambiado: el índice también
        by_key, by_market = {}, defaultdict(list)
        for r in rows:
            by_key[r["key"]] = r
            by_market[(r["game"]["id"], r["player"]["id"], r["market"])].append(r)
        _index[sport] = rows, by_key, by_market
    _, by_key, by_market = _index[sport]
    if (a := by_key.get(key)) is None:
        raise HTTPException(404, "Prop not found")
    others = [{"line": r["line"], "side": r["side"], "price": r["price"], "bookmaker": r["bookmaker"], "key": r["key"]}
              for r in by_market[(a["game"]["id"], a["player"]["id"], a["market"])]]  # fmt: skip
    return _row(a) | {
        "median": a["median"], "insights": a["cards"], "alternatives": a["alternatives"],
        "pros": a.get("pros", []), "cons": a.get("cons", []),
        "games": a["games"][:20], "lines": sorted(others, key=lambda o: (o["line"], o["side"])),
    }  # fmt: skip


@router.get("/insights")
def list_insights(session: SessionDep, sport: Sport = "nba", min_rate: float = 0.7):
    """Una tarjeta por frase con acierto ≥ min_rate, de las líneas principales y de los equipos; las de más acierto
    y más partidos primero."""
    cards = [c | {"game": _game(c["game"])} for c in _rows(session, f"cards:{sport}")
             if c["n"] >= 5 and c["hits"] / c["n"] >= min_rate]  # fmt: skip
    for a in _main_lines(_rows(session, sport)):
        for c in a["cards"]:
            if c["n"] >= 5 and c["hits"] / c["n"] >= min_rate:
                cards.append({"key": a["key"], "game": _game(a["game"]), "player": a["player"], "market": a["market"],
                              "label": a["label"], "price": a["price"], "bookmaker": a["bookmaker"], "split": c["split"],
                              "text": c["text"], "hits": c["hits"], "n": c["n"], "strip": c["strip"], "books": a.get("books", []), "prob": a["prob"]})  # fmt: skip
    cards.sort(key=lambda c: (-c["hits"] / c["n"], -c["n"]))
    return cards[:300]


def _espn(session, p: dict) -> dict | None:
    """Ids de ESPN para que el navegador siga el pick en directo; en fútbol, también la liga (va en la URL de ESPN).
    Picks de equipo: sin jugador y con la apuesta tal cual (mercado, lado y línea de la casa) para calcularla con el marcador."""
    event = (p["game"].get("external_ids") or {}).get("espn")
    if not event:
        return None
    league = {"league": p["game"]["league"]} if p["game"]["sport"] == "football" else {}
    if not p["player"]:
        return {"event": event, "player": None, "bet": {"market": p["market"], "side": p.get("bet_side"), "line": p.get("bet_line")}} | league
    player = session.get(Player, p["player"]["id"])
    espn_id = player and (player.external_ids or {}).get("espn")
    return {"event": event, "player": espn_id} | league if espn_id else None


def _sent_row(session, lg: PickLog, rows: list[dict]) -> dict:
    """La fila de análisis de un pick enviado (la de la caché, si sigue ahí) o una mínima con lo que guarda PickLog."""
    a = next((r for r in rows if r["game"]["id"] == lg.game_id and (r["player"] or {}).get("id") == lg.player_id
              and r["market"] == lg.market and r.get("bet_side") == lg.side and r.get("bet_line") == lg.line), None)  # fmt: skip
    if a:
        return a
    player = lg.player_id and session.get(Player, lg.player_id)
    return {"player": player and {"id": player.id, "name": player.name}, "market": lg.market, "title": None if player else lg.title,
            "label": (player and lg.title.partition(" · ")[2]) or lg.bet or lg.title, "stat": lg.stat or "v", "side": lg.side, "line": lg.line, "bet_side": lg.side,
            "bet_line": lg.line, "implied": 1 / lg.price, "prob": lg.prob, "prudent_prob": lg.prudent_prob,
            "edge": lg.prob - 1 / lg.price, "rates": {}, "insights": [], "alternatives": [], "strip": None,
            "pros": [], "cons": []}  # fmt: skip


def _gone_rows(session, sent: list[tuple[dict, PickLog]]) -> list[dict]:
    """El análisis de los picks de jugador cuya línea ya no da ninguna casa, con la cuota a la que se publicaron: sin él,
    su ficha salía sin rachas ni razones (24/12). sent: (partido, pick)."""
    listed = {a["key"] for sport in {lg.sport for _, lg in sent} for a in _rows(session, sport)}
    markets = []
    for game, lg in sent:
        a = _sent_row(session, lg, [])
        if _key(a | {"game": game}) not in listed:
            side = {"side": lg.side, "label": a["label"], "prices": [], "best": {"bookmaker": lg.bookmaker, "price": lg.price}}
            markets.append((game, {"market": lg.market, "player": a["player"], "line": lg.line, "sides": [side]}))
    return [a for a, _ in _prop_rows(session, None, WINDOW, markets)] if markets else []


@router.get("/picks")
def todays_picks(session: SessionDep):
    """Los picks enviados a Discord de partidos sin empezar, con la cuota y la hora a la que se publicaron (`sent`) y la
    cuota de ahora en cada casa con la hora en que se comprobó (`books`). Los que han perdido valor o línea no se quitan
    (18/12): llevan `withdrawn` con lo que paga ahora su casa (`price` None: ya no tiene la línea) y si es por
    las bajas de su equipo (`injuries`)."""
    now = datetime.now(UTC)
    found = session.execute(odds_api._games_query().join(PickLog, PickLog.game_id == Game.id).add_columns(PickLog)
                            .where(PickLog.result.is_(None), Game.start_time > tracking._naive(now))).all()  # fmt: skip
    out = []
    # picks de equipo que ya no pasan los filtros (la cuota se movió): su análisis aparte, para que la ficha no salga vacía
    team_rows = _rows(session, "team")
    wanted = {(lg.game_id, lg.market, lg.side, lg.line) for *_, lg in found if not lg.player_id}
    if wanted:
        team_rows = team_rows + find_team_picks(session, wanted=wanted)
    found = [(odds_api._game(g, home, away), lg) for g, home, away, lg in found]
    gone_rows = _gone_rows(session, [(game, lg) for game, lg in found if lg.player_id])
    stars = stars_missing(session, [lg for _, lg in found if lg.withdrawn_at])
    for game, lg in found:
        a = _sent_row(session, lg, _rows(session, lg.sport) + gone_rows if lg.player_id else team_rows)
        bet = {"game": game, "player": a["player"], "market": lg.market, "side": lg.side, "line": lg.line,
               "bookmaker": lg.bookmaker}  # la apuesta tal cual se envió, para buscar sus cuotas de ahora
        withdrawn = {"price": tracking.price_now(session, lg, now), "star": stars.get(lg.id, (None,))[0]} if lg.withdrawn_at else None
        gone = withdrawn and withdrawn["price"] is None  # su última cuota en esa casa ya no existe: ni cuota ni enlace
        out.append({
            "id": lg.id, "game": _game(game), "player": a["player"], "title": a.get("title"), "market": lg.market,
            "label": a["label"], "bookmaker": lg.bookmaker, "price": lg.price, "implied": a["implied"],
            "prob": a["prob"], "edge": a["edge"],
            # la mínima con la que se publicó (la de Discord), no la del análisis de ahora
            "prudent_prob": lg.prudent_prob if lg.prudent_prob is not None else a.get("prudent_prob"),
            "rates": {k: [h, n] for k, h, n in a["rates"]},
            "insights": a.get("insights", []), "alternatives": a["alternatives"], "strip": a.get("strip"),
            "pros": a.get("pros", []), "cons": a.get("cons", []), "team_rates": a.get("team_rates"),
            "key": lg.player_id and a.get("key"), "units": lg.units, "stat": a["stat"], "side": a["side"],
            "stake": tracking.euros_for(session, tracking.OWNER, lg.units, now) or 0.0,  # lo que serían tus euros
            "sent": {"bookmaker": lg.bookmaker, "price": lg.price, "at": lg.sent_at.replace(tzinfo=UTC).isoformat()},
            "url": None if gone else links.pick_url(session, bet), "line": a.get("line"), "espn": _espn(session, a | {"game": game}),
            "books": links.pick_books(session, bet, [b for b in SPANISH_BOOKS if not (gone and b == lg.bookmaker)]),
            "withdrawn": withdrawn,
            "vip": bool(lg.vip),
        })  # fmt: skip
    return out


LIVE_WINDOW = timedelta(hours=12)


@router.get("/live")
def live(session: SessionDep):
    """Página «En directo»: los partidos de las 12 h de antes y las 12 h de después que se pueden seguir en ESPN, y sus picks.
    /api/picks deja de dar un pick en cuanto empieza su partido; aquí siguen, con su resultado cuando lo tengan. El marcador
    y las estadísticas no van: los pide el navegador a ESPN."""
    now = datetime.now(UTC)
    since, until = tracking._naive(now - LIVE_WINDOW), tracking._naive(now + LIVE_WINDOW)
    rows = session.execute(odds_api._games_query().where(Game.start_time.between(since, until))).all()
    games = {g.id: odds_api._game(g, home, away) for g, home, away in rows if (g.external_ids or {}).get("espn")}
    out = []
    for lg in session.scalars(select(PickLog).where(PickLog.game_id.in_(games)).order_by(PickLog.sent_at)):
        game = games[lg.game_id]
        a = _sent_row(session, lg, [])
        out.append({"id": lg.id, "game": _game(game), "player": a["player"], "title": a["title"], "market": lg.market,
                    "label": a["label"], "stat": a["stat"], "side": lg.side, "line": lg.line, "bookmaker": lg.bookmaker,
                    "price": lg.price, "units": lg.units, "result": lg.result, "vip": bool(lg.vip),
                    "espn": _espn(session, a | {"game": game})})  # fmt: skip
    return {"games": list(games.values()), "picks": out}


def _archive(session, logs: list[PickLog]) -> dict[int, dict]:
    """Lo que necesita el historial de la web para agrupar cada pick y abrir su ficha: la jornada (la misma de los resúmenes de Discord
    y X), el partido con su marcador, el jugador y su equipo en ese partido (null: la apuesta es de los dos)."""
    games = {g.id: (g, h, a) for g, h, a in session.execute(odds_api._games_query().join(PickLog, PickLog.game_id == Game.id).distinct())}
    players = {p.id: p for p in session.scalars(select(Player).join(PickLog, PickLog.player_id == Player.id).distinct())}
    played = {(p, g): t for p, g, t in session.execute(select(PlayerGameStats.player_id, PlayerGameStats.game_id, PlayerGameStats.team_id).join(
        PickLog, (PickLog.player_id == PlayerGameStats.player_id) & (PickLog.game_id == PlayerGameStats.game_id)))}  # fmt: skip
    out = {}
    for lg in logs:
        g, home, away = games[lg.game_id]
        player = players.get(lg.player_id)
        side = {"home": home.id, "away": away.id}.get(lg.side)
        team = played.get((lg.player_id, lg.game_id), player.team_id) if player else side  # si no jugó, su equipo de ahora
        out[lg.id] = {
            "day": matchday(g.start_time).isoformat(), "market": lg.market, "label": player and lg.title.partition(" · ")[2] or None,
            "player": player and {"id": player.id, "name": player.name}, "team": team if team in (home.id, away.id) else None,
            "game": _game(odds_api._game(g, home, away)) | {"score": None if g.home_score is None else [g.home_score, g.away_score],
                                                            "espn": (g.external_ids or {}).get("espn")},
        }  # fmt: skip
    return out


@router.get("/bankroll")
def bankroll(session: SessionDep):
    """Banca, balance y el historial de picks enviados (los más nuevos primero)."""
    owner = tracking.OWNER  # la web es la del dueño: su banca y sus apuestas
    logs = list(session.scalars(select(PickLog).order_by(PickLog.sent_at.desc())))  # todos: la gráfica tiene que acabar en el total de unidades
    mine = {lg.id: bet for bet, lg in session.execute(tracking._bets(session, owner))}
    archive = _archive(session, logs)
    bank, series = tracking.START_BANK, [{"date": None, "bank": tracking.START_BANK}]
    for lg in sorted((lg for lg in logs if lg.settled_at and lg.id in mine), key=lambda lg: lg.settled_at):
        bank += tracking.euros_profit(mine[lg.id], lg)
        series.append({"date": lg.settled_at.replace(tzinfo=UTC).isoformat(), "bank": round(bank, 2)})
    return {
        "summary": tracking.summary(session, user=owner), "system": tracking.summary(session),
        "start": tracking.START_BANK, "series": series,
        "picks": [{"id": lg.id, "sent_at": lg.sent_at.replace(tzinfo=UTC).isoformat(), "sport": lg.sport, "title": lg.bet or lg.title,
                   "bookmaker": lg.bookmaker, "price": lg.price, "prob": lg.prob, "units": lg.units,
                   "stake": mine[lg.id].stake if lg.id in mine else 0.0, "result": lg.result, "value": lg.value,
                   "profit": tracking.euros_profit(mine[lg.id], lg) if lg.id in mine and lg.result else None,
                   "close_price": lg.close_price, "clv": lg.price_clv, "placed": lg.id in mine,
                   "vip": bool(lg.vip)} | archive[lg.id] for lg in logs],  # fmt: skip
    }


@router.get("/clv-health")
def clv_health(session: SessionDep):
    """Página "Salud" de la web: CLV y unidades por casa, mercado y tamaño del pick."""
    return tracking.health(session)


@router.get("/media")
def media(session: SessionDep):
    """Escudos, fotos de los jugadores (NBA: ESPN; fútbol: la de TheSportsDB guardada) y, en fútbol, foto por id de ESPN
    (las alineaciones en directo vienen con ids de ESPN)."""
    teams = list(session.scalars(select(Team)))
    nba = {t.id for t in teams if t.sport == "nba"}
    players, by_espn = {}, {}
    for p in session.scalars(select(Player)):
        ids = p.external_ids or {}
        if p.team_id in nba and ids.get("espn"):
            players[p.id] = nba_photo_url(ids["espn"])
        elif ids.get("photo"):
            players[p.id] = ids["photo"]
            if ids.get("espn"):
                by_espn[ids["espn"]] = ids["photo"]
    return {"teams": {t.id: url for t in teams if (url := team_logo_url(t))}, "players": players, "football_espn": by_espn}

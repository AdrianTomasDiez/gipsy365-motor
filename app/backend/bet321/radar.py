"""Radar: props que serían pick si su cuota sube un poco en Winamax, LeoVegas o Paf (las casas que el Worker puede
mirar gratis). En cada pasada se le manda la lista al Worker de Cloudflare con la cuota a la que cada uno pasa a ser
pick; el Worker las mira cada minuto y, si alguna llega, lanza una pasada sin esperar a la siguiente (cada 15 min).
El Worker solo avisa: el que decide si es pick sigue siendo el motor, con todos sus filtros.
"""

import logging
from datetime import UTC

from sqlalchemy import select

from bet321 import picks
from bet321.analysis import insights
from bet321.collectors import kambi, winamax
from bet321.db import SessionLocal
from bet321.models import Game, Odds
from bet321.notify import worker
from bet321.odds_api import _latest

log = logging.getLogger(__name__)

WATCH = ("Winamax", "LeoVegas", "Paf")
NEAR = 1.15  # solo los que necesitan como mucho un 15 % más de cuota: los demás casi nunca llegan en 15 min
MAX = 40  # el Worker gratis tiene poca CPU por minuto


def need_price(a: dict, n_games: int, book: str, price: float) -> float | None:
    """La cuota más baja (de 0,01 en 0,01, hasta price * NEAR) a la que el análisis sería pick en esa casa.
    La prob. del modelo se acerca a la de la casa (insights.probability): con otra cuota cambia, y se recalcula."""
    n = min(n_games, 20)
    p = round(price + 0.01, 2)
    while p <= price * NEAR:
        prob = a["prob"] + insights.SHRINK * (1 / p - 1 / a["price"]) / (n + insights.SHRINK)
        if picks.is_pick({**a, "price": p, "bookmaker": book, "prob": prob, "edge": prob - 1 / p}, n_games):
            return p
        p = round(p + 0.01, 2)
    return None


def _spec(o: Odds, game: Game, player: str | None) -> dict | None:
    """Cómo encuentra el Worker esa cuota: el mercado en Winamax (como alerts._wx) o la apuesta en Kambi (alerts._kb)."""
    if o.bookmaker == winamax.BOOKMAKER:
        match = (game.external_ids or {}).get("winamax")
        markets = [mid for (sport, mid), key in winamax.MARKETS.items() if sport == game.sport and key == o.market]
        return match and markets and {"wx": {"match": match, "markets": markets, "kind": o.market, "side": o.side,
                                             "line": o.line, "player": player}}  # fmt: skip
    code = next((c for c, book in kambi.BOOKS.items() if book == o.bookmaker), None)
    if not code or not o.ref:
        return None
    offer, outcome, line = o.ref.split(":")
    return {"kb": {"book": code, "name": o.bookmaker, "offer": offer, "outcome": outcome,
                   "line": None if line == "None" else int(line)}}  # fmt: skip


def candidates(session) -> list[dict]:
    """[{kickoff (ms), need, wx o kb, label}] de los más cerca de ser pick primero."""
    rows = [(a, n) for a, n in picks.prop_rows(session) if not picks.is_pick(a, n)]
    if not rows:
        return []
    games = {g.id: g for g in session.scalars(select(Game).where(Game.id.in_({a["game"]["id"] for a, _ in rows})))}
    prices = {}
    for o, _ in _latest(session, Odds.game_id.in_(games), Odds.bookmaker.in_(WATCH)):
        key = (o.game_id, o.market, o.player_id, o.line, o.side, o.bookmaker)
        if o.player_id and (key not in prices or o.price > prices[key].price):  # logro y 2 vías: la mejor
            prices[key] = o
    out = []
    for a, n in rows:
        g = games[a["game"]["id"]]
        for book in WATCH:
            o = prices.get((g.id, a["market"], a["player"]["id"], a["line"], a["side"], book))
            if not o or not (need := need_price(a, n, book, o.price)) or not (spec := _spec(o, g, a["player"]["name"])):
                continue
            kickoff = int(g.start_time.replace(tzinfo=UTC).timestamp() * 1000)
            label = f"{a['player']['name']} {a['market']} {a['side']} {a['line']} {book} {o.price}→{need}"
            out.append((need / o.price, {"kickoff": kickoff, "need": need, "label": label, **spec}))
    return [c for _, c in sorted(out, key=lambda x: x[0])[:MAX]]


def send() -> int:
    """En cada pasada: la lista nueva al Worker (sustituye a la de antes). Devuelve cuántos vigila."""
    # shortcut: prop_rows se calcula otra vez (ya lo hizo find_picks); cachearlo si la pasada se hace lenta
    with SessionLocal() as s:
        found = candidates(s)
    if worker.radar(found):
        log.info("Radar: %d candidates", len(found))
    return len(found)

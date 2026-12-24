"""Cuotas de DAZN Bet (España) desde el websocket público de su web (SockJS + STOMP): sin clave ni cookies.

Lee la NBA de las próximas 72 h: ganador, hándicap, totales (y por equipo) y props de jugador
(puntos, rebotes, asistencias, triples, PRA, robos, tapones). Solo referencia: no va en SPANISH_BOOKS.
Cada canal ("eventmaplivedocl1", "eventlivedocl1", "marketlivedocl1") solo sirve sus propios destinos,
así que una pasada abre tres conexiones, una detrás de otra. No hay destino "todas las cuotas de un
partido": la web se suscribe mercado a mercado (`markets/<id>`), y aquí igual pero solo a los que guardamos.
El servidor solo acepta GET por HTTP (CloudFront), así que los transportes xhr de SockJS no sirven: websocket.
"""

import base64
import gzip
import json
import logging
import os
import random
import string
import time
from collections import Counter
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from websockets.exceptions import WebSocketException
from websockets.sync.client import connect

from bet321.collectors.odds import _name_key, store_odds_snapshot
from bet321.collectors.oddspapi import same_team
from bet321.db import SessionLocal
from bet321.models import Game, Player, Team

log = logging.getLogger(__name__)

BOOK = "DAZN Bet"
WS = "wss://sb-pp-esfe.daznbet.es/{channel}/livedoc/{server}/{session}/websocket"
HEADERS = {"Origin": "https://sb-pp-esfe.daznbet.es"}
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
NBA = "U-1938"  # id de la competición
HOURS = 72
CHUNK = 50  # suscripciones por mensaje; entre mensajes, una pausa
PAUSE = 0.2
WAIT = 8.0  # s máximos esperando las respuestas de un lote
MARKETS = {  # taxonomía de DAZN (solo partido completo con prórroga, "FLGMOT") -> el nuestro
    "WINNER2": "h2h", "HANDICAP2": "spreads", "TOTALS-OU": "totals",
    "TOTALS-OU-1": "team_totals_home", "TOTALS-OU-2": "team_totals_away",
    "TOTALS-OU-PT": "player_points", "TOTALS-OU-REBOUND": "player_rebounds", "TOTALS-OU-ASSIST": "player_assists",
    "TOTALS-OU-3PT": "player_threes", "POINT-AS-REB": "player_points_rebounds_assists",
}  # fmt: skip
PLAYER_STAT = {"STEAL": "player_steals", "BLK": "player_blocks"}  # "TOTALS-OU-PLA": según scoreType
SIDES = {"HOME": "home", "AWAY": "away", "DRAW": "draw", "OVER": "over", "UNDER": "under"}


def _market(m: dict) -> str | None:
    """Entrada de eventmarketsmap (o taxonomía de un mercado) -> nuestro mercado, o None si no lo guardamos."""
    if m.get("period") != "FLGMOT":
        return None  # fuera cuartos, mitades y "tiempo regular" sin prórroga
    if m.get("type") == "TOTALS-OU-PLA":
        return PLAYER_STAT.get(m.get("scoreType"))
    return MARKETS.get(m.get("type"))


def frames(raw: str) -> list[tuple[str, str, object]]:
    """Mensaje SockJS ("a[...]") -> [(comando STOMP, destino, cuerpo JSON)]; descomprime gzip+base64."""
    if not raw.startswith("a"):
        return []  # "o" (abierto), "h" (latido), "c" (cerrado)
    out = []
    for f in json.loads(raw[1:]):
        head, _, body = f.partition("\n\n")
        lines = head.split("\n")
        hdr = dict(line.split(":", 1) for line in lines[1:] if ":" in line)
        body = body.rstrip("\x00")
        if hdr.get("is-compressed") == "true":
            body = gzip.decompress(base64.b64decode(body)).decode()
        out.append((lines[0], hdr.get("destination", ""), json.loads(body) if body.startswith(("[", "{")) else body))
    return out


def _value(patch) -> object:
    """Primer mensaje de una suscripción: JSON Patch con la foto completa en op "add" path ""."""
    for op in patch if isinstance(patch, list) else []:
        if op.get("op") in ("add", "replace") and op.get("path") == "":
            return op["value"]
    return None


def _fetch(channel: str, dests: list[str]) -> dict[str, object]:
    """Abre UNA conexión al canal, se suscribe a los destinos por lotes y devuelve {destino: foto}. Siempre cierra."""
    rand = "".join(random.choices(string.ascii_lowercase + string.digits, k=8))
    url = WS.format(channel=channel, server=random.randint(100, 999), session=rand)
    headers = HEADERS
    if os.environ.get("WINAMAX_VIA_WORKER") == "1":  # en la nube (EE. UU.) DAZN rechaza la conexión: puente del Worker
        path = url.removeprefix("wss://sb-pp-esfe.daznbet.es/")
        url = os.environ["WORKER_URL"].replace("https://", "wss://", 1) + "/dazn?path=" + path
        headers = {"Authorization": f"Bearer {os.environ['WORKER_KEY']}"}
    out: dict[str, object] = {}
    with connect(url, open_timeout=10, close_timeout=3, additional_headers=headers, user_agent_header=UA, max_size=2**24) as ws:
        ws.recv(timeout=10)  # "o"
        ws.send(json.dumps(["CONNECT\naccept-version:1.1,1.0\nheart-beat:0,0\n\n\x00"]))
        if not any(cmd == "CONNECTED" for cmd, _, _ in frames(ws.recv(timeout=10))):
            raise WebSocketException("STOMP CONNECT refused")
        for i in range(0, len(dests), CHUNK):
            batch = dests[i : i + CHUNK]
            ws.send(json.dumps([f"SUBSCRIBE\nid:s{i + n}\ndestination:{d}\nX-Lang:es\n\n\x00" for n, d in enumerate(batch)]))
            end = time.monotonic() + WAIT
            while any(d not in out for d in batch) and (left := end - time.monotonic()) > 0:
                try:
                    raw = ws.recv(timeout=left)
                except TimeoutError:
                    break
                for cmd, dest, body in frames(raw):
                    if cmd == "ERROR":
                        raise WebSocketException(f"STOMP error: {body}")
                    if cmd == "MESSAGE" and dest not in out:
                        out[dest] = _value(body)
            time.sleep(PAUSE)
    return out


def market_rows(market: dict) -> list[dict]:
    """Mercado de DAZN (`markets/<id>`) -> filas de Odds sin game_id/fetched_at/bookmaker; "player" es el nombre o None."""
    kind = _market(market.get("taxonomy") or {})
    if kind is None or market.get("status") != "OFFERED" or market.get("tradeStatus") != "TRADABLE":
        return []
    player = None
    if kind.startswith("player_"):
        last, _, first = (market.get("properties") or {}).get("playerName", "").partition(", ")
        player = f"{first} {last}".strip()  # "Miller, Brandon" -> "Brandon Miller"
        if not player:
            return []
    rows = []
    for sel in (s for group in market.get("selections", []) for s in group):
        side, dec = SIDES.get(sel.get("side")), (sel.get("price") or {}).get("dec")
        if side is None or sel.get("status") != "OFFERED" or not dec or float(dec) <= 1:
            continue
        line = sel.get("line")
        if kind == "h2h":
            line = None
        elif kind == "spreads":
            line = line if side == "home" else -line  # nuestra línea es la del local
        elif side not in ("over", "under"):
            continue
        rows.append({"market": kind, "side": side, "line": line, "price": float(dec), "player": player,
                     "ref": f"{market['id']}:{sel.get('id')}"})  # fmt: skip
    return rows


def _link(s, home: str, away: str, start: datetime) -> Game | None:
    teams = {t.id: t.name for t in s.scalars(select(Team).where(Team.sport == "nba"))}
    best, score = None, 0
    for g in s.scalars(select(Game).where(Game.sport == "nba", Game.start_time.between(
            (start - timedelta(hours=12)).replace(tzinfo=None), (start + timedelta(hours=12)).replace(tzinfo=None)))):  # fmt: skip
        h, a = same_team(home, teams[g.home_team_id]), same_team(away, teams[g.away_team_id])
        if h and a and h + a > score:
            best, score = g, h + a
    return best


def fetch_nba(now: datetime | None = None) -> list[tuple[dict, list[dict]]]:
    """[(evento, [mercado])] de los partidos NBA no empezados de las próximas 72 h. Lanza si falla la conexión."""
    now = now or datetime.now(UTC)
    emap = _fetch("eventmaplivedocl1", ["eventmap/upcomingBKB"]).get("eventmap/upcomingBKB") or {}
    ids = [e["id"] for e in (emap.get("events") or {}).values() if e.get("competitionId") == NBA
           and now < datetime.fromisoformat(e["anticipated"]["startTime"]) < now + timedelta(hours=HOURS)]  # fmt: skip
    if not ids:
        return []
    docs = _fetch("eventlivedocl1", [f"{k}/{i}" for i in ids for k in ("events", "eventmarketsmap")])
    events, wanted = {}, []
    for i in ids:
        ev, mmap = docs.get(f"events/{i}"), docs.get(f"eventmarketsmap/{i}")
        if not isinstance(ev, dict) or not isinstance(mmap, dict) or ev.get("status") != "OFFERED":
            continue
        if ((ev.get("result") or {}).get("currentPeriod") or {}).get("id", "NOTSTARTED") != "NOTSTARTED":
            continue  # ya empezado
        events[i] = ev
        wanted += [m["id"] for m in mmap.values() if _market(m)]
    markets = _fetch("marketlivedocl1", [f"markets/{m}" for m in wanted]) if wanted else {}
    by_event: dict[str, list[dict]] = {i: [] for i in events}
    for m in markets.values():
        if isinstance(m, dict) and m.get("eventId") in by_event:
            by_event[m["eventId"]].append(m)
    return [(events[i], by_event[i]) for i in events]


def teams_of(event: dict) -> tuple[str, str] | None:
    """(local, visitante) por participantSide 1/2."""
    side = {p.get("participantTeamData", {}).get("participantSide"): p["name"] for grp in event.get("participants", []) for p in grp}
    return (side[1], side[2]) if 1 in side and 2 in side else None


def fetch() -> tuple[list[tuple[dict, list[dict]]], datetime]:
    """Baja la NBA de DAZN Bet sin tocar la base. Si falla, avisa y no devuelve nada (no tumba la pasada)."""
    fetched_at = datetime.now(UTC)
    try:
        return fetch_nba(fetched_at), fetched_at
    except (OSError, TimeoutError, WebSocketException, ValueError) as e:
        log.warning("DAZN Bet: %s: %s", type(e).__name__, e)
        return [], fetched_at


def store(data: list[tuple[dict, list[dict]]], fetched_at: datetime) -> dict:
    """Guarda las cuotas de los partidos que tenemos."""
    counts, unknown = Counter(), set()
    with SessionLocal() as s:
        players = {_name_key(p.name): p.id for p, sport in s.execute(
            select(Player, Team.sport).outerjoin(Team, Team.id == Player.team_id)) if sport in (None, "nba")}  # fmt: skip
        items = []
        for ev, markets in data:
            teams = teams_of(ev)
            start = datetime.fromisoformat(ev["anticipated"]["startTime"])
            game = _link(s, *teams, start) if teams else None
            if game is None:
                unknown.add(ev.get("name", ev["id"]))
                continue
            if (game.external_ids or {}).get("daznbet") != ev["id"]:
                game.external_ids = (game.external_ids or {}) | {"daznbet": ev["id"]}
            for m in markets:
                for r in market_rows(m):
                    name = r.pop("player")
                    if name is not None:
                        r["player_id"] = players.get(_name_key(name))
                        if r["player_id"] is None:
                            continue
                    items.append((game.id, {"bookmaker": BOOK, **r}))
                    counts[BOOK] += 1
        store_odds_snapshot(s, fetched_at, items)
        s.commit()
    if unknown:
        log.info("DAZN Bet: %d events without a game: %s", len(unknown), sorted(unknown)[:10])
    log.info("DAZN Bet: rows %s", dict(counts))
    return dict(counts)

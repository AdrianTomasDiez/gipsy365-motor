"""Cuotas de Kirolbet (España) para la NBA, leídas de su web (HTML, como Winamax): sin clave y sin límite mensual.

Lee los partidos de las próximas 48 h: ganador, hándicap, total de puntos y props de jugador (puntos, rebotes,
asistencias, triples, robos, tapones). Las props vienen de dos formas: "más/menos (N)" con las dos cuotas, y
escaleras "+N" (solo "más de N"). Responde también desde GitHub Actions (EE. UU.), probado el 06/12/2026.
"""

import html
import logging
import re
import time
from collections import Counter
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
from sqlalchemy import select

from bet321.collectors.kambi import _link
from bet321.collectors.odds import SUFFIXES, _name_key, store_odds_snapshot
from bet321.db import SessionLocal
from bet321.models import Player, Team
from bet321.players_api import _fold

log = logging.getLogger(__name__)

BOOKMAKER = "Kirolbet"
BASE = "https://apuestas.kirolbet.es/esp/Sport"
NBA = 321  # id de la competición NBA en Kirolbet
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
           "Accept-Language": "es-ES,es;q=0.9"}  # fmt: skip
HOURS = 48
MIN_GAP = 1.0  # s entre peticiones: es su web, sin pasarse
MADRID = ZoneInfo("Europe/Madrid")
PLAYER = {  # "Player X" (escalera +N) y "Player X más/menos (N)" -> el nuestro
    "puntos": "player_points", "rebotes": "player_rebounds", "asistencias": "player_assists", "asistencia": "player_assists",
    "triples": "player_threes", "robos": "player_steals", "tapones": "player_blocks",
}  # fmt: skip

_EVENT = re.compile(r'<div class="it_(\d+) apuestas_fut" sport-type="Eve" des="([^"]+)" dt="([^"]+)"')
_MARKET = re.compile(r'<ul market-group-id[^>]*?des="([^"]+)"')
_OUTCOME = re.compile(r'<a class="it_[^"]*" des="([^"]*)"[^>]*>\s*<p[^>]*>\s*<span class="pron">[^<]*</span>\s*<span class="coef">([\d,]+)</span>')
_last_call = 0.0


def _get(url: str) -> str:
    global _last_call
    time.sleep(max(0.0, _last_call + MIN_GAP - time.monotonic()))
    try:
        r = httpx.get(url, headers=HEADERS, timeout=30, follow_redirects=True)
    finally:
        _last_call = time.monotonic()
    r.raise_for_status()
    return r.text


def _num(text: str) -> float:
    return float(text.replace(" ", "").replace(",", "."))


def events(page: str) -> list[dict]:
    """Página de la competición -> [{id, home, away, start (UTC)}] (fuera las apuestas a largo plazo)."""
    out = []
    for eid, des, dt in _EVENT.findall(page):
        home, sep, away = html.unescape(des).partition(" vs. ")
        if sep:
            start = datetime.strptime(dt, "%d/%m/%Y %H:%M:%S").replace(tzinfo=MADRID).astimezone(UTC)
            out.append({"id": eid, "home": home.strip(), "away": away.strip(), "start": start})
    return out


def _player(name: str) -> str:
    """"Herro, Tyler" -> "Tyler Herro"."""
    last, _, first = name.partition(",")
    return f"{first.strip()} {last.strip()}".strip()


def _surname(name: str) -> str:
    """Apellido, sin "Jr." ni "III" (Kirolbet los quita)."""
    words = [w for w in _fold(name).replace(".", "").split() if w not in SUFFIXES]
    return words[-1] if words else ""


def player_id(name: str, exact: dict[str, int], roster: list[tuple[str, int]]) -> int | None:
    """Por nombre exacto; si no, por apellido si solo lo tiene un jugador de los dos equipos del partido
    (Kirolbet dice "Airious Bailey" por Ace Bailey o "Cameron Thomas" por Cam Thomas)."""
    key = _name_key(name)
    if key in exact:
        return exact[key]
    same = [pid for who, pid in roster if _surname(who) == _surname(name)]
    return same[0] if len(same) == 1 else None


def market_rows(page: str, home: str, away: str) -> list[dict]:
    """Página de un partido -> filas de Odds sin game_id/fetched_at/bookmaker; "player" es el nombre o None."""
    rows = []
    starts = [m.start() for m in _MARKET.finditer(page)] + [len(page)]
    for i, m in enumerate(_MARKET.finditer(page)):
        title = html.unescape(m.group(1)).strip()
        outcomes = [(html.unescape(d).strip(), _num(p)) for d, p in _OUTCOME.findall(page, m.end(), starts[i + 1])]
        name, _, who = title.partition(" | ")
        if who and name.startswith("Player "):  # props de jugador
            kind = name.removeprefix("Player ")
            ou = re.fullmatch(r"(\w+) más/menos \(([\d,]+)\)", kind)
            market = PLAYER.get((ou.group(1) if ou else kind).lower())
            if not market:
                continue  # dobles-dobles, triples-dobles...
            for des, price in outcomes:
                side = "over" if des.startswith("+") else "under" if des.startswith("-") and ou else None
                if side:
                    rows.append({"market": market, "side": side, "line": _num(des[1:]), "price": price, "player": _player(who)})
        elif title == "Ganador":
            for des, price in outcomes:
                side = "home" if des == home else "away" if des == away else None
                if side:
                    rows.append({"market": "h2h", "side": side, "line": None, "price": price, "player": None})
        elif re.fullmatch(r"Total Puntos \([\d,]+\)", title):  # solo el del partido (fuera cuartos y mitades)
            for des, price in outcomes:
                side = {"+": "over", "-": "under"}.get(des[:1])
                if side:
                    rows.append({"market": "totals", "side": side, "line": _num(des[1:]), "price": price, "player": None})
        elif re.fullmatch(r"Hándicap \([-+\d,]+\)", title):
            for des, price in outcomes:
                who_, _, line = des.partition(" ")
                if who_ in ("Local", "Visitante") and line:  # nuestra línea es la del local
                    rows.append({"market": "spreads", "side": "home" if who_ == "Local" else "away",
                                 "line": _num(line) if who_ == "Local" else -_num(line), "price": price, "player": None})  # fmt: skip
    best = {}  # la misma línea puede salir en la escalera y en el más/menos: la mejor cuota
    for r in rows:
        key = (r["market"], r["side"], r["line"], r["player"])
        if key not in best or r["price"] > best[key]["price"]:
            best[key] = r
    return list(best.values())


def fetch() -> tuple[list[tuple[dict, str]], datetime]:
    """Baja [(partido, su página)] de la NBA de las próximas HOURS, sin tocar la base."""
    fetched_at, out = datetime.now(UTC), []
    try:
        listed = events(_get(f"{BASE}/Competicion/{NBA}"))
    except httpx.HTTPError as e:
        log.warning("Kirolbet: %s", type(e).__name__)
        return [], fetched_at
    for ev in listed:
        if fetched_at < ev["start"] < fetched_at + timedelta(hours=HOURS):
            try:
                out.append((ev, _get(f"{BASE}/Evento/{ev['id']}")))
            except httpx.HTTPError as e:
                log.warning("Kirolbet event %s: %s", ev["id"], type(e).__name__)
    return out, fetched_at


def store(found: list[tuple[dict, str]], fetched_at: datetime) -> dict:
    """Guarda las cuotas de los partidos que tenemos. Devuelve filas guardadas."""
    counts, unknown, missing = Counter(), set(), set()
    with SessionLocal() as s:
        rows = [(p, sport) for p, sport in s.execute(select(Player, Team.sport).outerjoin(Team, Team.id == Player.team_id))]
        players = {_name_key(p.name): p.id for p, sport in rows if (sport or "nba") == "nba"}
        teams = {}
        for p, _ in rows:
            teams.setdefault(p.team_id, []).append((p.name, p.id))
        for ev, page in found:
            game = _link(s, "nba", {"start": ev["start"].isoformat(), "homeName": ev["home"], "awayName": ev["away"]})
            if game is None:
                unknown.add(f"{ev['home']} vs. {ev['away']}")
                continue
            if (game.external_ids or {}).get("kirolbet") != ev["id"]:
                game.external_ids = (game.external_ids or {}) | {"kirolbet": ev["id"]}
            items, roster = [], teams.get(game.home_team_id, []) + teams.get(game.away_team_id, [])
            for r in market_rows(page, ev["home"], ev["away"]):
                name = r.pop("player")
                if name is not None:
                    r["player_id"] = player_id(name, players, roster)
                    if r["player_id"] is None:
                        counts["sin jugador"] += 1
                        missing.add(name)
                        continue
                items.append((game.id, {"bookmaker": BOOKMAKER, **r}))
                counts[BOOKMAKER] += 1
            store_odds_snapshot(s, fetched_at, items)
        s.commit()
    if unknown:
        log.info("Kirolbet: %d events without a game: %s", len(unknown), sorted(unknown)[:10])
    if missing:
        log.info("Kirolbet: %d players without a match: %s", len(missing), sorted(missing)[:30])
    log.info("Kirolbet: rows %s", dict(counts))
    return dict(counts)

"""Exporta los datos de la web a archivos JSON para la web en la nube (Worker gipsy365-web, app/web).

Cada URL que pide la web (/api/...) se guarda en <dir>/<data_name(url)>; el Worker calcula el mismo nombre y sirve
el archivo. Tu banca personal no sale: solo el historial del sistema.
Uso (en app/backend): uv run python -m bet321.web_export ../web/public/data
"""

import hashlib
import json
import logging
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from fastapi.testclient import TestClient
from sqlalchemy import select

from bet321.db import SessionLocal, engine
from bet321.main import app
from bet321.notify.card import vip_heat
from bet321.models import PlayerGameStats
from bet321.notify import worker

log = logging.getLogger(__name__)
SPORTS = ("nba", "football")
MIN_EVS = ("0.01", "0.02", "0.05")  # los botones de ValueView.tsx


def data_name(url: str) -> str:
    """Mismo nombre que dataName() de app/web/src/site.js: SHA-1 de la ruta sin %XX más la query."""
    u = urlsplit(url)
    return hashlib.sha1((unquote(u.path) + (f"?{u.query}" if u.query else "")).encode()).hexdigest()[:20] + ".json"


def _censor_vip_pick(p: dict, idx: int) -> dict:
    """Censura los datos identificativos del pick VIP mientras no haya terminado el partido (mercado y racha exacta incluidos)."""
    g = p["game"]
    return {
        **p,
        "id": None,
        "market": "vip",
        "stat": "vip",
        "side": "",
        "rates": {},
        "team_rates": None,
        "heat": vip_heat(p.get("rates") or {}),
        "prudent_prob": None,
        "key": None,
        "player": None,
        "title": "Pick VIP",
        "label": "Exclusivo Gipsy365 VIP",
        "bookmaker": "VIP",
        "alternatives": [],
        "books": [],
        "insights": [],
        "pros": [],
        "cons": [],
        "strip": None,
        "url": None,
        "espn": None,
        "line": None,
        "sent": None,
        "stake": None,
        "withdrawn": p.get("withdrawn") and {"price": None},  # que ya no está a esa cuota, sin decir la de ahora
        "game": {
            "id": -(idx + 1),
            "sport": g["sport"],
            "league": g["league"],
            "start_time": g["start_time"],
            "home": {"id": 0, "name": "Local", "short_name": "VIP"},
            "away": {"id": 0, "name": "Visitante", "short_name": "VIP"},
        },
    }


def vip_payload(picks: list[dict]) -> list[dict]:
    """Picks VIP sin censura para quien es VIP en la web, con su sitio en la lista pública.

    El pick censurado lleva `game.id = -(idx + 1)`: el navegador cruza las dos listas por ese número.
    """
    return [{"idx": i, "pick": p | {"stake": None}} for i, p in enumerate(picks) if p.get("vip")]


def _vip_pending(p: dict) -> bool:
    return bool(p.get("vip")) and p.get("result") is None


def live_vip_payload(live: dict, now: str) -> list[dict]:
    """Los VIP con el partido empezado, que ya no están en /api/picks: sin `idx`, porque no tienen sitio en la lista pública."""
    return [{"idx": None, "pick": p} for p in live["picks"] if _vip_pending(p) and p["game"]["start_time"] <= now]


def _public(url: str, body):
    """Quita tus datos (nombre, id de Discord, euros): la web pública solo enseña el historial del sistema."""
    if url == "/api/picks":
        return [_censor_vip_pick(p, i) if p.get("vip") else (p | {"stake": None}) for i, p in enumerate(body)]
    if url == "/api/live":  # un VIP no se ve hasta que se sabe si ha entrado, como en el historial
        return body | {"picks": [p for p in body["picks"] if not _vip_pending(p)]}
    if url == "/api/bankroll":
        return body | {
            "summary": None,
            "start": None,
            "series": [],
            "picks": [
                (p | {"stake": None, "profit": None, "placed": None})
                | ({"title": "Pick VIP (pendiente)", "bookmaker": "VIP"} | dict.fromkeys(("game", "player", "team", "label", "market")) if _vip_pending(p) else {})
                for p in body["picks"]
            ],
        }
    if url == "/api/health":
        return body | {"public": True, "vip_url": os.environ.get("WHOP_URL") or None}
    return body


GAP_MIN, GAP_MAX = 1.05, 1.5  # cuánto paga de más una casa que otra: menos no se nota, y más suele ser una línea mal puesta


def seo_data(props: list[dict]) -> dict:
    """Lo que enseñan las páginas para Google (app/web/src/landing.js), ya resumido: el JSON de props pesa 2,4 MB y el Worker gratis no
    puede leerlo en cada visita. Una apuesta por jugador, la que más cambia de una casa a otra."""
    rows = {}
    for p in props:
        prices = sorted(p["books"], key=lambda b: b["price"])
        if len(prices) < 2 or not GAP_MIN <= (gap := prices[-1]["price"] / prices[0]["price"]) <= GAP_MAX:
            continue
        if gap > rows.get(p["player"]["id"], (0,))[0]:
            rows[p["player"]["id"]] = gap, {"game": p["game"]["id"], "player": p["player"], "label": p["label"], "market": p["market"], **prices[-1],
                                            "low": prices[0], "hits": p["rates"].get("L10")}  # fmt: skip
    best = [r for _, r in sorted(rows.values(), key=lambda x: x[0], reverse=True)]
    games = {str(g): [r for r in best if r["game"] == g][:10] for g in {r["game"] for r in best}}
    return {"props": best[:25], "games": games, "players": list({p["player"]["id"]: p["player"] for p in props}.values())}


def index_players() -> None:
    """Índices por jugador: la web pide los partidos y las cuotas de 1.900, uno a uno, y sin ellos SQLite repasa las 40.000
    cuotas del partido cada vez. Solo aquí: la copia de la base de este trabajo no se sube (en la otra, pesarían)."""
    with engine.begin() as c:
        c.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_odds_player ON odds (player_id, game_id)")
        c.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_stats_player ON player_game_stats (player_id)")
        c.exec_driver_sql("ANALYZE")  # sin esto SQLite no los elige


def export(out: Path) -> int:
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("*.json"):
        old.unlink()
    client = TestClient(app)  # sin "with": no arranca los hilos del backend
    saved = 0
    raw: dict[str, object] = {}  # lo que devuelve la API antes de quitar los datos privados

    def get(url: str, transform=None):
        nonlocal saved
        r = client.get(url)
        if r.status_code != 200:
            log.warning("web_export: %s -> %s", url, r.status_code)
            return None
        raw[url] = r.json()
        body = _public(url, raw[url])
        if transform:
            body = transform(body)
        (out / data_name(url)).write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        saved += 1
        return body

    for url in ("/api/health", "/api/clv-health", "/api/media", "/api/injuries?sport=nba", "/api/bankroll"):
        get(url)
    for ev in MIN_EVS:
        get(f"/api/value-bets?min_ev={ev}&")
    get("/api/arbitrage?")

    props: dict[str, str] = {}  # clave → deporte
    players: set[int] = set()
    for p in get("/api/picks") or []:
        if p["key"]:
            props[p["key"]] = p["game"]["sport"]
        if p["player"]:
            players.add(p["player"]["id"])
    get("/api/live")
    vips = vip_payload(raw.get("/api/picks") or [])
    vips += live_vip_payload(raw.get("/api/live") or {"picks": []}, datetime.now(UTC).isoformat())
    if not worker.vip_picks(vips):
        log.warning("web_export: no se pudieron mandar los %d picks VIP al Worker", len(vips))
    for s in SPORTS:
        for url in (f"/api/insights?sport={s}", f"/api/news?sport={s}&limit=50", f"/api/arbitrage?sport={s}"):
            get(url)
        for ev in MIN_EVS:
            get(f"/api/value-bets?min_ev={ev}&sport={s}")
        # shortcut: solo se exportan las líneas principales (las alternativas son 3 veces más y alargan la pasada)
        rows = get(f"/api/props?sport={s}") or []
        if s == "nba":
            (out / "seo.json").write_text(json.dumps(seo_data(rows), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        for row in rows:
            props[row["key"]] = s
            players.add(row["player"]["id"])
        for g in get(f"/api/games?sport={s}&days=3") or []:
            get(f"/api/games/{g['id']}/odds")
            get(f"/api/games/{g['id']}/odds?all_books=true")
    for key, s in props.items():
        get(
            f"/api/props/{quote(key, safe='')}?sport={s}",
            lambda b: b | {"lines": [l for l in b.get("lines", []) if l.get("key") in props]} if isinstance(b, dict) else b,
        )

    with SessionLocal() as s:
        players.update(s.scalars(select(PlayerGameStats.player_id).distinct()))
    index = []  # buscador de jugadores: todos los que tienen estadísticas en la base + los de hoy
    for pid in sorted(players):
        if (body := get(f"/api/players/{pid}/games?limit=200")) is not None:
            get(f"/api/players/{pid}/props")
            index.append(body["player"])
    (out / "players.json").write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return saved


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    index_players()
    n = export(Path(sys.argv[1] if len(sys.argv) > 1 else "web-data"))
    print(f"web_export: {n} archivos")

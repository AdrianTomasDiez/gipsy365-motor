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
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from fastapi.testclient import TestClient
from sqlalchemy import select

from bet321.db import SessionLocal
from bet321.main import app
from bet321.models import PlayerGameStats
from bet321.notify import worker

log = logging.getLogger(__name__)
SPORTS = ("nba", "football")
MIN_EVS = ("0.01", "0.02", "0.05")  # los botones de ValueView.tsx


def data_name(url: str) -> str:
    """Mismo nombre que dataName() de app/web/src/site.js: SHA-1 de la ruta sin %XX más la query."""
    u = urlsplit(url)
    return hashlib.sha1((unquote(u.path) + (f"?{u.query}" if u.query else "")).encode()).hexdigest()[:20] + ".json"


def _heat(rates: dict) -> dict:
    """Racha en 3 niveles (1 normal, 2 alta, 3 muy alta): con la cifra exacta y la cuota se podría buscar el pick en Props."""
    level = lambda h, n: 3 if h / n >= 0.9 else 2 if h / n >= 0.75 else 1
    return {k: level(*rates[k]) for k in ("L5", "L10", "L20") if k in rates and rates[k][1]}


def _censor_vip_pick(p: dict, idx: int) -> dict:
    """Censura los datos identificativos del pick VIP mientras no haya terminado el partido (mercado y racha exacta incluidos)."""
    g = p["game"]
    return {
        **p,
        "market": "vip",
        "stat": "vip",
        "side": "",
        "rates": {},
        "heat": _heat(p.get("rates") or {}),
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


def _public(url: str, body):
    """Quita tus datos (nombre, id de Discord, euros): la web pública solo enseña el historial del sistema."""
    if url == "/api/picks":
        return [_censor_vip_pick(p, i) if p.get("vip") else (p | {"stake": None}) for i, p in enumerate(body)]
    if url == "/api/bankroll":
        return body | {
            "summary": None,
            "start": None,
            "series": [],
            "picks": [
                (p | {"stake": None, "profit": None, "placed": None})
                | ({"title": "🔒 Pick VIP (pendiente)", "bookmaker": "VIP"} if p.get("vip") and p.get("result") is None else {})
                for p in body["picks"]
            ],
        }
    if url == "/api/health":
        return body | {"public": True, "vip_url": os.environ.get("WHOP_URL") or None}
    return body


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
    vips = vip_payload(raw.get("/api/picks") or [])
    if not worker.vip_picks(vips):
        log.warning("web_export: no se pudieron mandar los %d picks VIP al Worker", len(vips))
    for s in SPORTS:
        for url in (f"/api/insights?sport={s}", f"/api/news?sport={s}&limit=50", f"/api/arbitrage?sport={s}"):
            get(url)
        for ev in MIN_EVS:
            get(f"/api/value-bets?min_ev={ev}&sport={s}")
        get(f"/api/props?sport={s}&alt_lines=true")
        # shortcut: solo hay ficha de las líneas principales (las alternativas son 3 veces más y alargan la pasada)
        for row in get(f"/api/props?sport={s}") or []:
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
        if get(f"/api/players/{pid}/games?limit=200") is not None:
            get(f"/api/players/{pid}/props")
            if (r := client.get(f"/api/players/{pid}")).status_code == 200:
                index.append(r.json())
    (out / "players.json").write_text(json.dumps(index, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return saved


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    n = export(Path(sys.argv[1] if len(sys.argv) > 1 else "web-data"))
    print(f"web_export: {n} archivos")

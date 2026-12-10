"""Enlace a la apuesta de un pick en su casa (08/12/2026).

Paf y LeoVegas (Kambi) abren el partido con la selección ya en el boleto (formato `coupon=` de Kambi, probado);
Winamax y Kirolbet solo abren el partido: no hay formato público para llenar su boleto.
"""

from datetime import UTC
from urllib.parse import quote

from sqlalchemy import select

from bet321.models import Odds

KAMBI = {"Paf": "https://www.paf.es/apuestas", "LeoVegas": "https://www.leovegas.es/apuestas-deportivas"}
EVENT = {
    "Winamax": ("winamax", "https://www.winamax.es/apuestas-deportivas/match/{}"),
    "Kirolbet": ("kirolbet", "https://apuestas.kirolbet.es/esp/Sport/Evento/{}"),
}


def bet_url(bookmaker: str, external_ids: dict | None, ref: str | None = None) -> str | None:
    """URL de la apuesta; None si no sabemos llegar a esa casa o falta el id del partido.
    ref es Odds.ref de Kambi: "oferta:selección:línea"."""
    ids = external_ids or {}
    if bookmaker in KAMBI and ids.get("kambi"):
        url = f"{KAMBI[bookmaker]}#event/{ids['kambi']}"
        outcome = ref and ref.split(":")[1]
        return f"{url}?coupon={quote(f'combination|{outcome}||replace', safe='')}" if outcome else url
    key, template = EVENT.get(bookmaker, (None, None))
    return template.format(ids[key]) if key and ids.get(key) else None


def _same_bet(p: dict):
    """Filtro de Odds: la misma apuesta del pick (partido, mercado, lado, jugador y línea) en cualquier casa."""
    player, line = p.get("player"), p.get("line")
    return (Odds.game_id == p["game"]["id"], Odds.market == p["market"], Odds.side == p["side"],
            Odds.player_id.is_(None) if player is None else Odds.player_id == player["id"],
            Odds.line.is_(None) if line is None else Odds.line == line)  # fmt: skip


def pick_url(session, p: dict) -> str | None:
    """bet_url de un pick (o aviso): Kambi necesita la selección, sacada de la última cuota guardada."""
    ref = session.scalar(select(Odds.ref).where(*_same_bet(p), Odds.bookmaker == p["bookmaker"])
                         .order_by(Odds.fetched_at.desc()).limit(1))  # fmt: skip
    return bet_url(p["bookmaker"], p["game"].get("external_ids"), ref)


def pick_books(session, p: dict, books) -> list[dict]:
    """La cuota del pick en cada casa de `books` (la última descargada), de mayor a menor, con su enlace y la hora
    a la que se descargó (`at`, UTC): la web la enseña para que se sepa de cuándo es cada cuota."""
    seen = {}
    rows = session.execute(select(Odds.bookmaker, Odds.price, Odds.ref, Odds.fetched_at)
                           .where(*_same_bet(p), Odds.bookmaker.in_(books)).order_by(Odds.fetched_at.desc()))  # fmt: skip
    for book, price, ref, at in rows:
        seen.setdefault(book, {"bookmaker": book, "price": price, "at": at.replace(tzinfo=UTC).isoformat(),
                               "url": bet_url(book, p["game"].get("external_ids"), ref)})  # fmt: skip
    return sorted(seen.values(), key=lambda b: -b["price"])

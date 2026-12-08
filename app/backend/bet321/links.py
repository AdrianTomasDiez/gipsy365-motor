"""Enlace a la apuesta de un pick en su casa (08/12/2026).

Paf y LeoVegas (Kambi) abren el partido con la selección ya en el boleto (formato `coupon=` de Kambi, probado);
Winamax y Kirolbet solo abren el partido: no hay formato público para llenar su boleto.
"""

from urllib.parse import quote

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

import math
from collections.abc import Collection

# Casas con licencia en España: las únicas que se muestran y avisan. Las demás solo cuentan para la cuota justa.
# shortcut: LeoVegas y Paf son la misma plataforma (Kambi) y casi siempre dan la misma cuota: cuentan doble en el
# consenso de la cuota justa; si se nota, contar solo una de las dos al calcularlo
SHARP = "Pinnacle"  # la casa de referencia: margen bajo y no limita a los que ganan; su cuota justa es la mejor estimación
# 27/12: fuera Bet365, Betway, bwin y Betfair: solo llegaban por una API con 250 peticiones al mes (1-3 cuotas al día)
SPANISH_BOOKS = ("Winamax", "LeoVegas", "Paf", "Kirolbet")

# Los exchanges cobran comisión sobre la ganancia neta; sin descontarla parecen tener valor siempre.
# shortcut: comisiones estándar aproximadas, comprobar las de la cuenta real del usuario
EXCHANGE_COMMISSION = {"Betfair Exchange": 0.05, "Matchbook": 0.02}


def net_price(bookmaker: str, price: float) -> float:
    """Cuota efectiva tras la comisión del exchange (igual a la cuota en una casa normal)."""
    for name, fee in EXCHANGE_COMMISSION.items():
        if bookmaker.startswith(name):
            return 1 + (price - 1) * (1 - fee)
    return price


def implied(price: float) -> float:
    return 1 / price


def devig(prices: dict[str, float]) -> dict[str, float]:
    """Método "power": prob_i = (1/cuota_i)^k con k tal que sumen 1.

    Quitar el margen en proporción (multiplicativo) deja demasiada probabilidad en las cuotas altas
    (sesgo favorito/longshot); elevar a k > 1 recorta más a los lados improbables.
    """
    raw = {side: implied(p) for side, p in prices.items()}
    lo, hi = 0.01, 100.0  # sum(raw^k) baja al subir k: bisección
    for _ in range(100):
        k = (lo + hi) / 2
        if sum(q**k for q in raw.values()) > 1:
            lo = k
        else:
            hi = k
    probs = {side: q**k for side, q in raw.items()}
    total = sum(probs.values())  # corrige el error residual de la bisección
    return {side: q / total for side, q in probs.items()}


# misma plataforma: 1 voto conjunto en el consenso. 17/12: Enracha y YoSports también son Kambi (repetían la cuota de
# LeoVegas/Paf el 71-72 % de las veces) y contaban como votos aparte
BOOK_GROUP = {"LeoVegas": "Kambi", "Paf": "Kambi", "Enracha": "Kambi", "YoSports": "Kambi"}


def fair_probs(
    books: dict[str, dict[str, float]], sides: list[str]
) -> tuple[dict[str, float] | None, int]:
    grouped: dict[str, list[dict[str, float]]] = {}
    for name, book in books.items():
        if all(s in book for s in sides):
            grouped.setdefault(BOOK_GROUP.get(name, name), []).append(devig({s: book[s] for s in sides}))
    if len(grouped) < 2:
        return None, len(grouped)
    votes = [{s: sum(p[s] for p in group) / len(group) for s in sides} for group in grouped.values()]
    return {s: sum(v[s] for v in votes) / len(votes) for s in sides}, len(votes)


def ev(prob: float, price: float) -> float:
    return prob * price - 1


def arbitrage(best: dict[str, float]) -> dict | None:
    total = sum(implied(p) for p in best.values())
    if total >= 1:
        return None
    return {"profit": 1 / total - 1, "stakes": {side: implied(p) / total for side, p in best.items()}}


def poisson_over(lam: float, line: float) -> float:
    # P(X > line) = 1 − P(X ≤ floor(line))
    return 1 - sum(math.exp(-lam) * lam**k / math.factorial(k) for k in range(math.floor(line) + 1))


def sides_for(market: str, books: dict[str, dict[str, float]]) -> list[str]:
    if market == "h2h_2up":
        return ["home", "draw", "away"]
    if market == "h2h":
        # el empate solo existe en fútbol: cuenta si alguna casa lo ofrece
        return ["home", "draw", "away"] if any("draw" in b for b in books.values()) else ["home", "away"]
    if market == "spreads":
        return ["home", "away"]
    return ["over", "under"]


def analyze_group(
    market: str, books: dict[str, dict[str, float]], labels: dict[str, str],
    bettable: Collection[str] | None = None, show_all: bool = False,
    reference: dict[str, dict[str, float]] | None = None,
) -> dict:
    """books: {bookmaker: {side: price}} con la última cuota de cada casa.

    La cuota justa y n_books usan todas las casas; best y el arbitraje solo las de `bettable` (None = todas), y
    prices también salvo con show_all. Un lado sin cuota apostable sale con best None (y prices [] sin show_all).
    reference: casas de otro mercado de las que sale la cuota justa (el 2Up usa la del 1X2); sin arbitraje.
    """
    expected = sides_for(market, books)
    fair, n_books = fair_probs(reference if reference is not None else books, expected)
    pin = (reference if reference is not None else books).get(SHARP)
    sharp = devig({s: pin[s] for s in expected}) if pin and all(s in pin for s in expected) else {}
    sides = []
    for side in expected:
        if not any(side in p for p in books.values()):
            continue
        prob = fair[side] if fair else None
        prices = sorted(
            ({"bookmaker": b, "price": p[side], "ev": prob and ev(prob, p[side])}
             for b, p in books.items() if side in p and (show_all or bettable is None or b in bettable)),
            key=lambda x: (-x["price"], x["bookmaker"]),
        )
        sides.append({"side": side, "label": labels[side], "fair_prob": prob,
                      "fair_price": prob and 1 / prob, "prices": prices, "sharp_prob": sharp.get(side),
                      "best": next((x for x in prices if bettable is None or x["bookmaker"] in bettable), None)})
    arb = None
    if reference is None and len(sides) == len(expected) and all(s["best"] for s in sides):
        found = arbitrage({s["side"]: s["best"]["price"] for s in sides})
        if found:
            arb = {"profit": found["profit"], "legs": [
                {"side": s["side"], "label": s["label"], "bookmaker": s["best"]["bookmaker"],
                 "price": s["best"]["price"], "stake_pct": found["stakes"][s["side"]]}
                for s in sides
            ]}
    return {"n_books": n_books, "sides": sides, "arbitrage": arb}

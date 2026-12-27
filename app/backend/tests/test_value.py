import math

import pytest

from bet321.analysis.value import SPANISH_BOOKS, analyze_group, arbitrage, devig, ev, fair_probs, implied, poisson_over


def test_implied():
    assert implied(1.80) == pytest.approx(0.5556, abs=1e-4)


def test_devig_two_way():
    probs = devig({"over": 1.85, "under": 1.95})
    assert round(probs["over"], 3) == 0.514
    assert round(probs["under"], 3) == 0.486


def test_devig_three_way():
    probs = devig({"home": 2.00, "draw": 3.50, "away": 3.80})
    assert sum(probs.values()) == pytest.approx(1)
    assert probs["home"] > probs["draw"] > probs["away"]


def test_devig_power_trims_the_longshot_more():
    prices = {"fav": 1.20, "long": 4.50}
    probs = devig(prices)
    proportional = 1 / 4.50 / (1 / 1.20 + 1 / 4.50)
    assert sum(probs.values()) == pytest.approx(1)
    assert probs["long"] < proportional
    # forma del método: las dos probabilidades son (1/cuota)^k con el mismo k
    k = math.log(probs["fav"]) / math.log(1 / 1.20)
    assert probs["long"] == pytest.approx((1 / 4.50) ** k)


def test_devig_without_margin_changes_nothing():
    assert devig({"a": 2.0, "b": 2.0}) == pytest.approx({"a": 0.5, "b": 0.5})
    assert devig({"a": 1.25, "b": 5.0}) == pytest.approx({"a": 0.8, "b": 0.2})


def test_ev_docs_examples():
    assert ev(0.776, 1.50) == pytest.approx(0.164)
    assert ev(0.60, 1.80) == pytest.approx(0.08)
    assert ev(0.60, 1.20) == pytest.approx(-0.28)


def test_arbitrage():
    arb = arbitrage({"over": 2.10, "under": 2.05})
    assert arb["profit"] == pytest.approx(0.037, abs=5e-4)
    assert arb["stakes"]["over"] == pytest.approx(0.494, abs=5e-4)
    assert arb["stakes"]["under"] == pytest.approx(0.506, abs=5e-4)
    assert arbitrage({"over": 1.85, "under": 1.95}) is None


def test_fair_probs_ignores_incomplete_books():
    books = {"A": {"over": 1.85, "under": 1.95}, "B": {"over": 1.90, "under": 1.90}, "C": {"over": 3.0}}
    fair, n_books = fair_probs(books, ["over", "under"])
    assert n_books == 2
    assert fair["over"] == pytest.approx((devig(books["A"])["over"] + 0.5) / 2)

    assert fair_probs({"A": books["A"], "C": books["C"]}, ["over", "under"]) == (None, 1)
    # LeoVegas y Paf son ambas Kambi: juntas cuentan como 1 grupo (insuficiente sin otra casa independiente)
    kambi = {"LeoVegas": {"over": 1.85, "under": 1.95}, "Paf": {"over": 1.85, "under": 1.95}}
    assert fair_probs(kambi, ["over", "under"]) == (None, 1)
    kambi_plus = kambi | {"Winamax": {"over": 1.90, "under": 1.90}}
    fair_k, n_k = fair_probs(kambi_plus, ["over", "under"])
    assert n_k == 2 and fair_k["over"] == pytest.approx((devig(kambi["Paf"])["over"] + 0.5) / 2)


def test_poisson_over():
    assert poisson_over(4.1, 2.5) == pytest.approx(0.776, abs=5e-4)
    assert poisson_over(0.8, 0.5) == pytest.approx(0.551, abs=5e-4)


def test_analyze_group():
    books = {"Kirolbet": {"over": 2.10, "under": 1.70}, "Winamax": {"over": 1.80, "under": 2.05}}
    group = analyze_group("totals", books, {"over": "Más de 2.5", "under": "Menos de 2.5"})
    assert group["n_books"] == 2
    over, under = group["sides"]
    assert over["best"]["bookmaker"] == "Kirolbet"
    assert [p["bookmaker"] for p in over["prices"]] == ["Kirolbet", "Winamax"]
    assert over["fair_price"] == pytest.approx(1 / over["fair_prob"])
    assert over["best"]["ev"] == pytest.approx(over["fair_prob"] * 2.10 - 1)
    assert [leg["bookmaker"] for leg in group["arbitrage"]["legs"]] == ["Kirolbet", "Winamax"]

    single = analyze_group("totals", {"Kirolbet": books["Kirolbet"]}, {"over": "", "under": ""})
    assert single["sides"][0]["fair_prob"] is None
    assert single["sides"][0]["best"]["ev"] is None


def test_analyze_group_spanish_books_only():
    books = {"Kirolbet": {"over": 2.10}, "Pinnacle": {"over": 2.30, "under": 2.20},
             "Winamax (FR)": {"over": 1.90, "under": 1.95}}
    group = analyze_group("totals", books, {"over": "o", "under": "u"}, SPANISH_BOOKS)
    assert group["n_books"] == 2  # la justa sale de Pinnacle y Winamax (FR)
    over, under = group["sides"]
    assert [p["bookmaker"] for p in over["prices"]] == ["Kirolbet"] and over["best"]["price"] == 2.10
    assert over["best"]["ev"] == pytest.approx(over["fair_prob"] * 2.10 - 1)
    assert (under["side"], under["best"], under["prices"]) == ("under", None, [])
    assert under["fair_price"] == pytest.approx(1 / under["fair_prob"])
    assert group["arbitrage"] is None  # 2.30 / 2.20 de Pinnacle sería surebet, pero no se puede apostar ahí
    assert analyze_group("totals", books, {"over": "o", "under": "u"})["arbitrage"]["profit"] > 0

    shown = analyze_group("totals", books, {"over": "o", "under": "u"}, SPANISH_BOOKS, show_all=True)
    assert [p["bookmaker"] for p in shown["sides"][1]["prices"]] == ["Pinnacle", "Winamax (FR)"]
    assert shown["sides"][0]["best"]["bookmaker"] == "Kirolbet" and shown["sides"][1]["best"] is None
    assert shown["arbitrage"] is None


def test_net_price_discounts_exchange_commission():
    from bet321.analysis.value import net_price

    assert net_price("Betfair Exchange", 3.0) == pytest.approx(2.9)  # 1 + 2 × 0.95
    assert net_price("Betfair Sportsbook", 3.0) == 3.0  # casa normal: margen ya en la cuota
    assert net_price("Matchbook", 2.0) == pytest.approx(1.98)
    assert net_price("Winamax (FR)", 3.0) == 3.0

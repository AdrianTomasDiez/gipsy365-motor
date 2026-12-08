

def test_prudent_ev_needs_the_market_not_to_disagree_too_much():
    from bet321.picks import prudent_ev

    assert prudent_ev(0.79, 1.80, 0.56) > 0.02  # Reed Sheppard: mezclada 61,8 % -> +11 %
    assert prudent_ev(0.66, 1.80, 0.53) < 0.02  # el mercado le da 53 %: mezclada 56 % -> +0,6 %, no sale


def test_football_defense_ranking_is_per_league():
    from datetime import datetime

    from bet321.picks import defense

    rows = [({"goals": 1}, 2, g, 1, 2, datetime(2026, 11, 1), "laliga") for g in range(5)]  # el 1 concede 1 por partido
    rows += [({"goals": 3}, 4, g, 3, 4, datetime(2026, 11, 1), "champions") for g in range(10, 15)]
    assert defense(rows, "goals") == {1: 1.0, 3: 3.0}
    assert defense(rows, "goals", "laliga") == {1: 1.0}



def test_prudent_ev_needs_the_market_not_to_disagree_too_much():
    from bet321.picks import prudent_ev

    assert prudent_ev(0.79, 1.80, 0.56) > 0.02  # Reed Sheppard: mezclada 61,8 % -> +11 %
    assert prudent_ev(0.66, 1.80, 0.53) < 0.02  # el mercado le da 53 %: mezclada 56 % -> +0,6 %, no sale

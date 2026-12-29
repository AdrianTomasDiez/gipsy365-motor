from datetime import UTC, datetime, timedelta

import pytest

from bet321 import picks
from bet321.analysis import insights
from bet321.notify import card


def test_sentences():
    assert insights.sentence("pts", "over", 8.5, 10, 10, 11.94) == "10 partidos seguidos superando 8,5 puntos (11,9 de media)."
    assert insights.sentence("reb", "under", 4.5, 9, 10, 3.5, " fuera de casa") == (
        "Se ha quedado por debajo de 4,5 rebotes en 9 de sus últimos 10 partidos fuera de casa (3,5 de media).")


def test_probability_shrinks_to_the_bookmaker_and_ignores_tiny_h2h():
    perfect = {"L5": (5, 5), "L10": (10, 10), "L20": (20, 20), "Temporada": (20, 20), "H2H": (0, 1)}
    assert insights.probability(perfect, 0.5, 20) == pytest.approx((20 + 10 * 0.5) / 30)
    # con pocos partidos pesa más la casa
    assert insights.probability(perfect, 0.5, 10) < insights.probability(perfect, 0.5, 20)


def test_build_starts_with_l10_and_skips_weak_or_short_splits():
    splits = {"L10": [10] * 8 + [5] * 2, "venue": [10] * 6, "H2H": [10], "defense": [5] * 6}
    out = insights.build("pts", "over", 8.5, splits, {"venue": " en casa", "defense": " contra x"})
    assert out[0].startswith("Ha superado 8,5 puntos en 8 de sus últimos 10")
    assert len(out) == 2 and "en casa" in out[1]  # H2H con 1 partido y defensa al 0 % fuera


def _games(values, opp=2):
    return [{"date": "2026-11-20T00:00:00+00:00", "season": "2025-26", "home": i % 2 == 0,
             "opponent": {"id": opp, "short_name": "X"}, "stats": {"pts": v}} for i, v in enumerate(values)]


GAME = {"id": 9, "sport": "nba", "home": {"id": 1, "name": "A"}, "away": {"id": 2, "name": "B"},
        "start_time": "2026-11-30T00:00:00+00:00"}
MARKET = {"market": "player_points", "player": {"id": 5, "name": "P"}, "line": 8.5}


def _side(price, side="over"):
    best = {"bookmaker": "Kirolbet", "price": price}
    return {"side": side, "label": "Más de 8.5", "best": best, "sharp_prob": 0.6,
            "prices": [best, {"bookmaker": "Paf", "price": round(price - 0.05, 2)}]}


def test_evaluate_picks_the_recipe():
    steady = [g | {"minutes": 30} for g in _games([5] * 8 + [12] * 2 + [5] * 5 + [12] * 5)]  # 8 de 10 por debajo de 8,5
    pick = picks.evaluate(GAME, MARKET, _side(1.90, "under"), steady, 1, "pts", "2025-26", {})
    assert pick["side"] == "under" and picks.with_min_price(pick)["prudent_prob"] * 1.90 == pytest.approx(1 + picks.RULE_ROI)
    soon = {**GAME, "start_time": (datetime.now(UTC) + timedelta(hours=13)).isoformat()}
    assert picks.evaluate(soon, MARKET, _side(1.90, "under"), steady, 1, "pts", "2025-26", {}) is None  # aún falta mucho
    more = [g | {"minutes": 36 if i < 5 else 30} for i, g in enumerate(steady)]
    assert picks.evaluate(GAME, MARKET, _side(1.90, "under"), more, 1, "pts", "2025-26", {}) is None  # ahora juega bastante más
    assert picks.evaluate(GAME, MARKET, _side(1.90), steady, 1, "pts", "2025-26", {}) is None  # «más de»


def test_a_solid_streak_at_a_fair_price():
    pick = picks.analyze(GAME, MARKET, _side(1.90), _games([12] * 4 + [5] + [12] * 13 + [5] * 2), 1, "pts", "2025-26", {})
    assert picks.is_projected(pick, 20)
    assert pick["prob"] > 0.7 and pick["edge"] == pytest.approx(pick["prob"] - 1 / 1.90)
    assert [r[0] for r in pick["rates"]] == ["L5", "L10", "L20", "H2H", "Temporada"]
    alone = _side(1.90) | {"prices": [{"bookmaker": "Kirolbet", "price": 1.90}]}  # una sola casa: aún no hay mercado
    assert not picks.is_projected(picks.analyze(GAME, MARKET, alone, _games([12] * 4 + [5] + [12] * 13 + [5] * 2), 1, "pts", "2025-26", {}), 20)
    assert pick["insights"][0].startswith("Ha superado 8,5 puntos en 9 de sus últimos 10")


@pytest.mark.parametrize("price,values,team", [
    (1.30, [12] * 4 + [5] + [12] * 15, 1),  # cuota demasiado baja
    (3.50, [12] * 4 + [5] + [12] * 15, 1),  # demasiado alta
    (1.90, [12] * 9, 1),            # pocos partidos
    (1.90, [5] * 5 + [12] * 15, 1), # racha cortada en los últimos 5
    (1.90, [12] * 20, 1),           # 5 de 5: las casas ya la han subido de precio
    (2.40, [12] * 4 + [5] + [12] * 15, 1),  # 4 de 5 pero cuota por encima de 2,30
    (1.90, [12] * 4 + [5] * 3 + [12] * 3 + [5] * 10, 1),  # 4 de 5 pero solo 7 de 20
    (1.90, [12] * 20, 7),           # el jugador no es de ninguno de los dos equipos
])
def test_evaluate_rejects(price, values, team):
    a = picks.analyze(GAME, MARKET, _side(price), _games(values), team, "pts", "2025-26", {})
    assert not a or not picks.is_projected(a, len(values))


def test_is_pick_rejects_negative_ev_and_minutes_scaling():
    # Aunque tenga 4/5 y 14/20, si prob * price <= 1 no pasa is_pick
    p = picks.analyze(GAME, MARKET, _side(1.50), _games([12] * 4 + [5] + [12] * 9 + [5] * 6), 1, "pts", "2025-26", {})
    assert p is not None and picks.is_projected(p | {"prob": 0.65}, 20) is False

    # Minutos recientes (36 min en L5) mucho mayores que L20 (24 min -> +50 %, acotado a 1.30x) suben la prob
    base_games = _games([8] * 20)
    flat = picks.analyze(GAME, MARKET, _side(1.90), [g | {"minutes": 24} for g in base_games], 1, "pts", "2025-26", {})
    boosted = picks.analyze(GAME, MARKET, _side(1.90),
                            [g | {"minutes": 36 if i < 5 else 24} for i, g in enumerate(base_games)], 1, "pts", "2025-26", {})
    assert boosted["prob"] > flat["prob"]


def _team_games(results, home=True, opp=50):
    """results: [(goles a favor, en contra)] del más nuevo al más antiguo."""
    return [{"date": "2026-11-20T00:00:00+00:00", "season": "2025-26", "home": home, "opponent": {"id": opp},
             "gf": gf, "ga": ga} for gf, ga in results]


FGAME = {"id": 3, "sport": "football", "league": "laliga", "home": {"id": 1, "name": "Local", "short_name": "LOC"},
         "away": {"id": 2, "name": "Visitante", "short_name": "VIS"},
         "start_time": "2026-11-30T20:00:00+00:00"}
NAMES = {1: "Local", 2: "Visitante", 50: "Otro"}


def test_team_pick_win_when_home_wins_and_away_loses():
    games = {1: _team_games([(2, 0)] * 18 + [(0, 1)] * 2), 2: _team_games([(0, 2)] * 17 + [(1, 0)] * 3, home=False)}
    market = {"market": "h2h", "player": None, "line": None}
    side = {"side": "home", "label": "Local", "best": {"bookmaker": "Kirolbet", "price": 1.80}, "sharp_prob": 0.6}
    pick = picks.team_pick(FGAME, market, side, games, NAMES, NAMES, "2025-26")
    assert pick["title"] == "Local – Visitante" and pick["player"] is None and pick["edge"] > 0.08
    assert pick["insights"][0] == "Local ha ganado sus 10 últimos partidos."
    assert card.render_pick(pick)[1:4] == b"PNG"  # la tarjeta sirve sin jugador
    assert any(s.startswith("Visitante ha perdido") for s in pick["insights"])
    # el empate y los hándicaps positivos no se eligen
    assert picks.team_pick(FGAME, market, {**side, "side": "draw"}, games, NAMES, NAMES, "2025-26") is None
    # sin Pinnacle ni cuota justa de 2 casas independientes (p. ej. solo Kambi) no hay referencia: no sale (17/12)
    assert picks.team_pick(FGAME, market, {**side, "sharp_prob": None}, games, NAMES, NAMES, "2025-26") is None
    # sin filtros (la ficha de un pick ya enviado): el análisis sale igual, con las rachas de los dos equipos
    a = picks.team_pick(FGAME, market, {**side, "sharp_prob": None}, games, NAMES, NAMES, "2025-26", strict=False)
    assert [t["label"] for t in a["team_rates"]] == ["Gana", "Pierde"] and a["team_rates"][0]["rates"]["L10"] == [10, 10]
    assert a["pros"] or a["insights"]


def test_team_pick_totals_needs_both_teams():
    games = {1: _team_games([(3, 1)] * 20), 2: _team_games([(1, 0)] * 20, home=False)}  # 4 goles frente a 1
    market = {"market": "totals", "player": None, "line": 2.5}
    side = {"side": "over", "label": "Más de 2.5", "best": {"bookmaker": "Kirolbet", "price": 1.90}}
    assert picks.team_pick(FGAME, market, side, games, NAMES, NAMES, "2025-26") is None


def test_absent_teammate_split_counts_and_is_explained():
    from datetime import UTC, datetime

    games = _games([20] * 4 + [6] * 16)  # sin la estrella (los 4 últimos) mete 20; con ella, 6
    for i, g in enumerate(games):
        g["game_id"] = 100 + i
    mate = {"id": 99, "name": "Zion Williamson", "played": {100 + i for i in range(4, 20)},
            "first": datetime(2025, 1, 1, tzinfo=UTC)}
    with_mate = picks.analyze(GAME, MARKET, _side(1.90), games, 1, "pts", "2025-26", {}, [mate])
    without = picks.analyze(GAME, MARKET, _side(1.90), games, 1, "pts", "2025-26", {})
    assert ["Sin Williamson", 4, 4] in with_mate["rates"] and with_mate["absent"] == "Zion Williamson"
    assert with_mate["prob"] > without["prob"]  # 4 de 4 sin él pesa en la probabilidad
    assert "sin Zion Williamson" in with_mate["insights"][1]


def test_reasons_for_and_against():
    from datetime import UTC, datetime, timedelta

    from bet321.analysis.reasons import reasons

    start = datetime(2026, 12, 1, 1, tzinfo=UTC)
    pros, cons = reasons(
        stat_es="puntos", side="over", line=8.5,
        splits={"L5": [15] * 5, "L10": [15] * 5 + [9] * 5, "L20": [15] * 5 + [9] * 15, "venue": [12] * 6},
        rates={"L20": (18, 20), "H2H": (0, 3)}, minutes=[34] * 5 + [26] * 15,
        opponent={"name": "Rival", "rank": 28, "of": 30}, mate=None, venue=" fuera de casa", sport="nba",
        last_game=start - timedelta(hours=24), start=start, n_games=20,
    )  # fmt: skip
    assert len(pros) == 3 and len(cons) == 3
    assert any(p.startswith("Viene en alza") for p in pros)
    assert any(c.startswith("Rival difícil") for c in cons) and any("back-to-back" in c for c in cons)
    assert any(c.startswith("Contra este rival solo cumple en 0 de 3") for c in cons)


def test_nba_underdog_spread_and_market_guard():
    nba = {**FGAME, "sport": "nba", "league": "nba"}
    # el visitante pierde por poco (1-3 puntos) casi siempre; el local gana por poco
    games = {1: _team_games([(101, 99)] * 20), 2: _team_games([(100, 102)] * 20, home=False)}
    market = {"market": "spreads", "player": None, "line": -4.5}  # línea del local: visitante +4,5
    side = {"side": "away", "label": "VIS +4.5", "best": {"bookmaker": "Paf", "price": 2.0}, "sharp_prob": 0.6}
    pick = picks.team_pick(nba, market, side, games, NAMES, NAMES, "2025-26")
    assert pick and pick["insights"][0] == "Visitante habría cubierto el +4,5 en sus 10 últimos partidos."
    assert pick["bet_line"] == -4.5 and pick["bet_side"] == "away"
    # el mercado entero da un 45 %: demasiada diferencia, no se manda
    assert picks.team_pick(nba, market, {**side, "fair_prob": 0.45}, games, NAMES, NAMES, "2025-26") is None


def test_team_goals_pick_and_settlement():
    from bet321 import tracking

    # el local marca 2 casi siempre en casa y el visitante encaja 2 casi siempre fuera
    games = {1: _team_games([(2, 0)] * 20), 2: _team_games([(0, 2)] * 20, home=False)}
    market = {"market": "team_totals_home", "player": None, "line": 1.5}
    side = {"side": "over", "label": "LOC más de 1.5", "best": {"bookmaker": "Kirolbet", "price": 1.80}, "sharp_prob": 0.6}
    pick = picks.team_pick(FGAME, market, side, games, NAMES, NAMES, "2025-26")
    assert pick["insights"][0] == "Local ha marcado más de 1,5 goles en sus 10 últimos partidos (2 de media)."
    assert any(s.startswith("Visitante ha encajado más de 1,5 goles") for s in pick["insights"])
    assert tracking.outcome("team_totals_home", "over", 1.5, 2, 3) == ("win", 2)
    assert tracking.outcome("team_totals_away", "over", 1.5, 2, 1) == ("loss", 1)


def test_team_insight_cards_for_every_upcoming_game(monkeypatch):
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    game = {**FGAME, "start_time": (datetime.now(UTC) + timedelta(hours=5)).isoformat()}
    side = lambda s, label, price: {"side": s, "label": label, "best": {"bookmaker": "Kirolbet", "price": price}, "prices": []}  # noqa: E731
    markets = [
        (game, {"market": "totals", "player": None, "line": 2.5, "sides": [side("over", "Más de 2.5", 1.9), side("under", "Menos de 2.5", 1.9)]}),
        (game, {"market": "totals", "player": None, "line": 3.5, "sides": [side("over", "Más de 3.5", 2.6), side("under", "Menos de 3.5", 1.5)]}),  # alternativa: fuera
        (game, {"market": "h2h", "player": None, "line": None, "sides": [side("home", "Local", 1.8), side("draw", "X", 3.5), side("away", "Visitante", 4.5)]}),  # el visitante, por cuota, fuera
    ]
    monkeypatch.setattr(picks, "_upcoming_markets", lambda session, sport: markets)
    monkeypatch.setattr(picks, "team_games", lambda session, t: _team_games([(3, 1)] * 10, home=t == 1))
    session = SimpleNamespace(scalars=lambda q: [SimpleNamespace(id=i, name=n) for i, n in NAMES.items()])
    cards = picks.team_insight_cards(session, "football", timedelta(days=2))
    texts = {c["text"] for c in cards}
    assert "Más de 2,5 goles en los 10 últimos partidos de Local (4 goles de media)." in texts
    assert "Local ha ganado sus 10 últimos partidos." in texts and "Local ha ganado sus 10 últimos partidos en casa." in texts
    assert not any("3,5 goles" in t for t in texts) and all(c["player"] is None for c in cards)
    # 2 lados de más/menos 2,5 + el local en 1X2, cada uno con 2 equipos y 2 tramos
    assert len(cards) == 3 * 2 * 2


def test_team_streaks_rows_for_both_teams(session):
    """Página del partido: rachas de los dos equipos (gana, total del partido y, en fútbol, marca/ambos/portería)."""
    from bet321.models import Game, Team

    a = Team(sport="football", league="laliga", name="Local", short_name="LOC")
    b = Team(sport="football", league="laliga", name="Visitante", short_name="VIS")
    session.add_all([a, b])
    session.flush()
    from datetime import UTC, datetime, timedelta

    start = datetime(2026, 12, 1, 20, tzinfo=UTC)
    for i in range(6):  # el local gana 2-0 sus 6 partidos (contra el visitante)
        session.add(Game(sport="football", league="laliga", home_team_id=a.id, away_team_id=b.id,
                         start_time=start - timedelta(days=7 * (i + 1)), status="final", home_score=2, away_score=0))
    session.commit()
    game = {"sport": "football", "start_time": start.isoformat(), "home": {"id": a.id, "name": "Local"},
            "away": {"id": b.id, "name": "Visitante"}}
    out = picks.team_streaks(session, game, 2.5)
    home, away = out
    assert [r["label"] for r in home["rows"]] == ["Gana", "Más de 2,5 goles en el partido", "Marca", "Ambos marcan",
                                                  "Deja la portería a cero"]
    assert home["rows"][0]["rates"]["L5"] == [5, 5] and home["rows"][0]["rates"]["H2H"] == [6, 6]
    assert away["rows"][0]["rates"]["L5"] == [0, 5] and away["home"] is False


def test_a_streak_from_when_he_played_less_is_not_a_pick():
    # Coby White, 12/2026: de 16-20 minutos a más de 30, y la racha de "menos de" era de cuando jugaba poco
    games = [g | {"minutes": 32 if i < 5 else 16} for i, g in enumerate(_games([8] * 4 + [20] + [6] * 15))]
    a = picks.analyze(GAME, MARKET, _side(1.90, "under"), games, 1, "pts", "2025-26", {})
    assert picks.is_streak(a, 20) and a["now20"] < 0.3 and not picks.is_projected(a, 20)
    same = [g | {"minutes": 16} for g in games]
    a = picks.analyze(GAME, MARKET, _side(1.90, "under"), same, 1, "pts", "2025-26", {})
    assert picks.is_projected(a, 20)
    assert any("Más minutos" in c for c in picks.analyze(GAME, MARKET, _side(1.90, "under"), games, 1, "pts", "2025-26", {})["cons"])


def test_missing_share_counts_who_is_out_today_and_who_is_back():
    me, star, back = {"pts": 20}, {"pts": 20}, {"pts": 10}
    boxes = [{1: me, 2: star, 3: back}] * 5 + [{1: me, 2: star}] * 5  # la 3 ha vuelto hace 5 partidos
    assert picks.missing_share(boxes, 1, "pts", {2}) == pytest.approx(1 - 0.25)  # falta la estrella; la otra, media vuelta
    assert picks.missing_share(boxes, 1, "pts", set()) == pytest.approx(-0.25)
    long_out = [{1: me}] * 20 + [{1: me, 2: star}] * 5  # ya faltaba en los 20: está en la racha
    assert picks.missing_share(long_out, 1, "pts", {2}) == 0
    assert picks.missing_mates(boxes, 1, "pts", {2}) == {2: 1, 3: -0.25}


def test_pick_needs_todays_projection_to_confirm_the_price():
    # Edgecombe, 23/12/2026: "menos de 15,5" a 1,80 sin LeBron ni Embiid; se esperaban 14,3 puntos (57 %), no los 12 de su racha
    a = picks.analyze(GAME, MARKET, _side(1.80, "under"), _games([12] * 4 + [20] + [12] * 13 + [20] * 2), 1, "pts", "2025-26", {})
    a = a | {"line": 15.5, "rates": [["L5", 4, 5], ["L20", 14, 20]], "prob": 0.68, "expected": 14.3}
    assert picks.keeps_minutes(a, 20) and not picks.is_projected(a | {"proj_prob": 0.57}, 20)
    assert picks.is_projected(a | {"proj_prob": 0.62}, 20) and picks.is_projected(a | {"price": 2.0, "proj_prob": 0.57}, 20)
    pros, cons = picks.role_reasons(a | {"proj_prob": 0.57}, ["LeBron James", "Joel Embiid"])
    assert pros == [] and cons[0] == "Hoy faltan LeBron James y Joel Embiid: le toca hacer más." and "14,3 puntos" in cons[1]
    pros, cons = picks.role_reasons(a | {"side": "over", "proj_prob": 0.7}, ["Joel Embiid"])
    assert cons == [] and pros[0].startswith("Hoy falta Joel Embiid")


def test_projection_moves_with_minutes_rival_and_absences():
    games = _games([20] * 20)
    allowed = {2: 110.0, 3: 100.0, 4: 90.0}
    base = picks.expected(games, "pts", allowed, 3, 0)
    assert base == pytest.approx(19.2)
    assert picks.expected(games, "pts", allowed, 2, 0) > base > picks.expected(games, "pts", allowed, 4, 0)
    assert picks.expected(games, "pts", allowed, 3, 2) == pytest.approx(base + 3.2)  # faltan dos como él
    more = [g | {"minutes": 32 if i < 5 else 16} for i, g in enumerate(games)]
    assert picks.expected(more, "pts", {}, 3, 0) > base + 5
    assert picks.side_prob(25, "pts", "over", 22.5) > 0.6 > 0.5 > picks.side_prob(25, "pts", "under", 22.5)


def test_projected_pick_needs_price_and_projection_on_the_same_side():
    a = {"market": "player_points", "market_prob": 0.52, "proj_prob": 0.6, "bookmaker": "Paf", "price": 1.9,
         "books": [{"bookmaker": "Paf", "price": 1.9}, {"bookmaker": "Kirolbet", "price": 2.0}]}
    p = picks._projected(a, 20)
    assert (p["bookmaker"], p["price"], p["prob"]) == ("Kirolbet", 2.0, 0.6)  # la que más paga, no la más fresca
    assert p["prudent_ev"] == pytest.approx(0.04) and p["score"] == pytest.approx(0.08)
    assert picks._projected(a | {"proj_prob": 0.5}, 20) is None  # la proyección va al otro lado
    assert picks._projected(a | {"market_prob": 0.49}, 20) is None  # no paga más que la cuota justa
    assert picks._projected(a | {"market_prob": None}, 20) is None


def test_secret_versions_compete_with_the_published_rule():
    a = {"game": {"sport": "nba", "start_time": "2099-01-01T00:00:00+00:00"}, "market": "player_points", "side": "under", "price": 2.0, "bookmaker": "Una lenta", "prob": 0.7,
         "rates": [("L5", 4, 5), ("L10", 6, 10), ("L20", 12, 20)], "now20": 0.6, "missing": 0.0, "market_prob": 0.5,
         "proj_prob": 0.53, "books": [{"bookmaker": "Una lenta", "price": 2.2}, {"bookmaker": "Paf", "price": 2.02}]}
    v = picks.versions(a, 20)
    assert set(v) == {"unidades", "clv"}  # 12 de 20: la publicada pide 14
    assert (v["unidades"]["bookmaker"], v["clv"]["bookmaker"], v["clv"]["price"]) == ("Una lenta", "Paf", 2.02)  # clv: casa rápida
    streak = a | {"rates": [("L5", 4, 5), ("L20", 14, 20)], "now20": 0.7, "proj_prob": 0.56}
    assert set(picks.versions(streak, 20)) == {"publicada", "minutos", "bajas", "unidades", "clv"}
    assert set(picks.versions(streak | {"missing": 0.3}, 20)) == {"publicada", "minutos", "clv"}  # la de las bajas sigue en secreto
    assert set(picks.versions(streak | {"proj_prob": 0.54}, 20)) == {"minutos", "bajas", "unidades", "clv"}  # la proyección no llega
    assert set(picks.versions(a | {"missing": 0.3}, 20)) == {"clv"}  # "menos de" sin compañeros
    assert set(picks.versions(a | {"proj_prob": 0.51}, 20)) == {"unidades"}  # a favor, pero por poco
    assert set(picks.versions(a | {"price": 1.8, "market_prob": 0.49}, 20)) == set()
    assert picks.versions(a, 9) == {} and picks.versions(a | {"market": "player_threes"}, 20) == {}


def test_new_secret_versions_start_12_hours_before_the_game():
    def game(hours):
        return {"sport": "nba", "start_time": (datetime.now(UTC) + timedelta(hours=hours)).isoformat()}

    steady = [{"minutes": 30}] * 20
    a = {"game": game(6), "market": "player_points", "side": "under", "price": 1.9, "bookmaker": "Paf", "prob": 0.7, "games": steady,
         "rates": [("L5", 5, 5), ("L10", 8, 10), ("L20", 12, 20)], "now20": 0.6, "missing": 0.0, "market_prob": None,
         "proj_prob": 0.5, "books": []}  # fmt: skip
    assert set(picks.versions(a, 20)) == {"receta"}
    assert picks.versions(a | {"game": game(13)}, 20) == {}  # demasiado pronto
    assert set(picks.versions(a | {"side": "over"}, 20)) == {"masde"}  # la receta al otro lado, solo en secreto
    assert not picks.is_pick(a | {"side": "over"}, 20)
    assert picks.is_pick(a, 20) and not picks.is_pick(a | {"star_out": True}, 20)  # sin la estrella no se publica...
    assert set(picks.versions(a | {"star_out": True}, 20)) == {"receta"}  # ...pero se sigue apuntando en secreto
    out_mate = a | {"side": "over", "missing": 0.3, "proj_prob": 0.6, "rates": [("L5", 2, 5), ("L10", 5, 10), ("L20", 10, 20)]}
    assert set(picks.versions(out_mate, 20)) == {"hueco"}
    assert picks.versions(out_mate | {"proj_prob": 0.5}, 20) == {} and picks.versions(out_mate | {"side": "under"}, 20) == {}
    back = a | {"missing": -1.0, "rates": out_mate["rates"]}  # han vuelto sus compañeros: sus números venían altos
    assert set(picks.versions(back, 20)) == {"regreso"}
    assert picks.versions(back | {"side": "over"}, 20) == {} and picks.versions(back | {"missing": -0.9}, 20) == {}
    assert picks.versions(a | {"rates": [("L5", 5, 5), ("L10", 7, 10), ("L20", 12, 20)]}, 20) == {}
    assert picks.versions(a | {"games": [{"minutes": 36}] * 5 + [{"minutes": 30}] * 15}, 20) == {}  # ahora juega bastante más
    assert picks.versions(a | {"price": 1.69}, 20) == {}
    # la justa al 50 % sube a 52,5 % en un "menos de": a 1,95 paga un 2,4 % más y a 2,02, un 6 %
    assert set(picks.versions(a | {"market_prob": 0.5, "price": 1.95}, 20)) == {"receta", "valor2"}
    assert set(picks.versions(a | {"market_prob": 0.5, "price": 2.02}, 20)) == {"receta", "valor", "valor2"}
    assert "valor2" not in picks.versions(a | {"market_prob": 0.5, "price": 1.95, "side": "over"}, 20)
    # "sintope": cualquier cuota, en la casa que más paga, si da un 2 % más que la justa
    high = a | {"side": "over", "price": 8.0, "market_prob": 0.12, "rates": [("L5", 0, 5), ("L10", 1, 10), ("L20", 2, 20)],
                "books": [{"bookmaker": "Paf", "price": 8.0}, {"bookmaker": "Kirolbet", "price": 9.0}]}  # fmt: skip
    v = picks.versions(high, 20)
    assert set(v) == {"sintope"} and (v["sintope"]["bookmaker"], v["sintope"]["price"]) == ("Kirolbet", 9.0)
    assert picks.versions(high | {"market_prob": 0.11}, 20) == {}


def test_star_out_needs_a_recent_scorer_and_a_big_gap():
    boxes = [{1: {"pts": 6}, 2: {"pts": 31}, 3: {"pts": 12}}] * 10
    assert picks.star_out(boxes, picks.missing_mates(boxes, 1, "pts", {2}), {2}, "pts") == 2
    assert not picks.star_out(boxes, picks.missing_mates(boxes, 1, "pts", {3}), {3}, "pts")  # mete 12: no es la estrella
    assert not picks.star_out(boxes, picks.missing_mates(boxes, 1, "pts", set()), set(), "pts")  # nadie de baja
    long_out = [{1: {"pts": 6}, 3: {"pts": 12}}] * 3 + boxes  # ya faltaba: está en las rachas y en las cuotas
    assert not picks.star_out(long_out, picks.missing_mates(long_out, 1, "pts", {2}), {2}, "pts")
    passer = [{1: {"ast": 3}, 2: {"pts": 8, "ast": 6}}] * 10  # reparte juego: solo cuenta en asistencias
    assert picks.star_out(passer, picks.missing_mates(passer, 1, "ast", {2}), {2}, "ast") == 2
    assert not picks.star_out(passer, {2: 2.0}, {2}, "pra")

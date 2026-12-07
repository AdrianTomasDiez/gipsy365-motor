import json
from datetime import UTC, datetime
from pathlib import Path

import httpx

from bet321.collectors import winamax
from bet321.collectors.winamax import bet_rows, parse_state, store, upcoming
from bet321.models import Game, Odds, Player, Team

# recorte de dos páginas de partido reales: Wizards-Magic (NBA) y Celta-Villarreal (LaLiga)
SAMPLE = json.loads((Path(__file__).parent / "winamax_sample.json").read_text(encoding="utf-8"))
NBA, SOCCER = SAMPLE["nba"], SAMPLE["football"]


def _rows(state, sport):
    return {(r["market"], r["side"], r["line"], r["price"], r["player"]) for b in state["bets"].values() for r in bet_rows(b, state, sport)}


def test_parse_preloaded_state_from_html():
    html = f'<html><script>var PRELOADED_STATE = {json.dumps(NBA)};var OTHER = {{"a": 1}};</script></html>'
    assert parse_state(html) == NBA


def test_nba_moneyline_spreads_totals_and_prop_skip_halves_quarters():
    assert _rows(NBA, "nba") == {
        ("h2h", "home", None, 2.9, None), ("h2h", "away", None, 1.45, None),  # "Ganador", no el 1X2 reglamentario
        # hcp es la línea del local en los dos lados
        ("spreads", "home", 9.5, 1.56, None), ("spreads", "away", 9.5, 2.35, None),
        ("spreads", "home", -7.5, 5.2, None), ("spreads", "away", -7.5, 1.15, None),
        ("totals", "over", 217.5, 1.88, None), ("totals", "under", 217.5, 1.88, None),
        ("player_points", "over", 19.5, 1.78, "Desmond Bane"), ("player_points", "under", 19.5, 1.86, "Desmond Bane"),
        ("player_points", "over", 9.5, 1.02, "Desmond Bane"),
    }  # fmt: skip


def test_football_1x2_corners_cards_and_player_lists_skip_halves():
    assert _rows(SOCCER, "football") == {
        ("h2h", "home", None, 2.6, None), ("h2h", "draw", None, 3.45, None), ("h2h", "away", None, 2.45, None),
        ("spreads", "home", 1.5, 1.18, None), ("spreads", "away", 1.5, 4.9, None),
        ("corners_totals", "over", 9.5, 2.1, None), ("corners_totals", "under", 9.5, 1.58, None),
        ("cards_totals", "over", 2.5, 1.08, None), ("cards_totals", "under", 2.5, 4.9, None),
        ("player_goals", "over", 0.5, 2.5, "Borja Iglesias"), ("player_goals", "over", 0.5, 2.75, "Ferran Jutglà"),
        ("player_goals", "over", 0.5, 2.75, "Pablo Durán"),
        ("player_shots_on_target", "over", 0.5, 1.33, "Georges Mikautadze"),
        ("player_shots_on_target", "over", 0.5, 1.35, "Pablo Durán"), ("player_shots_on_target", "over", 0.5, 1.4, "Ferran Jutglà"),
    }  # fmt: skip


def test_store_links_game_and_skips_unknown_players(session):
    wiz, magic = Team(sport="nba", league="nba", name="Washington Wizards", short_name="WAS", external_ids={}), \
        Team(sport="nba", league="nba", name="Orlando Magic", short_name="ORL", external_ids={})  # fmt: skip
    session.add_all([wiz, magic])
    session.flush()
    session.add(Player(team_id=magic.id, name="Desmond Bane", position=None, external_ids={}))
    game = Game(sport="nba", league="nba", start_time=datetime(2026, 11, 28, 22, tzinfo=UTC), home_team_id=wiz.id,
                away_team_id=magic.id, status="scheduled", external_ids={})  # fmt: skip
    session.add(game)
    session.commit()
    removed = {"bets": {"999": None}}  # Winamax manda null al retirar un mercado: no debe romper nada
    result = store([NBA, SOCCER, removed], datetime(2026, 11, 28, 12, tzinfo=UTC))
    assert result == {"matches": 2, "linked": 1, "rows": 11, "skipped_players": 0}  # Celta-Villarreal no existe
    session.expire_all()
    assert session.get(Game, game.id).external_ids == {"winamax": 73719768}
    assert {o.bookmaker for o in session.query(Odds)} == {"Winamax"}


def test_upcoming_drops_started_and_outright_matches():
    outright = {"matchId": 1, "srTournamentId": "sr:tournament:132", "status": "PREMATCH", "matchStart": 1900000000, "competitor1Name": None}
    other = {**next(iter(NBA["matches"].values())), "matchId": 2, "srTournamentId": "sr:tournament:40401"}
    state = {"matches": {"1": outright, "2": other, **NBA["matches"]}}
    assert list(upcoming([state], datetime(2026, 11, 28, tzinfo=UTC))) == [73719768]
    assert upcoming([state], datetime(2026, 11, 29, tzinfo=UTC)) == {}


def test_stops_on_non_200_or_challenge(monkeypatch):
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        return httpx.Response(403, text="<html>captcha</html>") if len(calls) == 1 else httpx.Response(200, text="x")

    monkeypatch.setattr(winamax.httpx, "get", fake_get)
    monkeypatch.setattr(winamax, "MIN_GAP", 0)
    assert winamax.sync(full=True) == {"pages": 0, "matches": 0, "linked": 0, "rows": 0, "skipped_players": 0}
    assert len(calls) == 1  # sin reintentos ni más páginas

    calls.clear()
    monkeypatch.setattr(winamax.httpx, "get", lambda url, **kw: calls.append(url) or httpx.Response(200, text="<p>Verifying you are human</p>"))
    assert winamax.sync()["pages"] == 0
    assert len(calls) == 1


def test_two_stat_player_combos():
    from bet321.notify.card import stat_value

    state = {"outcomes": {"1": {"code": "over"}, "2": {"code": "under"}}, "odds": {"1": 1.8, "2": 1.95}}
    bet = {"marketId": 9056, "betTitle": "Total del jugador (puntos + rebotes) - Giannis Antetokounmpo",
           "specialBetValue": "player=sr:player:607336|total=41.5", "outcomes": [1, 2]}
    assert {(r["market"], r["side"], r["line"], r["player"]) for r in bet_rows(bet, state, "nba")} == {
        ("player_points_rebounds", "over", 41.5, "Giannis Antetokounmpo"),
        ("player_points_rebounds", "under", 41.5, "Giannis Antetokounmpo")}
    assert {winamax.MARKETS[("nba", m)] for m in (9054, 9055, 9179, 9180)} == {"player_points_assists", "player_rebounds_assists"}
    stats = {"pts": 30, "reb": 12, "ast": 5}
    assert (stat_value(stats, "pr"), stat_value(stats, "pa"), stat_value(stats, "ra")) == (42, 35, 17)

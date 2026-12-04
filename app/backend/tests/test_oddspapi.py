import json
from datetime import UTC, datetime
from pathlib import Path

from bet321.collectors.oddspapi import budget_ok, fixture_rows, link, same_team
from bet321.models import Game, Team

# recorte de una respuesta real de bet365.es: Wizards-Magic (NBA) y Racing-Deportivo (LaLiga)
NBA, SOCCER = json.loads((Path(__file__).parent / "oddspapi_sample.json").read_text(encoding="utf-8"))


def _rows(fx):
    return {(r["market"], r["side"], r["line"], r["price"], r["player"]) for r in fixture_rows(fx)}


def test_nba_h2h_totals_spreads_and_props():
    assert _rows(NBA) == {
        ("h2h", "home", None, 2.37, None), ("h2h", "away", None, 1.55, None),
        ("totals", "over", 219.5, 1.95, None), ("totals", "under", 219.5, 1.76, None),
        # la línea del mercado es la del local (participant1) en los dos lados
        ("spreads", "home", 3.5, 1.92, None), ("spreads", "away", 3.5, 1.82, None),
        ("player_points", "over", 44.5, 20.0, "Franz Wagner"), ("player_points", "over", 44.5, 36.0, "Anthony Davis"),
    }  # fmt: skip
    assert {r["bookmaker"] for r in fixture_rows(NBA)} == {"Bet365"}


def test_football_1x2_totals_team_goals_and_player_prop_skip_unknown_markets():
    assert _rows(SOCCER) == {
        ("h2h", "home", None, 2.25, None), ("h2h", "draw", None, 3.7, None), ("h2h", "away", None, 2.7, None),
        ("totals", "over", 6.5, 15.0, None), ("totals", "under", 6.5, 1.03, None),
        ("team_totals_home", "over", 2.5, 3.75, None), ("team_totals_home", "under", 2.5, 1.25, None),
        ("player_goals", "over", 2.5, 126.0, "Jonathan Asp Jensen"), ("player_goals", "over", 2.5, 126.0, "Andre Almeida"),
    }  # fmt: skip


def test_inactive_prices_and_other_books_are_skipped():
    fx = json.loads(json.dumps(SOCCER))
    fx["bookmakerOdds"]["bet365.es"]["markets"]["101"]["outcomes"]["102"]["players"]["0"]["active"] = False
    fx["bookmakerOdds"]["pinnacle"] = fx["bookmakerOdds"]["bet365.es"]
    assert ("h2h", "draw", None, 3.7, None) not in _rows(fx)
    assert {r["bookmaker"] for r in fixture_rows(fx)} == {"Bet365"}


def test_tolerant_team_names():
    assert same_team("Atletico Madrid", "Atlético de Madrid")
    assert same_team("Deportivo Alaves", "Alavés")
    assert same_team("RC Deportivo de A Coruna", "Deportivo La Coruña")
    assert same_team("LA Clippers", "Los Angeles Clippers")
    assert not same_team("Real Madrid", "Real Sociedad")
    assert not same_team("Manchester City", "Manchester United")


def test_link_by_names_and_time_window(session):
    teams = [Team(sport="football", league="laliga", name=n, short_name=n, external_ids={})
             for n in ("Alavés", "Espanyol", "Barcelona", "Getafe")]  # fmt: skip
    session.add_all(teams)
    session.flush()
    alaves, espanyol, barca, getafe = teams
    kw = {"sport": "football", "league": "laliga", "status": "scheduled", "external_ids": {"oddsapi": "x"}}
    game = Game(start_time=datetime(2026, 12, 4, 20, tzinfo=UTC), home_team_id=alaves.id, away_team_id=espanyol.id, **kw)
    other = Game(start_time=datetime(2026, 12, 4, 21, tzinfo=UTC), home_team_id=barca.id, away_team_id=getafe.id, **kw)
    session.add_all([game, other])
    session.flush()
    names = {"1": "Deportivo Alaves", "2": "Espanyol Barcelona", "3": "Real Madrid"}
    fixtures = [
        {"fixtureId": "f1", "participant1Id": 1, "participant2Id": 2, "sportId": 10, "tournamentId": 8, "startTime": "2026-12-04T20:00:00.000Z"},
        {"fixtureId": "f2", "participant1Id": 3, "participant2Id": 2, "sportId": 10, "tournamentId": 8, "startTime": "2026-12-04T20:00:00.000Z"},
    ]  # fmt: skip
    assert link(session, fixtures, names) == {"f1": game}
    assert game.external_ids == {"oddsapi": "x", "oddspapi": "f1"}


def test_budget_guard():
    day10 = datetime(2026, 11, 10, 9, tzinfo=UTC)  # ritmo: 250 × 10/30 ≈ 83 (+10)
    assert budget_ok(80, 250, day10)
    assert not budget_ok(95, 250, day10)
    assert not budget_ok(235, 250, datetime(2026, 11, 30, tzinfo=UTC))  # solo quedan 15
    assert budget_ok(5, 250, datetime(2026, 11, 1, tzinfo=UTC))


def test_confirming_picks_needs_room_below_the_monthly_pace():
    from datetime import UTC, datetime

    from bet321.collectors.oddspapi import budget_ok

    day10 = datetime(2026, 12, 10, tzinfo=UTC)  # ritmo: 250 · 10/31 ≈ 81
    assert budget_ok(85, 250, day10) and not budget_ok(85, 250, day10, -10)  # la franja sí; confirmar, no
    assert budget_ok(70, 250, day10, -10)



def test_bet365_skips_two_way_player_over_under_but_keeps_logros_and_betway():
    two_way = {
        "111708": {
            "outcomes": {
                "111708": {"players": {
                    "p1": {"active": True, "price": 1.9, "playerName": "James, LeBron"},
                    "p2": {"active": True, "price": 2.4, "playerName": "Davis, Anthony"},
                }},
                "111709": {"players": {"p1": {"active": True, "price": 1.85, "playerName": "James, LeBron"}}},
            }
        }
    }
    fx = {"bookmakerOdds": {"bet365.es": {"markets": two_way}, "betway.es": {"markets": two_way}}}
    rows = {(r["bookmaker"], r["player"], r["side"], r["line"]) for r in fixture_rows(fx)}
    assert ("Bet365", "Anthony Davis", "over", 19.5) in rows
    assert ("Bet365", "LeBron James", "over", 19.5) not in rows
    assert ("Bet365", "LeBron James", "under", 19.5) not in rows
    assert ("Betway", "LeBron James", "over", 19.5) in rows
    assert ("Betway", "LeBron James", "under", 19.5) in rows


def test_bwin_skips_ghost_outcomes_from_old_event_id():
    fx = {
        "bookmakerOdds": {
            "bwin.es": {
                "bookmakerFixtureId": "6:51879",
                "markets": {
                    "11246": {  # totals 220.5 huérfano de un eventId numérico antiguo
                        "outcomes": {
                            "11246": {"players": {"0": {"active": True, "price": 1.75, "betslip": "https://sports.bwin.es/en/sports/events/20148842?options=20148842-1"}}},
                            "11247": {"players": {"0": {"active": True, "price": 2.1, "betslip": "https://sports.bwin.es/en/sports/events/20148842?options=20148842-2"}}},
                        }
                    },
                    "11248": {  # totals 221.5 vigente del partido actual
                        "outcomes": {
                            "11248": {"players": {"0": {"active": True, "price": 1.9, "betslip": "https://sports.bwin.es/en/sports/events/6:51879?options=6:51879-1"}}},
                            "11249": {"players": {"0": {"active": True, "price": 1.9, "betslip": "https://sports.bwin.es/en/sports/events/6:51879?options=6:51879-2"}}},
                        }
                    },
                },
            }
        }
    }
    assert _rows(fx) == {
        ("totals", "over", 221.5, 1.9, None),
        ("totals", "under", 221.5, 1.9, None),
    }

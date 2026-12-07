from datetime import UTC, datetime, timedelta

from bet321 import board_api
from tests.test_card import _pick

SOON = (datetime.now(UTC) + timedelta(hours=5)).isoformat()


def _analysis(i, line=8.5, side="over", price=1.92, is_pick=True):
    a = _pick()
    a["game"] = {**a["game"], "id": 1, "sport": "nba", "start_time": SOON}
    a["player"] = {"id": i, "name": f"Jugador {i}"}
    a |= {"line": line, "side": side, "price": price, "sharp_prob": 0.6,
          "rates": [["L5", 4, 5], ["L10", 9, 10], ["L20", 17, 20], ["H2H", 1, 2], ["Temporada", 15, 18]], "strip": [True] * 10, "alternatives": [],
          "cards": [{"split": "L10", "text": "10 partidos seguidos", "hits": 10, "n": 10, "strip": [True] * 10},
                    {"split": "H2H", "text": "1 de 2", "hits": 1, "n": 2, "strip": [True, False]}]}
    return a, 20 if is_pick else 3


def test_props_main_line_detail_and_insights(client, monkeypatch):
    board_api._cache.clear()
    rows = [_analysis(1, 8.5, price=1.95), _analysis(1, 12.5, price=3.4), _analysis(1, 8.5, "under", 1.85)]
    monkeypatch.setattr(board_api, "prop_rows", lambda s, sport, within: iter(rows))
    monkeypatch.setattr(board_api, "find_team_picks", lambda s: [])
    main = client.get("/api/props?sport=nba").json()
    assert {(r["line"], r["side"]) for r in main} == {(8.5, "over"), (8.5, "under")}  # la línea más equilibrada
    assert len(client.get("/api/props?sport=nba&alt_lines=true").json()) == 3
    detail = client.get(f"/api/props/{main[0]['key']}?sport=nba").json()
    assert len(detail["lines"]) == 3 and detail["insights"][0]["split"] == "L10"
    assert client.get("/api/props/nope?sport=nba").status_code == 404
    insights = client.get("/api/insights?sport=nba").json()
    assert {c["split"] for c in insights} == {"L10"}  # el H2H de 2 partidos no llega al mínimo de 5
    picks = client.get("/api/picks").json()
    # uno por jugador y partido, con la apuesta del plan: unidades × 1 € (1 % de 100 €)
    assert len(picks) == 1 and picks[0]["stake"] == picks[0]["units"] * 1
    assert client.get("/api/bankroll").json()["summary"]["bank"] == 100.0

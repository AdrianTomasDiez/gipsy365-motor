from bet321.web_export import _public, data_name


def test_data_name_matches_the_web_worker():
    # mismos valores que app/web/test/site.test.js
    assert data_name("/api/props?sport=nba") == "12279f4b5c059e97854f.json"
    assert data_name("/api/props/2729%3A252%3Aplayer_assists%3A4.5%3Aover?sport=nba") == "1248d227b32baf40d04b.json"
    assert data_name("/api/arbitrage?") == "7161172d69fc88c37a76.json"


def test_seo_data_keeps_the_bet_that_changes_most_between_books():
    from bet321.web_export import seo_data

    def prop(pid, line, *prices, game=7):
        return {"game": {"id": game}, "player": {"id": pid, "name": f"J{pid}"}, "label": f"Más de {line}", "market": "player_points",
                "books": [{"bookmaker": b, "price": p} for b, p in zip("ABC", prices, strict=False)], "rates": {"L10": [6, 10]}}  # fmt: skip

    out = seo_data([prop(1, 10.5, 1.8, 2.0), prop(1, 12.5, 2.4, 2.1, 2.9), prop(2, 5.5, 1.9), prop(3, 5.5, 1.9, 1.92), prop(4, 5.5, 1.5, 3.0), prop(5, 5.5, 2.0, 1.8, game=8)])
    assert [(r["player"]["id"], r["label"], r["price"], r["bookmaker"], r["low"]["price"]) for r in out["props"]] == [
        (1, "Más de 12.5", 2.9, "C", 2.1), (5, "Más de 5.5", 2.0, "A", 1.8)]  # sin una sola casa, sin diferencia y sin la que huele a error
    assert {g: len(r) for g, r in out["games"].items()} == {"7": 1, "8": 1} and len(out["players"]) == 5


def test_vip_payload_matches_the_public_index():
    from bet321.web_export import vip_payload

    picks = [{"id": 8, "stake": 3, "vip": False}, {"id": 9, "vip": True, "stake": 2, "key": "k"}]
    out = vip_payload(picks)
    assert [v["idx"] for v in out] == [1]  # el pick censurado lleva game.id = -(idx + 1)
    assert out[0]["pick"]["stake"] is None and out[0]["pick"]["key"] == "k"
    assert out[0]["pick"]["id"] == 9  # con él, la web lo junta con la apuesta de quien lo ha apostado


def test_public_export_hides_the_owner():
    bank = {
        "summary": {"user": "123", "name": "dueño", "bank": 195.0},
        "system": {"units": 3.6},
        "start": 200.0,
        "series": [{"date": None, "bank": 200.0}],
        "picks": [{"id": 1, "stake": 3.86, "profit": 2.1, "placed": True, "units": 2}],
    }
    out = _public("/api/bankroll", bank)
    assert out["summary"] is None and out["start"] is None and out["series"] == []
    assert out["picks"] == [{"id": 1, "stake": None, "profit": None, "placed": None, "units": 2}]
    assert out["system"] == {"units": 3.6}
    assert _public("/api/picks", [{"stake": 1.9, "units": 1}]) == [{"stake": None, "units": 1}]


def test_live_hides_pending_vip_and_sends_it_to_vip_people():
    from bet321.web_export import live_vip_payload

    def pick(i, start, **kw):
        return {"id": i, "game": {"start_time": start}, "vip": True, "result": None} | kw

    past, future = "2026-12-19T20:00:00+00:00", "2026-12-19T23:00:00+00:00"
    body = {"games": [], "picks": [pick(1, past), pick(2, future), pick(3, past, result="win"), pick(4, past, vip=False)]}
    assert [p["id"] for p in _public("/api/live", body)["picks"]] == [3, 4]
    # el que no ha empezado ya va en vip_payload (sale de /api/picks)
    assert [(v["idx"], v["pick"]["id"]) for v in live_vip_payload(body, "2026-12-19T21:00:00+00:00")] == [(None, 1)]

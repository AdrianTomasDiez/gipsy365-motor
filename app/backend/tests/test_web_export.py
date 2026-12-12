from bet321.web_export import _public, data_name


def test_data_name_matches_the_web_worker():
    # mismos valores que app/web/test/site.test.js
    assert data_name("/api/props?sport=nba") == "12279f4b5c059e97854f.json"
    assert data_name("/api/props/2729%3A252%3Aplayer_assists%3A4.5%3Aover?sport=nba") == "1248d227b32baf40d04b.json"
    assert data_name("/api/arbitrage?") == "7161172d69fc88c37a76.json"


def test_vip_payload_matches_the_public_index():
    from bet321.web_export import vip_payload

    picks = [{"stake": 3, "vip": False}, {"vip": True, "stake": 2, "key": "k"}]
    out = vip_payload(picks)
    assert [v["idx"] for v in out] == [1]  # el pick censurado lleva game.id = -(idx + 1)
    assert out[0]["pick"]["stake"] is None and out[0]["pick"]["key"] == "k"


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

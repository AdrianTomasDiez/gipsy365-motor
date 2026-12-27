from datetime import UTC, datetime

from bet321.notify.discord import BOOK_COLORS, match_url, pick_embed


def test_match_url_and_freshness_in_pick_embed():
    assert "Paf" in BOOK_COLORS
    base_game = {
        "id": 10,
        "sport": "nba",
        "league": "nba",
        "start_time": "2026-12-04T01:00:00+00:00",
        "home": {"name": "Miami Heat", "short_name": "MIA"},
        "away": {"name": "Washington Wizards", "short_name": "WAS"},
        "external_ids": {"winamax": 73719848, "kambi": 10223344},
    }
    for book, expected in [
        ("Winamax", "https://www.winamax.es/apuestas-deportivas/match/73719848"),
        ("LeoVegas", "https://www.leovegas.es/apuestas-deportivas#event/10223344"),
        ("Paf", "https://www.paf.es/apuestas#event/10223344"),
        ("Bet365", None),
    ]:
        pick = {
            "game": base_game, "market": "player_points", "player": {"id": 1, "name": "Bam Adebayo"},
            "stat": "pts", "games": [{"stats": {"pts": v}} for v in [25] * 8 + [10] * 7],
            "side": "over", "line": 19.5, "price": 1.90, "implied": 1 / 1.90, "prob": 0.70,
            "market_prob": 0.50, "bookmaker": book, "units": 1.5,
            "fetched_at": datetime(2026, 12, 3, 23, 50, tzinfo=UTC),
        }
        assert match_url(pick) == expected
        emb = pick_embed(pick)
        assert "8 de sus últimos 10 partidos" in emb["description"] and "70%" not in emb["description"]  # la del modelo, no
        names = {f["name"]: f["value"] for f in emb["fields"]}
        assert names["Cuota vista"] == f"1,90 en {book} · <t:1796341800:f> (<t:1796341800:R>)"
        if expected:
            assert emb["url"] == expected
            assert expected in names["Enlace directo"]
        else:
            assert "Enlace directo" not in names

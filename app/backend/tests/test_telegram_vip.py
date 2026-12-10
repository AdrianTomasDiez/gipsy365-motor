from datetime import UTC, datetime
from types import SimpleNamespace

from bet321.notify import alerts, card, discord, telegram
from bet321.web_export import _public


def _sample_pick(sport="nba", price=2.0, prob=0.60, ev_boost=0.0, pid=1, gid=10):
    # conservative_prob = implied + 0.25*(prob - implied); ajustamos prob para controlar el EV
    implied = 1 / price
    return {
        "game": {
            "id": gid,
            "sport": sport,
            "league": "nba" if sport == "nba" else "laliga",
            "start_time": "2026-12-10T22:00:00+00:00",
            "home": {"id": 1, "name": "Home", "short_name": "HOM"},
            "away": {"id": 2, "name": "Away", "short_name": "AWY"},
        },
        "player": {"id": pid, "name": f"Player {pid}"},
        "market": "player_points",
        "stat": "pts",
        "side": "over",
        "bet_side": "over",
        "line": 20.5,
        "bet_line": 20.5,
        "label": "Más de 20.5 Puntos",
        "bookmaker": "Winamax",
        "price": price,
        "implied": implied,
        "prob": prob + ev_boost,
        "edge": (prob + ev_boost) - implied,
        "units": 1.0,
        "reasons": ["8 de sus últimos 10 partidos"],
        "games": [{"home": True, "opponent": {"short_name": "AWY"}, "stats": {"pts": 25}} for _ in range(5)],
    }


def test_select_vip_single_and_tie():
    p1 = _sample_pick(prob=0.80, pid=1)
    p2 = _sample_pick(prob=0.796, pid=2)
    p3 = _sample_pick(prob=0.794, pid=3)
    p4 = _sample_pick(prob=0.793, pid=4)  # límite de 3
    items = [(f"k{i}", 10 - i, p) for i, p in enumerate((p1, p2, p3, p4), start=1)]
    chosen = alerts.select_vip(None, items, set())
    assert [k for k, _, _ in chosen] == ["k1", "k2", "k3"]


def test_select_vip_skips_low_ev_and_seen():
    low = _sample_pick(prob=0.52)  # EV prudente ~ 1% < 6%
    assert alerts.select_vip(None, [("k1", 1.0, low)], set()) == []
    good = _sample_pick(prob=0.74)
    day = alerts.matchday(good["game"]["start_time"])
    assert alerts.select_vip(None, [("k1", 1.0, good)], {f"vip:nba:{day}"}) == []


def test_telegram_texts_and_positive_summary():
    p = _sample_pick(prob=0.74)
    cap = telegram.vip_caption(p)
    assert "GIPSY365 VIP" in cap
    assert "Player 1" in cap
    assert "juegoseguro.es" in cap

    teaser = telegram.public_vip_teaser(p)
    assert "Player 1" not in teaser
    assert "Winamax" not in teaser
    assert "2.00" in teaser

    loss_only = [SimpleNamespace(result="loss", bet="A", title="A", price=2.0, units=1.0)]
    assert telegram.positive_summary_text(loss_only, "10/12") is None

    mixed = [
        SimpleNamespace(result="win", bet="Player 1 +20.5", title="T", price=2.10, units=1.0),
        SimpleNamespace(result="loss", bet="Player 2", title="T", price=1.90, units=1.0),
    ]
    txt = telegram.positive_summary_text(mixed, "10/12")
    assert txt is not None
    assert "+1.10 u" in txt
    assert "Player 2" not in txt
    assert telegram.WEB_URL in txt


def test_render_vip_pick_png():
    png = card.render_vip_pick(_sample_pick(prob=0.74))
    assert png.startswith(b"\x89PNG")


def test_human_pick_tweet():
    p = _sample_pick(prob=0.74)
    p["reasons"] = ["8 de sus últimos 10 partidos"]
    txt = discord.human_pick_tweet([p])
    assert "Player 1" in txt
    assert "🎯" not in txt
    assert discord.tweet_len(txt) <= discord.TWEET_MAX


def test_web_export_censors_vip():
    pick = {
        "key": "k",
        "game": {"id": 99, "sport": "nba", "league": "nba", "start_time": "2026-12-10T22:00:00+00:00",
                 "home": {"id": 1, "name": "Lakers", "short_name": "LAL"},
                 "away": {"id": 2, "name": "Celtics", "short_name": "BOS"}},
        "player": {"id": 7, "name": "LeBron James"},
        "title": None,
        "label": "Más de 20.5 Puntos",
        "bookmaker": "Bet365",
        "price": 2.05,
        "implied": 0.48,
        "prob": 0.65,
        "edge": 0.17,
        "rates": {},
        "insights": ["racha"],
        "alternatives": [{"bookmaker": "Winamax", "price": 2.0}],
        "books": [{"bookmaker": "Bet365", "price": 2.05}],
        "pros": ["pro"],
        "cons": [],
        "strip": [True],
        "url": "https://bet365.es",
        "espn": None,
        "line": 20.5,
        "sent": {"bookmaker": "Bet365", "price": 2.05, "at": "2026-12-10T20:00:00+00:00"},
        "stake": 10.0,
        "units": 1.0,
        "vip": True,
    }
    res = _public("/api/picks", [pick])
    assert res[0]["player"] is None
    assert res[0]["bookmaker"] == "VIP"
    assert res[0]["game"]["home"]["short_name"] == "VIP"
    assert res[0]["price"] == 2.05
    assert res[0]["vip"] is True

    bank = _public("/api/bankroll", {
        "summary": {"bank": 100},
        "start": 100,
        "series": [],
        "picks": [
            {"id": 1, "title": "LeBron +20.5", "bookmaker": "Bet365", "result": None, "vip": True, "stake": 5, "profit": None, "placed": True},
            {"id": 2, "title": "Curry +25.5", "bookmaker": "Bet365", "result": "win", "vip": True, "stake": 5, "profit": 5, "placed": True},
        ],
    })
    assert "LeBron" not in bank["picks"][0]["title"]
    assert bank["picks"][1]["title"] == "Curry +25.5"

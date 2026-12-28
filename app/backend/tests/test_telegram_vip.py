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


def test_vip_waits_until_6h_before_the_first_game(session):
    # 13/12/2026: el VIP de la jornada se decide 6 h antes de su primer partido, con todos los candidatos de entonces
    from datetime import timedelta

    from bet321.models import Game, Team

    first = datetime(2026, 12, 11, 0, 0, tzinfo=UTC)  # 1:00 en Madrid: jornada del 10/12
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add_all([Game(id=1, sport="nba", league="nba", start_time=first, home_team_id=1, away_team_id=2, status="scheduled"),
                     Game(id=2, sport="nba", league="nba", start_time=first + timedelta(hours=3), home_team_id=2,
                          away_team_id=1, status="scheduled")])
    session.commit()
    day = alerts.matchday(first)
    early = alerts.vip_ready(session, first - timedelta(hours=10))
    late = alerts.vip_ready(session, first - timedelta(hours=6))
    assert not early("nba", day) and late("nba", day)
    assert late("football", day)  # sin partidos conocidos: no se espera
    good = _sample_pick(prob=0.74)
    assert alerts.select_vip(None, [("k1", 1.0, good)], set(), early) == []
    assert [k for k, _, _ in alerts.select_vip(None, [("k1", 1.0, good)], set(), late)] == ["k1"]


def test_picks_below_5_percent_model_ev_are_not_candidates(monkeypatch):
    # 13/12/2026: con menos de +5 % de EV del modelo los picks perdían dinero (3-9): no salen
    low, ok = _sample_pick(prob=0.52, pid=1), _sample_pick(prob=0.53, pid=2)  # cuota 2,00: EV +4 % y +6 %
    monkeypatch.setattr(alerts, "find_picks", lambda s: [low, ok])
    monkeypatch.setattr(alerts, "list_arbitrage", lambda s: [])
    monkeypatch.setattr(alerts, "value_bets", lambda s, min_ev: [])
    out = alerts._candidates(None, alerts.defaultdict(list))
    assert [p["player"]["id"] for _, _, p in out["PICKS_NBA"]] == [2]


def test_vip_candidates_are_held_back_until_the_decision(monkeypatch):
    # antes de la hora de decidir, un pick de +8 % no sale en el canal público ni en el VIP; el resto sí
    good, normal = _sample_pick(prob=0.74, pid=1), _sample_pick(prob=0.53, pid=2)
    monkeypatch.setattr(alerts, "candidates", lambda s: {"PICKS_NBA": [("k-good", 2.0, good), ("k-normal", 1.0, normal)]})
    monkeypatch.setattr(alerts.tracking, "pick_units", lambda s, p: 1.0)
    monkeypatch.setattr(alerts, "vip_ready", lambda s: lambda sport, day: False)
    assert alerts.send_alerts(dry_run=True) == {"PICKS_NBA": ["k-normal"]}
    monkeypatch.setattr(alerts, "vip_ready", lambda s: lambda sport, day: True)
    out = alerts.send_alerts(dry_run=True)
    assert out["VIP_PRIVATE"] == ["k-good"] and out["PICKS_NBA"] == ["k-normal"]


def test_telegram_texts_and_jornada_summary():
    now = datetime(2026, 12, 10, 12, tzinfo=UTC)
    p = _sample_pick(prob=0.74)
    cap = telegram.vip_caption(p, now)
    assert "PICK VIP" in cap and "Player 1 · Más de 20,5 puntos" in cap
    assert "Cuota <b>2,00</b>" in cap and "No apostar por debajo de" in cap
    assert "Hoy a las 23:00" in cap and "juegoseguro.es" in cap
    assert "5 de sus últimos 5 partidos" in cap and "74" not in cap and "Ventaja" not in cap  # la del modelo sale inflada

    teaser = telegram.public_vip_teaser(p, None)
    assert "Player 1" not in teaser and "Winamax" not in teaser
    assert "2,00" in teaser and "23:00" not in teaser and "Empieza" not in teaser
    assert "Probabilidad" not in teaser  # la del modelo sale inflada: en público no se promete

    last = SimpleNamespace(result="win", bet="A", title="A", price=2.0, units=1.0, value=25, vip=True)
    few = {"won": 1, "decided": 1, "units": 1.0, "last": last, "last_units": 1.0}
    assert "Último VIP: ✅ ganado (+1,00 u)" in telegram.public_vip_teaser(p, few)
    many = {"won": 7, "decided": 10, "units": 4.3, "last": last, "last_units": 1.0}
    assert "7 de 10" in telegram.record_line(many)

    pub = telegram.public_pick_caption(p, "Lo ha cumplido en 9 de sus últimos 10 partidos.", 0, now)
    assert "Home vs Away" in pub and "vale hasta" in pub and "9 de sus últimos 10" in pub and "gratis" not in pub

    assert telegram.jornada_summary_text([], "10/12") is None
    mixed = [
        SimpleNamespace(result="loss", bet="Player 2", title="T", price=1.90, units=1.0, value=10, vip=False),
        SimpleNamespace(result="win", bet="Player 1 +20.5", title="T", price=2.10, units=1.0, value=25, vip=True),
    ]
    txt = telegram.jornada_summary_text(mixed, "10/12")
    assert "1 de 2 · +0,10 u" in txt
    assert txt.index("Player 1") < txt.index("Player 2")  # el VIP, arriba
    assert "★ VIP" in txt and "−1" not in txt and "-1,00 u" in txt

    res = telegram.vip_result_text(mixed[1], few)
    assert "VIP GANADO" in res and "Hizo <b>25</b>" in res and "+1,10 u" in res
    assert "Solo hay 1 partido" in telegram.no_vip_text("nba", 1)


def test_when_labels():
    now = datetime(2026, 12, 11, 12, tzinfo=UTC)
    assert telegram._when("2026-12-12T01:00:00+00:00", now) == "Esta madrugada a las 02:00"
    assert telegram._when("2026-12-12T17:30:00+00:00", now) == "Mañana a las 18:30"
    assert telegram._when("2026-12-14T19:00:00+00:00", now) == "14/12 a las 20:00"


def test_vip_teaser_png():
    p = _sample_pick(prob=0.74)
    assert card.vip_heat({"L5": [5, 5], "L10": [8, 10], "L20": [13, 20]}) == {"L5": 3, "L10": 2, "L20": 1}
    assert card.render_vip_teaser(p).startswith(b"\x89PNG")  # sin racha
    p["rates"] = [["L5", 5, 5], ["L10", 8, 10], ["Sin Tatum", 3, 4]]
    assert card.render_vip_teaser(p).startswith(b"\x89PNG")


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
        "market": "player_points",
        "stat": "pts",
        "side": "over",
        "rates": {"L5": [5, 5], "L10": [8, 10], "L20": [12, 20], "H2H": [2, 2]},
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
    res = _public("/api/picks", [pick | {"id": 7}])
    assert res[0]["player"] is None and res[0]["id"] is None
    assert res[0]["bookmaker"] == "VIP"
    assert res[0]["game"]["home"]["short_name"] == "VIP"
    assert res[0]["price"] == 2.05
    assert res[0]["vip"] is True
    # ni el mercado ni la racha exacta: con ellos y la cuota se encontraría en Props
    assert res[0]["market"] == "vip" and res[0]["rates"] == {}
    assert res[0]["heat"] == {"L5": 3, "L10": 2, "L20": 1}

    bank = _public("/api/bankroll", {
        "summary": {"bank": 100},
        "start": 100,
        "series": [],
        "picks": [
            {"id": 1, "title": "LeBron +20.5", "bookmaker": "Bet365", "result": None, "vip": True, "stake": 5, "profit": None, "placed": True,
             "day": "2026-12-27", "game": {"id": 7}, "player": {"id": 1, "name": "LeBron James"}, "team": 3, "label": "Más de 20.5", "market": "player_points"},
            {"id": 2, "title": "Curry +25.5", "bookmaker": "Bet365", "result": "win", "vip": True, "stake": 5, "profit": 5, "placed": True},
        ],
    })
    assert "LeBron" not in str(bank["picks"][0])  # ni en el título ni en los datos para agrupar el historial
    assert all(bank["picks"][0][k] is None for k in ("game", "player", "team", "label", "market")) and bank["picks"][0]["day"] == "2026-12-27"
    assert bank["picks"][1]["title"] == "Curry +25.5"


def test_no_vip_notice_once_and_only_without_vip(monkeypatch):
    from bet321.db import SessionLocal
    from bet321.models import Game, PickLog, Team

    sent = []
    monkeypatch.setattr(telegram, "send_no_vip", lambda sport, games, silent=False: sent.append((sport, games)) or True)
    start = datetime(2026, 12, 12, 1, tzinfo=UTC)  # 02:00 en Madrid
    with SessionLocal() as s:
        s.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                   Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
        s.flush()
        s.add(Game(id=1, sport="nba", league="nba", start_time=start, home_team_id=1, away_team_id=2, status="scheduled"))
        s.add(PickLog(key="k1", sent_at=start, game_id=1, sport="nba", market="player_points", side="over", title="t",
                      bookmaker="Paf", price=1.5, prob=0.7, units=1.0, stake=0.0))
        s.commit()
    assert alerts.no_vip_notice(datetime(2026, 12, 11, 21, tzinfo=UTC)) == 0  # 4 h antes: aún no
    assert alerts.no_vip_notice(datetime(2026, 12, 11, 22, 30, tzinfo=UTC)) == 1
    assert alerts.no_vip_notice(datetime(2026, 12, 11, 23, tzinfo=UTC)) == 0  # una vez por jornada
    assert sent == [("nba", 1)]
    with SessionLocal() as s:
        s.add(Game(id=2, sport="nba", league="nba", start_time=start.replace(day=13), home_team_id=1, away_team_id=2, status="scheduled"))
        s.add(PickLog(key="k2", sent_at=start, game_id=2, sport="nba", market="player_points", side="over", title="t",
                      bookmaker="Paf", price=1.5, prob=0.7, units=1.0, stake=0.0, vip=True))
        s.commit()
    assert alerts.no_vip_notice(datetime(2026, 12, 12, 22, 30, tzinfo=UTC)) == 0  # con VIP, nada

from datetime import UTC, datetime, timedelta
from threading import Barrier

from bet321 import cloud

NOW = datetime(2026, 12, 2, 9, 30, tzinfo=UTC)  # 10:30 en Madrid


def test_tick_runs_morning_and_each_slot_once(monkeypatch):
    calls = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: calls.append(fn.__name__))
    slot = NOW + timedelta(minutes=4)
    monkeypatch.setattr(cloud, "_slots", lambda now: [(slot, {"basketball_nba"}), (NOW + timedelta(hours=5), {"x"})])
    did = cloud.tick(NOW)
    assert did[0] == "mañana" and did[1].startswith("franja") and "settle_and_report" in calls
    assert calls.count("run_scheduled") == 2  # OddsPapi + The Odds API (una liga): solo la franja próxima
    calls.clear()
    did = cloud.tick(NOW + timedelta(minutes=5))  # GitHub repite la pasada: ni mañana ni franja otra vez
    assert did[0] == "Winamax" and "settle_and_report" not in calls and "run_scheduled" not in calls
    assert {"sync_books", "sync_injuries", "check_placed"} <= set(calls)
    calls.clear()
    cloud.tick(NOW + timedelta(minutes=15))  # :45, sin franja: también busca picks (en cada pasada)
    assert "safe_send_alerts" in calls and "check_placed" in calls


def test_books_are_fetched_together_and_one_failing_does_not_stop_the_rest(monkeypatch):
    stored, asked = [], []
    meet = Barrier(4, timeout=5)  # solo se abre si las cuatro bajan a la vez

    def fetch(name):
        def run(*args):
            meet.wait()
            asked.append((name, args))
            if name == "kambi":
                raise RuntimeError("caída")
            return [name], NOW
        return run

    for name in ("winamax", "kambi", "kirolbet", "daznbet"):
        monkeypatch.setattr(getattr(cloud, name), "fetch", fetch(name))
        monkeypatch.setattr(getattr(cloud, name), "store", lambda data, at: stored.append((data[0], at)))
    cloud.sync_books(True)
    assert stored == [("winamax", NOW), ("kirolbet", NOW), ("daznbet", NOW)]
    assert dict(asked)["winamax"] == (True, True) and dict(asked)["kambi"] == (True,)


def test_everything_is_read_every_ten_minutes_and_only_the_near_nba_in_between(monkeypatch):
    quick = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: quick.append(a[0]) if fn.__name__ == "sync_books" else None)
    monkeypatch.setattr(cloud, "_slots", lambda now: [])
    for minute in (30, 33, 36, 41, 44):
        cloud.tick(NOW.replace(minute=minute))
    assert quick == [False, True, True, False, True]


def test_each_pass_feeds_the_status_panel(monkeypatch):
    calls = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: calls.append(fn.__name__))
    monkeypatch.setattr(cloud, "_slots", lambda now: [])
    cloud.tick(NOW + timedelta(minutes=15))
    assert "clean_channels" in calls and "report_status" in calls


def test_report_status_pushes_the_odds_api_usage(monkeypatch):
    from bet321.collectors import oddspapi

    sent = []
    monkeypatch.setattr(oddspapi, "account", lambda: (71, 250))
    monkeypatch.setattr(cloud.worker, "status", lambda odds: sent.append(odds) or True)
    assert cloud.report_status() is True and sent == [{"used": 71, "limit": 250}]


def test_settles_as_soon_as_a_pick_game_should_be_over(session, monkeypatch):
    from bet321.models import Game, PickLog, Team

    calls = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: calls.append(fn.__name__))
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=(NOW - timedelta(hours=2)).replace(tzinfo=None),
                     home_team_id=1, away_team_id=2, status="scheduled"))
    session.add(PickLog(key="k", sent_at=NOW, game_id=1, sport="nba", market="h2h", side="home", title="t",
                        bookmaker="b", price=2.0, prob=0.5, units=1.0, stake=0.0))
    session.commit()
    assert cloud.settle_now(NOW) is False  # 2 h después del inicio la NBA aún se juega
    assert cloud.settle_now(NOW + timedelta(minutes=30)) is True
    assert calls == ["sync_recent", "settle_and_report"]  # solo resultados de la NBA, no de fútbol



def test_settles_secret_picks_too(session, monkeypatch):
    from bet321.models import Game, Team, ValueLog

    calls = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: calls.append(fn.__name__))
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=(NOW - timedelta(hours=3)).replace(tzinfo=None),
                     home_team_id=1, away_team_id=2, status="scheduled"))
    session.add(ValueLog(key="prueba:1", sent_at=NOW, game_id=1, sport="nba", market="player_points", side="over",
                         bookmaker="b", price=1.8, prob=0.6))
    session.commit()
    assert cloud.settle_now(NOW) is True  # sin picks publicados, solo uno secreto
    assert calls == ["sync_recent", "settle_and_report"]

def test_old_odds_are_pruned(session):
    from bet321.models import Game, Odds, Team

    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    for gid, days in ((1, 5), (2, 1)):
        session.add(Game(id=gid, sport="nba", league="nba", start_time=(NOW - timedelta(days=days)).replace(tzinfo=None),
                         home_team_id=1, away_team_id=2, status="final"))
        session.add(Odds(game_id=gid, market="h2h", side="home", bookmaker="b", price=2.0, fetched_at=NOW.replace(tzinfo=None)))
    session.commit()
    start = (NOW - timedelta(days=5)).replace(tzinfo=None)
    # antes del partido: quedan la que valía 3 h antes (vista por última vez a falta de 2 h) y la última
    for hours, price in ((10, 1.8), (4, 1.9), (2, 2.0), (1, 2.05), (0.1, 2.1)):
        session.add(Odds(game_id=1, market="h2h", side="home", bookmaker="b", price=price, fetched_at=start - timedelta(hours=hours)))
    session.commit()
    assert cloud.prune_odds(NOW) == 4  # de hace 5 días: las de 10, 4 y 1 h y la de después de empezar; el de ayer se queda
    assert sorted((o.game_id, o.price) for o in session.query(Odds)) == [(1, 2.0), (1, 2.1), (2, 2.0)]
    assert cloud.prune_odds(NOW) == 0  # lo guardado no se vuelve a tocar


def test_nba_forum_is_cleaned_once_at_seven_pm(monkeypatch):
    calls = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: calls.append((fn.__name__, a[1:])))
    monkeypatch.setattr(cloud, "_slots", lambda now: [])
    evening = datetime(2026, 12, 3, 18, 5, tzinfo=UTC)  # 19:05 en Madrid
    cloud.tick(evening - timedelta(hours=1))
    assert ("clean_forum", ("nba",)) not in calls
    cloud.tick(evening)
    cloud.tick(evening + timedelta(minutes=15))
    assert calls.count(("clean_forum", ("nba",))) == 1


def test_rosters_are_read_every_morning_and_before_the_night(monkeypatch):
    calls = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: calls.append(fn.__name__))
    monkeypatch.setattr(cloud, "_slots", lambda now: [])
    for hour, times in ((4, 1), (5, 1), (16, 1), (17, 2), (20, 2)):  # UTC; en Madrid, una más
        cloud.tick(datetime(2026, 12, 3, hour, 5, tzinfo=UTC))
        assert calls.count("sync_rosters") == times


def test_closing_lines_asks_pinnacle_once_before_each_nba_game_with_picks(session, monkeypatch):
    from bet321.models import Game, PickLog, Team

    monkeypatch.setenv("ODDS_API_KEY", "x")
    calls = []
    monkeypatch.setattr(cloud.sch.odds, "_get", lambda path: None)
    monkeypatch.setattr(cloud.sch.odds, "pace_ok", lambda used, remaining, now: True)
    monkeypatch.setattr(cloud.sch.odds, "fetch_event_props", lambda game, manual, markets: calls.append((game, markets)))
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    for gid, mins in ((1, 12), (2, 60)):  # el 2 empieza en una hora: aún no
        session.add(Game(id=gid, sport="nba", league="nba", start_time=(NOW + timedelta(minutes=mins)).replace(tzinfo=None),
                         home_team_id=1, away_team_id=2, status="scheduled", external_ids={"oddsapi": f"e{gid}"}))
    session.flush()
    for i, (gid, market) in enumerate(((1, "player_points"), (1, "player_assists"), (1, "player_points"), (2, "player_points"))):
        session.add(PickLog(key=f"k{i}", sent_at=NOW.replace(tzinfo=None), game_id=gid, sport="nba", market=market, side="over",
                            line=8.5, title="t", bookmaker="Paf", price=1.9, prob=0.6, units=1.0, stake=0.0))
    session.commit()
    assert cloud.closing_lines(NOW) == 1
    assert calls == [(1, "player_assists,player_points")]  # un crédito por mercado
    assert cloud.closing_lines(NOW) == 0  # una vez por partido


def test_oddspapi_books_test_window_skips_bet365():
    day = datetime(2026, 12, 8).date()
    seen = {b for n in range(5) for b in cloud._oddspapi_books(day, n, False)}
    assert seen == set(cloud.ODDSPAPI_TEST)  # en 5 franjas pasan las 5 casas
    after = datetime(2026, 12, 10).date()
    assert cloud._oddspapi_books(after, 1, True) == ["bet365.es", "bwin.es"]
    assert len(cloud._oddspapi_books(after, 0, False)) == 3


def test_repair_unmarks_the_picks_with_the_old_bad_min_price(session):
    """12/12: entre los dos commits la mínima salía por encima de la cuota y el pick se tachaba al nacer."""
    from bet321.models import Game, PickLog, Player, Team

    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Player(id=1, team_id=1, name="P"))
    session.add(Game(id=1, sport="nba", league="nba", start_time=(NOW + timedelta(hours=3)).replace(tzinfo=None),
                     home_team_id=1, away_team_id=2, status="scheduled"))
    session.commit()
    bad = PickLog(key="bad", sent_at=(cloud.BAD_MIN_FROM + timedelta(minutes=5)).replace(tzinfo=None), game_id=1,
                  sport="nba", market="player_points", player_id=1, side="over", line=20.5, title="t", bookmaker="Paf",
                  price=1.80, prob=0.62, prudent_prob=0.5464, min_price=1.83, units=1.0, stake=0.0, withdrawn_at=NOW)
    old = PickLog(key="old", sent_at=(cloud.BAD_MIN_FROM - timedelta(minutes=5)).replace(tzinfo=None), game_id=1,
                  sport="nba", market="player_points", player_id=1, side="over", line=20.5, title="t", bookmaker="Paf",
                  price=1.80, prob=0.62, prudent_prob=0.6111, min_price=1.64, units=1.0, stake=0.0, withdrawn_at=NOW)
    session.add_all([bad, old])
    session.commit()
    assert cloud.repair_min_prices(session) == {"picks": 1, "restored": 1}  # el de antes del fallo no se toca
    session.refresh(bad)
    assert bad.withdrawn_at is None and bad.min_price == 1.64 and bad.prudent_prob == 0.6111
    assert session.get(PickLog, old.id).withdrawn_at is not None


def test_mark_twice_does_not_crash():
    cloud._mark("cloud:trial:2026-12-08")
    cloud._mark("cloud:trial:2026-12-08")
    assert cloud._done("cloud:trial:2026-12-08")


def test_discord_bets_only_for_known_bettors(session, monkeypatch):
    from bet321.models import Game, PickBet, PickLog, Team

    monkeypatch.setattr(cloud.tracking, "BETTORS", {"111": {"bank": 200.0}, "222": {"bank": None}})
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=NOW.replace(tzinfo=None), home_team_id=1, away_team_id=2, status="scheduled"))
    session.add(PickLog(id=9, key="k", sent_at=NOW, game_id=1, sport="nba", market="h2h", side="home", title="t",
                        bookmaker="b", price=2.0, prob=0.5, units=1.0, stake=0.0))
    session.flush()
    session.add_all([PickBet(pick_id=9, user_id="111", stake=4.0, price=1.95, placed_at=NOW),
                     PickBet(pick_id=9, user_id="999", stake=1.0, price=None, placed_at=NOW)])  # no está en BETTORS
    session.commit()
    body = cloud.discord_bets(session)
    assert body["bettors"] == {"111": 200.0, "222": None}
    assert body["bets"] == [{"discord_id": "111", "pick_id": 9, "price": 1.95, "stake": 4.0}]


def test_web_bets_reach_the_discord_balance(session, monkeypatch):
    from bet321.models import Game, PickBet, PickLog, Team

    monkeypatch.setattr(cloud.tracking, "BETTORS", {"111": {"bank": 200.0}, "222": {"bank": None}})
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=NOW.replace(tzinfo=None), home_team_id=1, away_team_id=2, status="scheduled"))
    for pid, result in ((9, None), (10, "win")):
        session.add(PickLog(id=pid, key=f"k{pid}", sent_at=NOW, game_id=1, sport="nba", market="h2h", side="home", title="t",
                            bookmaker="b", price=2.0, prob=0.5, units=1.0, stake=0.0, result=result))
    session.flush()
    session.add(PickBet(pick_id=9, user_id="111", stake=1.9, price=None, placed_at=NOW))
    session.commit()
    rows = [{"discord_id": "111", "pick_id": 9, "price": 1.95, "stake": 2.0},  # cambia la de Discord
            {"discord_id": "111", "pick_id": 10, "price": 2.0, "stake": 5.0},  # ya liquidado: no se toca
            {"discord_id": "222", "pick_id": 9, "price": 1.9, "stake": 3.0},  # solo unidades: sin euros
            {"discord_id": "999", "pick_id": 9, "price": 1.9, "stake": 3.0}]  # no está en BETTORS
    assert cloud.tracking.apply_web_bets(session, rows, NOW) == 2
    bets = {b.user_id: (b.stake, b.price, b.locked) for b in session.query(PickBet).all()}
    assert bets == {"111": (2.0, 1.95, True), "222": (None, 1.9, True)}
    assert cloud.tracking.apply_web_bets(session, rows, NOW) == 0  # sin cambios, no escribe nada


def test_web_is_due_every_5_minutes(tmp_path):
    flag = tmp_path / "web_due"
    assert cloud.web_due(NOW, str(flag)) and flag.exists()  # la primera vez, sí
    flag.unlink()
    for minutes in (2, 3):  # pasadas cada 2 min: no
        assert not cloud.web_due(NOW + timedelta(minutes=minutes), str(flag)) and not flag.exists()
    assert cloud.web_due(NOW + timedelta(minutes=4), str(flag)) and flag.exists()  # 5 min con 1 de holgura


def test_early_games_move_the_rosters_and_the_cleaning(session, monkeypatch):
    from bet321.models import Game, Team

    session.add_all([Team(id=i, sport="nba", league="nba", name=n, short_name=n) for i, n in ((1, "A"), (2, "B"))])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=datetime(2026, 12, 25, 17), home_team_id=1, away_team_id=2, status="scheduled"))  # 18:00
    session.commit()
    calls = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: calls.append(fn.__name__))
    monkeypatch.setattr(cloud, "_slots", lambda now: [])
    for hour, rosters, cleans in ((5, 1, 0), (14, 1, 0), (15, 2, 1), (18, 2, 1)):  # UTC; en Madrid, una más. La primera es la de la mañana
        cloud.tick(datetime(2026, 12, 25, hour, 5, tzinfo=UTC))
        assert (calls.count("sync_rosters"), calls.count("clean_forum")) == (rosters, cleans)

from datetime import UTC, datetime, timedelta

from bet321 import cloud

NOW = datetime(2026, 12, 2, 9, 30, tzinfo=UTC)  # 10:30 en Madrid


def test_tick_runs_morning_and_each_slot_once(monkeypatch):
    calls = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: calls.append(fn.__name__))
    slot = NOW + timedelta(minutes=10)
    monkeypatch.setattr(cloud, "_slots", lambda now: [(slot, {"basketball_nba"}), (NOW + timedelta(hours=5), {"x"})])
    did = cloud.tick(NOW)
    assert did[0] == "mañana" and did[1].startswith("franja") and "settle_and_report" in calls
    assert calls.count("run_scheduled") == 2  # OddsPapi + The Odds API (una liga): solo la franja próxima
    calls.clear()
    did = cloud.tick(NOW + timedelta(minutes=5))  # GitHub repite la pasada: ni mañana ni franja otra vez
    assert did[0] == "Winamax" and "settle_and_report" not in calls and "run_scheduled" not in calls
    assert {"sync", "sync_injuries", "safe_send_alerts", "check_placed"} <= set(calls)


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

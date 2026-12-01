from datetime import UTC, datetime, timedelta

from bet321 import cloud

NOW = datetime(2026, 12, 2, 9, 30, tzinfo=UTC)  # 10:30 en Madrid


def test_tick_runs_morning_and_each_slot_once(monkeypatch):
    calls = []
    monkeypatch.setattr(cloud.sch, "_step", lambda fn, *a: calls.append(fn.__name__))
    slot = NOW + timedelta(minutes=40)
    monkeypatch.setattr(cloud, "_slots", lambda now: [(slot, {"basketball_nba"}), (NOW + timedelta(hours=5), {"x"})])
    did = cloud.tick(NOW)
    assert did[0] == "mañana" and did[1].startswith("franja") and "settle_and_report" in calls
    assert calls.count("run_scheduled") == 2  # OddsPapi + The Odds API (una liga): solo la franja próxima
    calls.clear()
    did = cloud.tick(NOW + timedelta(minutes=5))  # GitHub repite la pasada: ni mañana ni franja otra vez
    assert did[0] == "Winamax" and "settle_and_report" not in calls and "run_scheduled" not in calls
    assert {"sync", "sync_injuries", "safe_send_alerts", "check_placed"} <= set(calls)

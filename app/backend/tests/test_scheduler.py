import itertools
from datetime import date, datetime, time, timedelta

from bet321 import scheduler
from bet321.collectors import odds
from bet321.scheduler import MADRID, NBA, merge_close, plan_slots

LALIGA, UCL = "soccer_spain_la_liga", "soccer_uefa_champs_league"
ALL = set(odds.FEATURED)


def at(day: date, hhmm: str, next_day: bool = False) -> datetime:
    return datetime.combine(day + timedelta(days=next_day), time.fromisoformat(hhmm), MADRID)


def times(slots):
    return [f"{t:%H:%M}" for t, _ in slots]


def test_weekday_only_nba_night():
    day = date(2026, 12, 2)
    slots = plan_slots([(NBA, at(day, "01:00", True)), (NBA, at(day, "03:30", True))], day)
    assert slots == [(at(day, "10:05"), ALL), (at(day, "00:15", True), {NBA})]


def test_saturday_laliga_and_nba_night():
    day = date(2026, 11, 28)
    games = [(LALIGA, at(day, h)) for h in ("14:00", "16:15", "18:30", "21:00")] + [(NBA, at(day, "02:00", True))]
    slots = plan_slots(games, day)
    assert times(slots) == ["10:05", "13:15", "15:30", "17:45", "20:15", "00:15"]
    assert [s for _, s in slots[1:]] == [{LALIGA}] * 4 + [{NBA}]


def test_champions_tuesday():
    day = date(2026, 12, 8)
    slots = plan_slots([(UCL, at(day, "18:45")), (UCL, at(day, "21:00"))] * 4, day)
    assert times(slots) == ["10:05", "18:00", "20:15"] and slots[1][1] == {UCL}


def test_close_kickoffs_share_a_slot_and_early_nba_joins_football():
    day = date(2026, 11, 29)
    slots = plan_slots([(LALIGA, at(day, "21:00")), (NBA, at(day, "21:30")), (NBA, at(day, "11:00"))], day)
    assert slots == [(at(day, "10:05"), ALL), (at(day, "20:15"), {LALIGA, NBA})]


def test_merge_close_keeps_the_earlier_slot():
    day = date(2026, 11, 29)
    slots = [(at(day, "12:00"), {UCL}), (at(day, "11:15"), {LALIGA}), (at(day, "13:00"), {NBA})]
    assert merge_close(slots) == [(at(day, "11:15"), {LALIGA, UCL}), (at(day, "13:00"), {NBA})]


def test_refresh_slot_continues_when_a_source_fails(monkeypatch):
    calls = []

    def boom(books):
        calls.append("oddspapi")
        raise RuntimeError("down")

    monkeypatch.setattr(scheduler.oddspapi, "run_scheduled", boom)
    monkeypatch.setattr(scheduler.odds, "run_scheduled", lambda sport: calls.append(sport))
    monkeypatch.setattr(scheduler, "_winamax", lambda full: calls.append(f"winamax {full}"))
    monkeypatch.setattr(scheduler.espn, "sync_injuries", lambda: calls.append("injuries"))
    monkeypatch.setattr(scheduler.rss, "sync_news", lambda: calls.append("news"))
    monkeypatch.setattr(scheduler, "safe_send_alerts", lambda: calls.append("alerts"))
    scheduler.refresh_slot({UCL, NBA})
    assert calls == ["oddspapi", NBA, UCL, "winamax True", "injuries", "news", "alerts"]


def test_cluster_is_measured_from_its_first_kickoff():
    day = date(2026, 11, 29)
    slots = plan_slots([(NBA, at(day, h)) for h in ("21:00", "21:30", "22:00", "23:00")], day)
    assert times(slots) == ["10:05", "20:15", "22:15"]


def test_bet365_always_and_betway_bwin_take_turns(monkeypatch):
    calls = []
    monkeypatch.setattr(scheduler.oddspapi, "run_scheduled", calls.append)
    monkeypatch.setattr(scheduler.odds, "run_scheduled", lambda sport: None)
    monkeypatch.setattr(scheduler, "_winamax", lambda full: None)
    monkeypatch.setattr(scheduler.espn, "sync_injuries", lambda: None)
    monkeypatch.setattr(scheduler.rss, "sync_news", lambda: None)
    monkeypatch.setattr(scheduler, "safe_send_alerts", lambda: None)
    monkeypatch.setattr(scheduler, "ODDSPAPI_TURNS", itertools.cycle(["betway.es", "bwin.es"]))
    for _ in range(3):
        scheduler.refresh_slot(set())
    assert calls == [["bet365.es", "betway.es"], ["bet365.es", "bwin.es"], ["bet365.es", "betway.es"]]


def test_new_injury_rereads_winamax_at_most_every_30_min(monkeypatch):
    calls, state = [], [set()]
    monkeypatch.setattr(scheduler, "_serious_injuries", lambda: state[0])
    monkeypatch.setattr(scheduler.espn, "sync_injuries", lambda: calls.append("injuries") or state.__setitem__(0, {(1, "Out")}))
    monkeypatch.setattr(scheduler, "_winamax", lambda full: calls.append("winamax"))
    monkeypatch.setattr(scheduler, "safe_send_alerts", lambda: calls.append("alerts"))
    monkeypatch.setattr(scheduler, "_last_injury_winamax", None)
    scheduler.injuries()
    assert calls == ["injuries", "winamax", "alerts"]
    calls.clear()
    state[0] = set()
    scheduler.injuries()  # otra baja nueva enseguida: Winamax no se relee hasta pasados 30 min
    assert calls == ["injuries"]

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from bet321 import tracking
from bet321.collectors import espn_nba
from bet321.models import AlertSent, Game, OwnBet, Player, PlayerGameStats, Team
from bet321.notify import alerts, discord, own_bets, worker
from tests.test_tracking import ADRI, NOW, VIC


def _row(id=1, user=ADRI, result=None, stake=10.0, price=2.0, created=NOW):
    return {"id": id, "discord_id": user, "book": "Bet365", "what": "Over 2,5 goles", "price": price, "stake": stake,
            "result": result, "created_at": created.isoformat().replace("+00:00", "Z")}


def test_apply_own_bets_upserts_settles_and_deletes(session):
    assert tracking.apply_own_bets(session, [_row(), _row(2, VIC), _row(3, "333")], NOW) == 1  # VIC sin euros, 333 fuera
    assert [b.id for b in session.scalars(select(OwnBet))] == [1]
    assert tracking.apply_own_bets(session, [_row()], NOW) == 0  # nada nuevo
    assert tracking.apply_own_bets(session, [_row(result="win")], NOW + timedelta(hours=1)) == 1
    bet = session.get(OwnBet, 1)
    assert (bet.result, bet.settled_at.replace(tzinfo=None)) == ("win", tracking._naive(NOW + timedelta(hours=1)))
    tracking.apply_own_bets(session, [_row()], NOW)  # vuelve a pendiente
    assert session.get(OwnBet, 1).settled_at is None
    assert tracking.apply_own_bets(session, [_row(result="deleted")], NOW) == 1
    assert session.scalar(select(OwnBet)) is None


def test_bank_counts_settled_own_bets_and_respects_before(session):
    tracking.apply_own_bets(session, [_row(1), _row(2, stake=5.0)], NOW)
    assert tracking.bank(session, ADRI) == 100.0  # pendientes: no cuentan aún
    tracking.apply_own_bets(session, [_row(1, result="win")], NOW)
    tracking.apply_own_bets(session, [_row(2, stake=5.0, result="loss")], NOW + timedelta(days=1))
    assert tracking.bank(session, ADRI) == 105.0  # +10 −5
    assert tracking.bank(session, ADRI, NOW + timedelta(hours=1)) == 110.0  # la perdida aún no estaba liquidada
    free = _row(2, stake=5.0, result="loss") | {"free": 1}
    assert tracking.apply_own_bets(session, [free], NOW) == 1
    assert tracking.bank(session, ADRI) == 110.0  # gratis o asegurada: perderla no resta
    assert tracking.apply_own_bets(session, [free], NOW) == 0


def test_staked_today_counts_own_bets_of_today(session):
    tracking.apply_own_bets(session, [_row(1, stake=7.0), _row(2, stake=3.0, created=NOW - timedelta(days=1))], NOW)
    assert tracking.staked_today(session, NOW, ADRI) == 7.0


def test_apply_reads_applies_and_acks(session, monkeypatch):
    acked, rows = [], [_row()]
    monkeypatch.setattr(worker, "own_bets", lambda: rows)
    monkeypatch.setattr(worker, "ack_own_bets", acked.append)
    assert own_bets.apply(NOW) == 1
    assert acked == [rows]
    monkeypatch.setattr(worker, "own_bets", lambda: None)  # Worker caído: no se toca nada
    assert own_bets.apply(NOW) == 0


def test_post_button_once_per_euro_bettor(session, monkeypatch):
    calls = []
    monkeypatch.setenv("DISCORD_WEBHOOK_BALANCE", "https://hook")
    monkeypatch.setattr(discord, "channel_of", lambda url: "99")
    monkeypatch.setattr(discord, "_bot", lambda m, p, body=None, files=None: calls.append((m, p, body)) or SimpleNamespace(is_success=True))
    assert own_bets.post_button(NOW) == 1  # el amigo va sin euros
    assert calls[0][:2] == ("POST", "/channels/99/messages")
    assert calls[0][2]["components"][0]["components"][0]["custom_id"] == "own:new"
    assert session.scalar(select(AlertSent.key)) == f"own-button:{ADRI}"
    assert own_bets.post_button(NOW) == 0


def test_clean_old_keeps_the_button(monkeypatch):
    old = (NOW - timedelta(days=5)).isoformat()
    msgs = [{"id": "1", "timestamp": old, "components": [{"components": [own_bets.BUTTON]}]}, {"id": "2", "timestamp": old}]
    monkeypatch.setenv("DISCORD_WEBHOOK_BALANCE", "https://hook")
    monkeypatch.setattr(discord, "channel_of", lambda url: "99")
    monkeypatch.setattr(discord, "_bot", lambda *a, **k: SimpleNamespace(is_success=True, json=lambda: msgs))
    monkeypatch.setattr(discord, "delete_message", lambda url, mid: True)
    assert alerts._clean_old("BALANCE", NOW, 2) == ["2"]


def test_panel_shows_own_bets(session):
    tracking.apply_own_bets(session, [_row(1, result="win"), _row(2, stake=4.0)], NOW)
    embed = alerts.panel_embeds(session, ADRI, NOW)[-1]
    assert embed["title"] == "🧾 Apuestas propias"
    assert "+10,00 €" in embed["description"] and "Bet365 · Over 2,5 goles @ 2,00 · 4,00 €" in embed["description"]
    assert all(e["title"] != "🧾 Apuestas propias" for e in alerts.panel_embeds(session, VIC, NOW))


TIP = NOW + timedelta(hours=8)


def _games(session, start=TIP):
    """Lakers en Boston, y Athletic y Atlético contra el Barcelona (el Atlético antes)."""
    nba = [(1, "Boston Celtics", "BOS"), (2, "Los Angeles Lakers", "LAL")]
    football = [(3, "Athletic Bilbao", "ATH"), (4, "Atlético Madrid", "ATM"), (5, "Barcelona", "BAR")]
    session.add_all([Team(id=i, sport=sport, league=league, name=n, short_name=c)
                     for sport, league, teams in (("nba", "nba", nba), ("football", "laliga", football)) for i, n, c in teams])
    session.flush()
    session.add_all([Game(id=1, sport="nba", league="nba", status="scheduled", start_time=start, home_team_id=1, away_team_id=2,
                          external_ids={"espn": "401"}),
                     Game(id=2, sport="football", league="laliga", status="scheduled", start_time=start, home_team_id=4, away_team_id=5),
                     Game(id=3, sport="football", league="laliga", status="scheduled", start_time=start + timedelta(days=3),
                          home_team_id=3, away_team_id=5)])  # fmt: skip
    session.add_all([Player(id=1, name="LeBron James", team_id=2, external_ids={"espn": "1966"}),
                     Player(id=2, name="Jaylen Brown", team_id=1, external_ids={})])
    session.commit()


def _leg(match="LA Lakers @ BOS Celtics", market="player_points", who="LeBron James", side="over", line=25.5, sport="nba"):
    return {"sport": sport, "match": match, "who": who, "market": market, "side": side, "line": line, "text": "boleto"}


def _finish(session, game_id=1, score=(110, 104), stats=None):
    """Marcador final y stats por jugador ({id: stats})."""
    game = session.get(Game, game_id)
    game.home_score, game.away_score = score
    session.add_all([PlayerGameStats(player_id=p, game_id=game_id, team_id=game.home_team_id, stats=st)
                     for p, st in (stats or {}).items()])  # fmt: skip
    session.commit()


def test_link_nba_prop_in_any_order(session):
    _games(session)
    live = own_bets.link_leg(session, _leg(), NOW)
    assert live == {
        "game_id": 1, "start": TIP.isoformat(), "home": "Boston Celtics", "away": "Los Angeles Lakers",
        "home_id": 1, "away_id": 2, "player": {"id": 1, "name": "LeBron James"}, "market": "player_points", "stat": "pts", "side": "over", "line": 25.5,
        "espn": {"event": "401", "player": "1966"}, "result": None, "value": None,
    }  # fmt: skip
    assert own_bets.link_leg(session, _leg("BOS - Lakers", who="L. James"), NOW) == live


def test_link_spread_uses_the_home_line(session):
    _games(session)
    live = own_bets.link_leg(session, _leg("Celtics vs. Lakers", "spreads", "LA Lakers", "win", -4.5), NOW)
    assert (live["side"], live["line"], live["stat"]) == ("away", 4.5, "v")
    assert live["espn"] == {"event": "401", "player": None, "bet": {"market": "spreads", "side": "away", "line": 4.5}}
    _finish(session, score=(100, 104))  # los Lakers ganan de 4: no cubren el -4,5
    live = own_bets.link_leg(session, _leg("Celtics vs. Lakers", "spreads", "LA Lakers", "win", -4.5), NOW)
    assert (live["result"], live["value"]) == ("loss", 4)
    live = own_bets.link_leg(session, _leg(market="team_totals", who="Celtics", side="under", line=110.5), NOW)
    assert (live["market"], live["side"], live["result"]) == ("team_totals_home", "under", "win")


def test_link_football_does_not_mix_athletic_and_atletico(session):
    _games(session)
    bet = {"market": "h2h", "side": "win", "line": None, "sport": "football"}
    live = own_bets.link_leg(session, _leg("Athletic Club - Barcelona", who="Athletic Club", **bet), NOW)
    assert (live["game_id"], live["home"], live["side"]) == (3, "Athletic Bilbao", "home")
    assert own_bets.link_leg(session, _leg("Barcelona - Atl. Madrid", who="Barcelona", **bet), NOW)["game_id"] == 2
    draw = own_bets.link_leg(session, _leg("Barcelona - Atlético", who="", **bet | {"side": "draw"}), NOW)
    assert (draw["game_id"], draw["side"]) == (2, "draw")
    session.delete(session.get(Game, 3))
    session.commit()  # sin el partido del Athletic, mejor nada que el del Atlético
    assert own_bets.link_leg(session, _leg("Athletic Club - Barcelona", who="Barcelona", **bet), NOW) is None


@pytest.mark.parametrize(("text", "name"), [
    ("R. Madrid", "Real Madrid"), ("Atl. Madrid", "Atlético Madrid"), ("At. Madrid", "Atlético Madrid"),
    ("Ath. Bilbao", "Athletic Bilbao"), ("R. Sociedad", "Real Sociedad"), ("Dep. Coruña", "Deportivo La Coruña"),
    ("B. Munich", "Bayern Munich"), ("Deportivo de A Coruña", "Deportivo La Coruña"), ("Man. City", "Manchester City"),
    ("M. Madrid", None), (".", None),
])  # fmt: skip
def test_abbreviated_teams(text, name):
    teams = [Team(sport="football", name=n) for n in (
        "Real Madrid", "Atlético Madrid", "Athletic Bilbao", "Real Sociedad", "Real Betis", "Rayo Vallecano", "Deportivo La Coruña",
        "Bayern Munich", "Borussia Dortmund", "Manchester City", "Manchester United", "Alavés")]  # fmt: skip
    found = own_bets._match_team(text, teams)
    assert (found and found.name) == name


@pytest.mark.parametrize("leg", [
    _leg("LA Lakers - Real Madrid"), _leg("LA Lakers"), _leg(""), _leg(None),  # un lado sin reconocer, o sin partido
    _leg(who="Stephen Curry"), _leg(who=""), _leg(line=None), _leg(line="25,5"), _leg(side=None),
    _leg(market="player_goals", line=0.5), _leg(market="other"), _leg(sport="other"),
    _leg(market="h2h", who="Knicks", side="win", line=None), _leg(market="h2h", who="", side="draw", line=None),
    _leg("Barcelona (F) - Atlético Madrid (F)", "h2h", "Barcelona", "win", None, "football"),
])  # fmt: skip
def test_link_gives_up_when_in_doubt(session, leg):
    _games(session)
    assert own_bets.link_leg(session, leg, NOW) is None


def test_link_picks_the_next_game_or_the_last_one(session):
    _games(session)
    for id_, days in ((10, -2), (11, 5)):
        session.add(Game(id=id_, sport="nba", league="nba", status="scheduled", home_team_id=2, away_team_id=1,
                         start_time=TIP + timedelta(days=days)))  # fmt: skip
    session.commit()
    found = [own_bets.link_leg(session, _leg(), NOW + timedelta(days=d)) for d in (-12, -3, 0, 1, 2, 7, 14)]
    # d=1: subida la mañana siguiente, es la de anoche y no la de dentro de unos días
    assert [live and live["game_id"] for live in found] == [None, 10, 1, 1, 11, 11, None]


def test_grade_void_and_undecidable_lines(session):
    _games(session)
    _finish(session, stats={2: {"pts": 30}})
    live = own_bets.link_leg(session, _leg(), NOW)  # las stats del partido están y él no: no jugó
    assert (live["result"], live["value"]) == ("void", None)
    _finish(session, 2, (1, 2))
    goals = own_bets.link_leg(session, _leg("Atlético - Barcelona", "totals", "", "over", 2.75, "football"), NOW)
    hcap = own_bets.link_leg(session, _leg("Atlético - Barcelona", "spreads", "Barcelona", "win", -1, "football"), NOW)
    assert [(x["result"], x["value"]) for x in (goals, hcap)] == [(None, 3), (None, 1)]


@pytest.mark.parametrize(("results", "expected"), [
    (["win", "win"], "win"), (["win", "loss"], "loss"), (["loss", None], "loss"), (["win", None], None),
    (["void", "push"], "void"), (["win", "void"], None), (["win", "push"], None), (["loss", "void"], "loss"), ([], None),
])  # fmt: skip
def test_bet_result(results, expected):
    assert own_bets.bet_result([{"live": {"result": r}} for r in results]) == expected


def test_bet_result_waits_for_untracked_legs():
    assert own_bets.bet_result([{"live": {"result": "win"}}, {"live": None}]) is None


def test_track_links_grades_and_sends_only_changes(session, monkeypatch):
    _games(session)
    created = NOW.isoformat().replace("+00:00", "Z")
    bets = {1: [_leg()], 2: [_leg(market="other") | {"live": None}], 3: ["roto"]}  # la 2 no cambia y la 3 falla sola
    sent, syncs = [], []

    def save(rows):
        sent.append({r["id"]: r["result"] for r in rows})
        bets.update({r["id"]: json.loads(json.dumps(r["legs"])) for r in rows})
        return True

    def sync(days, ahead):
        syncs.append((days, ahead))
        _finish(session, stats={1: {"pts": 31}})

    monkeypatch.setattr(worker, "own_legs", lambda: [{"id": i, "created_at": created, "legs": legs} for i, legs in bets.items()])
    monkeypatch.setattr(worker, "save_own_legs", save)
    monkeypatch.setattr(espn_nba, "sync_recent", sync)
    assert own_bets.track(NOW) == 1
    assert sent == [{1: None}] and bets[1][0]["live"]["game_id"] == 1 and bets[1][0]["text"] == "boleto"
    assert own_bets.track(NOW) == 0
    assert sent[1:] == [{}] and syncs == []  # nada nuevo, y el partido aún no ha empezado
    assert own_bets.track(TIP + timedelta(hours=3)) == 1  # debería haber acabado: baja el resultado y califica
    assert syncs == [(1, 0)] and sent[-1] == {1: "win"} and bets[1][0]["live"]["value"] == 31
    monkeypatch.setattr(worker, "own_legs", lambda: None)  # Worker caído
    assert own_bets.track(NOW) == 0

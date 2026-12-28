from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import delete, select

from bet321 import tracking
from bet321.models import (
    AlertSent,
    Game,
    Injury,
    Odds,
    PickBet,
    PickLog,
    Player,
    PlayerGameStats,
    Team,
    ValueLog,
)
from bet321.notify import alerts, discord, telegram

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)  # miércoles


def _setup(session, score=None, start=NOW - timedelta(hours=12)):
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=start, home_team_id=1, away_team_id=2,
                     status="final" if score else "scheduled", home_score=score and score[0],
                     away_score=score and score[1]))
    session.add(Player(id=1, name="P", team_id=1))
    session.commit()


ADRI, VIC = tracking.OWNER, "222"


def _log(session, key="pick:1:1", bets=(), **over):
    """bets: [(user_id, euros o None)] = quién apostó el pick; placed=True equivale a que lo apostó el dueño con 2 €."""
    if over.pop("placed", False):
        bets = [(ADRI, 2.0)]
    fields = {"key": key, "sent_at": NOW - timedelta(hours=14), "game_id": 1, "sport": "nba",
              "market": "player_points", "player_id": 1, "stat": "pts", "side": "over", "line": 8.5,
              "title": "P · Más de 8.5", "bookmaker": "Winamax", "price": 1.92, "prob": 0.79, "units": 1.0,
              "stake": 0.0} | over
    lg = PickLog(**fields)
    session.add(lg)
    session.flush()
    session.add_all(PickBet(pick_id=lg.id, user_id=u, stake=e, placed_at=lg.sent_at) for u, e in bets)
    session.commit()
    return lg


def test_euros_per_person_with_daily_cap_and_units_only_friend(session):
    _setup(session, start=NOW + timedelta(hours=3))
    assert tracking.euros_for(session, ADRI, 1.5, NOW) == 1.5  # 1,5 u x 1 € (1 % de 100 €)
    _log(session, bets=[(ADRI, 19.0)], sent_at=NOW)
    session.query(PickBet).update({PickBet.placed_at: NOW})
    session.commit()
    assert tracking.euros_for(session, ADRI, 1.5, NOW) == 1.0  # solo queda 1 € del 20 % de hoy
    assert tracking.euros_for(session, VIC, 1.5, NOW) is None and tracking.bank(session, VIC) is None  # solo unidades


def test_units_quarter_kelly_on_probability_shrunk_to_market():
    # stats 80 % y mercado 52 %: se queda en 59 %, Kelly completo 14 % -> 1/4 = 3,6 u -> tope de 3
    assert tracking.units_for({"prob": 0.80, "market_prob": 0.52, "price": 1.92}) == 3.0
    # stats 70 % y mercado 50 %: 55 % -> 1,8 u -> 2
    pick = {"prob": 0.70, "market_prob": 0.50, "price": 1.94}
    assert tracking.conservative_prob(pick) == pytest.approx(0.55) and tracking.units_for(pick) == 2.0
    assert tracking.units_for(pick | {"cons": ["Juega el segundo de dos días seguidos (back-to-back)."]}) == 1.5
    # sin consenso de casas: el mercado es la cuota menos el margen típico, y casi no queda ventaja -> mínimo
    assert tracking.units_for({"prob": 0.70, "price": 1.70}) == 0.5


def test_settle_player_prop_win_and_bank(session):
    _setup(session, score=(110, 100))
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"pts": 12}))
    _log(session, placed=True)
    (done,) = tracking.settle(session, NOW)
    assert (done.result, done.value) == ("win", 12)
    assert tracking.bank(session) == pytest.approx(101.84)  # 2 € a 1,92: solo cuenta porque lo apostaste
    assert tracking.settle(session, NOW) == []  # ya liquidado


def test_player_without_stats_waits_then_is_void(session):
    _setup(session, score=(110, 100))
    _log(session)
    assert tracking.settle(session, NOW) == []
    (done,) = tracking.settle(session, NOW + timedelta(days=2))
    assert done.result == "void" and done.profit == 0


@pytest.mark.parametrize("market,side,line,score,result", [
    ("totals", "over", 2.5, (2, 1), "win"),
    ("totals", "under", 2.5, (2, 1), "loss"),
    ("h2h", "home", None, (1, 1), "loss"),
    ("h2h", "away", None, (0, 2), "win"),
    ("spreads", "home", -1.5, (2, 1), "loss"),
    ("spreads", "home", -1.0, (2, 1), "push"),
    ("spreads", "away", 1.5, (0, 3), "win"),  # la línea guardada es la del local: local +1.5 = visitante -1.5
])
def test_team_outcomes(market, side, line, score, result):
    assert tracking.outcome(market, side, line, *score)[0] == result


def _panels(monkeypatch):
    """Captura los paneles de balance: (url, embeds) publicados, ediciones y borrados."""
    posted, edited, deleted = [], [], []
    monkeypatch.setattr(alerts.discord, "post_message", lambda url, embeds: posted.append((url, embeds)) or f"p{len(posted)}")
    monkeypatch.setattr(alerts.discord, "edit_message", lambda url, mid, embeds: edited.append((mid, embeds)) or True)
    monkeypatch.setattr(alerts.discord, "delete_message", lambda url, mid, **k: deleted.append(mid) or True)
    return posted, edited, deleted


def test_settle_marks_the_forum_and_reposts_each_balance_panel(session, monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_PICKS_NBA", "https://discord.test/picks")
    monkeypatch.setenv("DISCORD_WEBHOOK_BALANCE", "https://discord.test/balance")
    monkeypatch.setenv("DISCORD_WEBHOOK_BALANCE_VICNK0", "https://discord.test/balance-vic")
    posted, edited, deleted = _panels(monkeypatch)
    _setup(session, score=(110, 100), start=datetime.now(UTC) - timedelta(hours=12))
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"pts": 5}))
    noted, gone = [], []
    monkeypatch.setattr(alerts.discord, "note_pick", lambda cid, mid, name, text: noted.append((mid, name, text)) or True)
    monkeypatch.setattr(alerts.discord, "delete_pick", lambda url, cid, mid: gone.append((url, mid)) or True)
    _log(session, bets=[(ADRI, 2.0), (VIC, None)], message_id="m1", channel_id="m1", bet="+8,5 puntos P")
    assert alerts.update_panels() == 2 and len(posted) == 2  # primer panel de cada uno
    adri = {f["name"]: f["value"] for f in posted[0][1][0]["fields"]}
    assert adri["En juego"] == "**1** apuestas · 1 u · 2,00 €" and "+8,5 puntos P @ 1,92" in posted[0][1][1]["description"]
    assert alerts.update_panels() == 2 and len(posted) == 2 and len(edited) == 2  # después se edita, no se repite
    assert alerts.settle_and_report() == 1
    ((mid, name, text),) = noted  # la publicación se queda y dice cómo ha salido
    assert mid == "m1" and name == "❌ PERDIDO · +8,5 puntos P · 1,92 Winamax" and text.startswith("❌ **Perdido** (5)")
    assert gone == [] and alerts.clean_forum() == 0  # recién liquidado: se ve hasta la mañana siguiente
    later = datetime.now(UTC) + timedelta(hours=2)
    assert alerts.clean_forum(later, "football") == 0  # el pick es de la NBA
    assert alerts.clean_forum(later, "nba") == 1 and gone == [("https://discord.test/picks", "m1")]
    assert alerts.clean_forum(later) == 0  # sale del foro una vez
    (url3, adri_new), (url4, vic_new) = posted[2:]  # al acabar su último partido, el panel baja (y avisa)
    assert url3.endswith("/balance") and set(deleted) == {"p1", "p2"}
    days = adri_new[2]["description"]
    assert "· 0-1 · -2,00 €" in days and "❌ +8,5 puntos P @ 1,92 · 1 u · 2,00 € · -2,00 €" in days
    fields = {f["name"]: f["value"] for f in adri_new[0]["fields"]}
    assert fields["📆 Por día"].endswith("· 0-1 · -2,00 €") and "puntos" not in fields["📆 Por día"]  # solo el resumen
    assert fields["Banca"].startswith("**98,00 €**") and fields["Desde el inicio"].startswith("0-1 · -2,00 €")
    assert url4.endswith("balance-vic") and "Banca" not in {f["name"] for f in vic_new[0]["fields"]}
    assert "0-1 · -1,00 u" in vic_new[2]["description"]


def test_closing_line_value_uses_the_last_odds_before_kickoff(session):
    from bet321.models import Odds

    start = NOW - timedelta(hours=12)
    _setup(session, score=(110, 100), start=start)
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"pts": 12}))

    def odds(book, over, under, hours_before):
        at = start - timedelta(hours=hours_before)
        for side, price in (("over", over), ("under", under)):
            session.add(Odds(game_id=1, market="player_points", player_id=1, line=8.5, side=side, bookmaker=book,
                             price=price, fetched_at=at))

    odds("Winamax", 1.92, 1.88, 10)  # cuando se mandó el pick
    odds("Winamax", 1.75, 2.05, 1)   # cierre: el mercado se movió a nuestro favor
    odds("Bet365", 1.72, 2.08, 1)
    odds("Bet365", 1.50, 2.60, -1)   # ya empezado: no cuenta
    session.commit()
    _log(session)
    (done,) = tracking.settle(session, NOW)
    assert done.close_price == 1.75
    assert 0.53 < done.close_prob < 0.56 and done.clv == pytest.approx(1.92 * done.close_prob - 1, abs=1e-4)
    s = tracking.summary(session)
    assert s["clv_n"] == 1 and s["clv_beat"] == 1


def test_each_person_reaction_counts_only_for_them_and_freezes_at_kickoff(session):
    _setup(session, start=NOW + timedelta(hours=3))
    _log(session, channel_id="c", message_id="m", units=1.5)
    stranger = "999"
    assert tracking.update_placed(session, lambda c, m: {VIC, stranger}, NOW) == 1  # el desconocido no cuenta
    bets = {b.user_id: b.stake for b in session.scalars(select(PickBet))}
    assert bets == {VIC: None}  # tu amigo: solo unidades
    assert tracking.update_placed(session, lambda c, m: {VIC, ADRI}, NOW) == 1
    assert {b.user_id: b.stake for b in session.scalars(select(PickBet))} == {VIC: None, ADRI: 1.5}
    assert tracking.update_placed(session, lambda c, m: None, NOW) == 0  # Discord no responde: no se toca
    assert tracking.update_placed(session, lambda c, m: {ADRI}, NOW) == 1  # tu amigo quitó la reacción
    # empezado el partido ya no se puede marcar
    assert tracking.update_placed(session, lambda c, m: set(), NOW + timedelta(hours=4)) == 0
    assert tracking.bank(session) == 100.0


def test_history_channel_after_settlement(session, monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, "open_from", lambda day: day - timedelta(days=5))  # sin semanas cerradas
    monkeypatch.setattr(alerts.discord, "send", lambda *a, **k: 1)
    monkeypatch.setattr(alerts.discord, "send_one", lambda *a, **k: ("c", "m"))
    monkeypatch.setattr(alerts.discord, "send_files", lambda url, content, images: sent.append((url, content, images)) or True)
    monkeypatch.setattr(alerts.card, "render_calendar", lambda *a: b"CAL")
    monkeypatch.setattr(alerts.card, "render_summary", lambda *a: b"SUM")
    monkeypatch.setenv("DISCORD_WEBHOOK_HISTORY", "https://discord.test/history")
    start = datetime.now(UTC) - timedelta(hours=12)
    _setup(session, score=(110, 100), start=start)
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"pts": 12}))
    _log(session, units=1.5, sent_at=datetime.now(UTC) - timedelta(hours=14), bet="−8,5 puntos P")  # no apostado: cuenta igual
    assert alerts.settle_and_report() == 1 and sent == []  # el historial sale una vez al día, por la mañana
    assert alerts.post_daily_history() is True
    ((url, content, images),) = sent
    assert url.endswith("history") and [name for name, _ in images] == ["resumen.png", "calendario.png"]
    assert content.startswith("```\n📊 Resumen Gipsy365 · Jornada ") and content.endswith("\n```")
    assert "✅ 1 acierto · ❌ 0 fallos" in content and "💰 +1,38 u (+13,8 €)" in content
    assert discord.tweet_len(content) <= discord.TWEET_MAX + 8  # + las comillas del bloque de código


def test_reactions_frozen_by_the_worker_count_after_kickoff(session):
    _setup(session, start=NOW - timedelta(hours=2))  # ya empezado; el PC dormía cuando se marcó
    _log(session, channel_id="c", message_id="m", units=1.5)
    _log(session, key="pick:1:2", channel_id="c", message_id="other", units=1.0)
    frozen = {"m": [ADRI, VIC, "999"], "unknown": [ADRI]}
    assert tracking.add_frozen(session, frozen, NOW) == 2  # el desconocido y el mensaje ajeno no cuentan
    assert {b.user_id: b.stake for b in session.scalars(select(PickBet))} == {ADRI: 1.5, VIC: None}
    assert tracking.add_frozen(session, frozen, NOW) == 0  # repetir no duplica


def test_player_who_did_not_play_is_void_once_the_box_score_is_in(session):
    _setup(session, score=(110, 100), start=NOW - timedelta(hours=10))  # dentro de las 48 h
    _log(session, bets=[(ADRI, 2.0)])
    assert tracking.settle(session, NOW) == []  # sin ninguna stat del partido: se espera
    session.add(Player(id=2, name="Q", team_id=2))
    session.add(PlayerGameStats(player_id=2, game_id=1, team_id=2, stats={"pts": 20}))
    session.commit()
    (done,) = tracking.settle(session, NOW)  # el partido ya está cargado y él no sale: no jugó
    assert done.result == "void" and done.clv is None  # sin descargas después del pick: CLV sin dato, no 0


def test_euros_use_the_real_price_of_the_bet_when_known():
    lg = PickLog(price=2.45, result="win")
    assert tracking.euros_profit(PickBet(stake=2.5, price=2.15), lg) == 2.88  # 2,50 € a 2,15 (no a 2,45)
    assert tracking.euros_profit(PickBet(stake=2.0, price=None), lg) == 2.9


def test_locked_bet_is_not_removed_when_the_reaction_is_missing(session):
    _setup(session, start=NOW + timedelta(hours=3))
    _log(session, channel_id="c", message_id="m", units=1.0)
    lg = session.scalar(select(PickLog))
    session.add(PickBet(pick_id=lg.id, user_id=ADRI, stake=2.0, placed_at=NOW, locked=True))  # pick trasladado al foro
    session.commit()
    assert tracking.update_placed(session, lambda c, m: set(), NOW) == 0  # en el mensaje nuevo no está su ✅: se queda
    assert session.scalar(select(PickBet)).stake == 2.0


def test_results_wait_for_the_last_game_of_the_matchday(session, monkeypatch):
    posted, _, _ = _panels(monkeypatch)
    monkeypatch.setenv("DISCORD_WEBHOOK_BALANCE", "https://discord.test/balance")
    _setup(session, score=(110, 100), start=NOW - timedelta(hours=3))  # 14:00 en Madrid
    session.add(Game(id=2, sport="nba", league="nba", start_time=NOW + timedelta(hours=8), home_team_id=1,
                     away_team_id=2, status="scheduled"))  # 21:00, misma jornada
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"pts": 12}))
    _log(session, bets=[(ADRI, 2.0)])
    _log(session, key="pick:2:1", game_id=2, bets=[(ADRI, 2.0)])
    tracking.settle(session, NOW)
    assert alerts.report_results(session) == 0  # aún le queda el partido de la noche
    game = session.get(Game, 2)
    game.home_score, game.away_score = 100, 90
    session.add(PlayerGameStats(player_id=1, game_id=2, team_id=1, stats={"pts": 3}))
    session.commit()
    tracking.settle(session, NOW + timedelta(hours=11))
    assert alerts.report_results(session) == 1 and len(posted) == 1  # un aviso, con las dos en la misma jornada
    assert posted[0][1][2]["description"].count("\n") == 2  # cabecera de la jornada y sus dos apuestas
    assert alerts.report_results(session) == 0  # una sola vez


def test_bet_keeps_the_price_seen_when_marked_and_can_be_fixed(session):
    _setup(session, start=NOW + timedelta(hours=3))
    _log(session, channel_id="c", message_id="m", units=1.0)
    for minutes, price in ((-60, 1.92), (-10, 1.80), (10, 1.70)):  # la de después de la ✅ no cuenta
        session.add(Odds(game_id=1, market="player_points", player_id=1, line=8.5, side="over", bookmaker="Winamax",
                         price=price, fetched_at=(NOW + timedelta(minutes=minutes)).replace(tzinfo=None)))
    session.commit()
    tracking.update_placed(session, lambda c, m: {ADRI}, NOW)
    assert session.scalar(select(PickBet)).price == 1.80
    assert tracking.fix_price(session, "nada", 2.0) == []
    (line,) = tracking.fix_price(session, "P ·", 1.85)
    bet = session.scalar(select(PickBet))
    assert bet.price == 1.85 and bet.locked and "1.85" in line


def test_pick_that_loses_value_is_marked_and_counts_only_if_placed(session, monkeypatch):
    calls = []
    monkeypatch.setattr(discord, "_bot", lambda method, path, body=None: calls.append((method, path, body)) or
                        type("R", (), {"is_success": True})())
    _setup(session, start=datetime.now(UTC) + timedelta(hours=3))
    _log(session, channel_id="t1", message_id="t1", min_price=1.85, bet="+8,5 puntos P", sent_at=datetime.now(UTC))
    session.add(Odds(game_id=1, market="player_points", player_id=1, line=8.5, side="over", bookmaker="Winamax",
                     price=1.90, fetched_at=datetime.now(UTC).replace(tzinfo=None)))
    session.commit()
    day = alerts.matchday(datetime.now(UTC) + timedelta(hours=3))
    assert alerts.withdraw_lost() == 0 and alerts._units_by_matchday(session)[day] == 1.0  # 1,90: aún vale
    session.add(Odds(game_id=1, market="player_points", player_id=1, line=8.5, side="over", bookmaker="Winamax",
                     price=1.75, fetched_at=(datetime.now(UTC) + timedelta(seconds=1)).replace(tzinfo=None)))
    session.commit()
    assert alerts.withdraw_lost(datetime.now(UTC) + timedelta(minutes=1)) == 1
    (_, _, msg), (method, path, rename) = calls
    assert "1,75" in msg["content"] and "1,85" in msg["content"] and (method, path) == ("PATCH", "/channels/t1")
    assert rename["name"].startswith("📉 +8,5 puntos P")  # sin tachar (18/12)
    session.expire_all()
    assert alerts._units_by_matchday(session)[day] == 0.0  # retirado sin ✅: deja hueco en el tope
    session.scalar(select(PickLog)).placed = True
    session.commit()
    assert alerts._units_by_matchday(session)[day] == 1.0  # retirado pero apostado: sigue contando
    assert alerts.withdraw_lost(datetime.now(UTC) + timedelta(minutes=2)) == 0  # una sola vez


def test_pick_whose_line_is_gone_is_withdrawn(session, monkeypatch):
    calls = []
    monkeypatch.setattr(discord, "_bot", lambda method, path, body=None: calls.append((method, path, body)) or
                        type("R", (), {"is_success": True})())
    now = datetime.now(UTC)
    _setup(session, start=now + timedelta(hours=3))
    _log(session, channel_id="t1", message_id="t1", min_price=1.85, bet="+8,5 puntos P", sent_at=now)
    old = (now - timedelta(minutes=40)).replace(tzinfo=None)
    session.add(Odds(game_id=1, market="player_points", player_id=1, line=8.5, side="over", bookmaker="Winamax",
                     price=1.90, fetched_at=old))
    other = dict(game_id=1, market="h2h", side="home", bookmaker="Winamax", price=1.5)
    session.add(Odds(**other, fetched_at=(now - timedelta(minutes=20)).replace(tzinfo=None)))  # una pasada sin ella
    session.commit()
    assert tracking.gone_lines(session, now) == []  # puede ser una suspensión de un rato
    session.add(Odds(**(other | {"price": 1.45}), fetched_at=(now - timedelta(minutes=5)).replace(tzinfo=None)))  # dos
    session.commit()
    assert alerts.withdraw_lost(now) == 1
    assert "ya no ofrece esta apuesta" in calls[0][2]["content"]
    assert alerts.withdraw_lost(now) == 0  # una sola vez


def test_kambi_pick_tells_the_worker_its_offer(session):
    _setup(session, start=NOW + timedelta(hours=3))
    lg = _log(session, bookmaker="Paf")
    session.add(Odds(game_id=1, market="player_points", player_id=1, line=8.5, side="over", bookmaker="Paf", price=1.92,
                     ref="7:9:8500", fetched_at=datetime.now(UTC).replace(tzinfo=None)))
    session.commit()
    assert alerts._kb(session, lg) == {"book": "pafes", "name": "Paf", "offer": "7", "outcome": "9", "line": 8500}
    assert alerts._kb(session, _log(session, key="pick:1:2")) is None  # Winamax: lo sigue por su cuenta


def test_history_posts_one_daily_summary_per_day(session, monkeypatch):
    sent = []
    monkeypatch.setattr(alerts, "open_from", lambda day: day - timedelta(days=5))  # sin semanas cerradas
    monkeypatch.setattr(alerts.discord, "send_files", lambda url, content, images: sent.append(content) or True)
    monkeypatch.setattr(alerts.card, "render_calendar", lambda *a: b"CAL")
    monkeypatch.setattr(alerts.card, "render_summary", lambda *a: b"SUM")
    monkeypatch.setenv("DISCORD_WEBHOOK_HISTORY", "https://discord.test/history")
    now = datetime.now(UTC)
    _setup(session, score=(110, 100), start=now - timedelta(days=2))
    session.add(Game(id=2, sport="nba", league="nba", start_time=now - timedelta(hours=12), home_team_id=1, away_team_id=2,
                     status="final", home_score=100, away_score=90))
    _log(session, result="win", settled_at=now, sent_at=now - timedelta(days=2, hours=2))
    _log(session, key="pick:2:1", game_id=2, result="loss", settled_at=now, sent_at=now - timedelta(hours=14))
    assert alerts.post_daily_history() is True
    assert len(sent) == 2 and all("✅ 1 acierto · ❌ 0 fallos" in sent[0] or "❌ 1 fallo" in c for c in sent)
    assert not any("📅" in c for c in sent)  # el tweet es del día: el mes va en el calendario


def test_tweets_never_mention_an_account_with_the_price():
    import re

    lg = PickLog(result="win", price=1.8, units=1.0, bet="−18,5 PRA P", title="P")
    pick = {"player": {"name": "P"}, "side": "under", "line": 18.5, "market": "player_points", "price": 1.8, "units": 1,
            "game": {}, "bookmaker": "Paf"}
    texts = [discord.tweet_text([lg], "02/12"), discord.pick_tweet("PICKS NBA (02/12)", [discord.tweet_pick_line(pick)])]
    assert not any(re.search(r"@\w", t) for t in texts)  # en X, "@1" etiqueta a la cuenta @1


def test_history_closes_weeks_and_months(session, monkeypatch):
    sent, deleted = [], []
    monkeypatch.setattr(alerts.discord, "send_files", lambda url, content, files: sent.append(content) or f"m{len(sent)}")
    monkeypatch.setattr(alerts.discord, "delete_message", lambda url, mid, **k: deleted.append(mid) or True)
    monkeypatch.setattr(alerts.card, "render_calendar", lambda *a: b"CAL")
    monkeypatch.setenv("DISCORD_WEBHOOK_HISTORY", "https://discord.test/history")
    _setup(session, score=(110, 100), start=datetime(2026, 11, 20, 20, tzinfo=UTC))  # acaba el 20/11 en Madrid
    session.add(Game(id=2, sport="nba", league="nba", start_time=datetime(2026, 12, 3, 19, tzinfo=UTC), home_team_id=1,
                     away_team_id=2, status="final", home_score=100, away_score=90))
    _log(session, result="win", settled_at=NOW, price=2.1, units=2.0, close_price=2.0, bet="Más de 8,5 P")
    _log(session, key="pick:1:2", result="win", settled_at=NOW, close_price=1.96)
    _log(session, key="pick:1:3", result="loss", settled_at=NOW)
    _log(session, key="pick:2:1", game_id=2, result="win", settled_at=NOW)
    alerts._store(session, "HISTORY", ["history:20/11:d1", "history-week:2026-11:3:w3", "history:03/12:d2"])

    assert alerts.close_history(datetime(2026, 12, 4, 9, tzinfo=UTC)) == 1  # el 04/12 se cierra noviembre
    (month,) = sent
    assert "Noviembre 2026" in month and "✅ 2 aciertos · ❌ 1 fallo (67%)" in month and "+2,12 u (+21,2 €)" in month
    assert "Cuota media 1,98" in month and "CLV +1,5% · 1 de 2" in month and "Mejor: Más de 8,5 P @ 2,10 (+2,20 u)" in month
    assert "Mejor racha: 2 aciertos seguidos" in month
    assert sorted(deleted) == ["d1", "w3"]  # el diario de diciembre se queda
    assert alerts.close_history(datetime(2026, 12, 4, 9, tzinfo=UTC)) == 0  # ya cerrado

    assert alerts.close_history(datetime(2026, 12, 8, 9, tzinfo=UTC)) == 1 and "Semana 1 · 01/12–07/12" in sent[-1]
    assert deleted[-1] == "d2" and "✅ 1 acierto · ❌ 0 fallos (100%)" in sent[-1]
    assert alerts.open_from(datetime(2026, 12, 8).date()).day == 8 and alerts.open_from(datetime(2026, 12, 30).date()).day == 22



def test_paf_in_fresh_books_and_raw_prudent_prob_and_pinnacle_clv(session):
    from bet321.models import Odds
    from bet321.picks import prefer_fresh

    side = {"best": {"bookmaker": "Betway", "price": 2.00}, "prices": [
        {"bookmaker": "Betway", "price": 2.00},
        {"bookmaker": "Paf", "price": 1.95},
    ]}
    assert prefer_fresh(side)["best"]["bookmaker"] == "Paf"

    start = NOW - timedelta(hours=12)
    _setup(session, score=(110, 100), start=start)
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"pts": 15}))
    # Pinnacle descargada antes del pick (sin descarga posterior al pick)
    at_pin = start - timedelta(hours=11)
    session.add(Odds(game_id=1, market="player_points", player_id=1, line=8.5, side="over", bookmaker="Pinnacle", price=1.70, fetched_at=at_pin))
    session.add(Odds(game_id=1, market="player_points", player_id=1, line=8.5, side="under", bookmaker="Pinnacle", price=2.20, fetched_at=at_pin))
    pick = {
        "game": {"id": 1, "sport": "nba"}, "market": "player_points", "player": {"id": 1, "name": "Test"},
        "stat": "pts", "side": "over", "line": 8.5, "bet_side": "over", "bet_line": 8.5, "label": "Más de 8.5", "title": "A vs B",
        "bookmaker": "Paf", "price": 1.95, "prob": 0.70, "market_prob": 0.50, "units": 1.0,
    }
    tracking.log(session, "k:paf", pick, start - timedelta(hours=10))
    session.commit()
    lg = session.scalar(select(PickLog).where(PickLog.key == "k:paf"))
    assert lg.raw_prob == 0.70
    assert lg.prudent_prob == pytest.approx(0.55, abs=1e-4)
    (done,) = tracking.settle(session, NOW)
    assert done.close_prob is None and done.clv is None  # sin cuota posterior al envío, no se mide CLV con datos previos


def test_history_waits_for_the_whole_jornada(session, monkeypatch):
    sent = []
    monkeypatch.setattr(alerts.discord, "send_files", lambda url, content, images: sent.append(content) or "m")
    monkeypatch.setattr(alerts.card, "render_calendar", lambda *a: b"CAL")
    monkeypatch.setattr(alerts.card, "render_summary", lambda *a: b"SUM")
    monkeypatch.setenv("DISCORD_WEBHOOK_HISTORY", "https://discord.test/history")
    first = datetime(2026, 12, 6, 0, 0, tzinfo=UTC)  # 1:00 y 3:00 en Madrid: la misma jornada de la NBA
    _setup(session, score=(110, 100), start=first)
    session.add(Game(id=2, sport="nba", league="nba", start_time=first + timedelta(hours=2), home_team_id=1,
                     away_team_id=2, status="scheduled"))
    _log(session, result="win", settled_at=first + timedelta(hours=3))
    late = _log(session, key="pick:2:1", game_id=2)
    last_end = first + timedelta(hours=2) + tracking.GAME_LENGTH["nba"]
    assert alerts.post_daily_history(last_end) is False and sent == []  # queda un partido de la jornada
    late.result, late.settled_at = "loss", last_end
    session.commit()
    assert alerts.post_daily_history(last_end + timedelta(minutes=30)) is False  # 1 h de margen por si corrigen stats
    assert alerts.post_daily_history(last_end + timedelta(hours=1)) is True and len(sent) == 1
    assert "❌ 1 fallo" in sent[0] and "✅ 1 acierto" in sent[0]
    assert alerts.post_daily_history(last_end + timedelta(hours=2)) is False  # una vez por jornada


def test_history_is_one_message_per_nba_day_and_never_comes_back(session, monkeypatch):
    # 28/12: la jornada del 26 (tarde y madrugada en España) salía partida en dos días y volvía a publicarse 3 días después
    sent, edited = [], []
    monkeypatch.setattr(alerts.discord, "send_files", lambda url, content, images: sent.append(content) or f"m{len(sent)}")
    monkeypatch.setattr(alerts.discord, "edit_files", lambda url, mid, content, images: edited.append((mid, content)) or True)
    monkeypatch.setattr(alerts.card, "render_calendar", lambda *a: b"CAL")
    monkeypatch.setattr(alerts.card, "render_summary", lambda *a: b"SUM")
    monkeypatch.setenv("DISCORD_WEBHOOK_HISTORY", "https://discord.test/history")
    _setup(session, score=(110, 100), start=datetime(2026, 12, 26, 18, tzinfo=UTC))  # 19:00 en Madrid
    for id_, start in ((2, datetime(2026, 12, 26, 22)), (3, datetime(2026, 12, 27, 3, 30)), (4, datetime(2026, 12, 27, 18))):
        session.add(Game(id=id_, sport="nba", league="nba", start_time=start.replace(tzinfo=UTC), home_team_id=1, away_team_id=2, status="final"))
    for game in (1, 2, 3):
        _log(session, key=f"pick:{game}:1", game_id=game, result="win", settled_at=NOW)
    stuck = _log(session, key="pick:3:2", game_id=3)  # sin estadísticas: se liquida al día siguiente
    at, last = datetime(2026, 12, 26, 18, tzinfo=UTC), datetime(2026, 12, 31, tzinfo=UTC)
    while at < last:  # una pasada cada media hora durante cuatro días
        if at == datetime(2026, 12, 28, 6, tzinfo=UTC):
            stuck.result = "loss"
            session.commit()
        alerts.post_daily_history(at)
        at += timedelta(minutes=30)
    assert len(sent) == 1 and "Jornada 26/12" in sent[0] and "✅ 3 aciertos · ❌ 0 fallos" in sent[0]
    ((mid, content),) = edited  # el que faltaba corrige el mismo mensaje
    assert mid == "m1" and "✅ 3 aciertos · ❌ 1 fallo" in content


def test_history_waits_for_nba_games_without_a_pick(session):
    first = datetime(2026, 12, 26, 18, tzinfo=UTC)
    _setup(session, score=(110, 100), start=first)
    session.add(Game(id=2, sport="nba", league="nba", start_time=first + timedelta(hours=9), home_team_id=1, away_team_id=2, status="scheduled"))
    _log(session, result="win", settled_at=NOW)
    day = alerts.matchday(first)
    assert not alerts.jornada_over(session, day, first + timedelta(hours=5))  # aún puede salir un pick del de la madrugada
    assert alerts.jornada_over(session, day, first + timedelta(hours=12, minutes=30))


def test_the_month_closes_with_its_last_night(session, monkeypatch):
    sent = []
    monkeypatch.setattr(alerts.discord, "send_files", lambda url, content, files: sent.append(content) or "m")
    monkeypatch.setattr(alerts.card, "render_calendar", lambda *a: b"CAL")
    monkeypatch.setenv("DISCORD_WEBHOOK_HISTORY", "https://discord.test/history")
    _setup(session, score=(110, 100), start=datetime(2027, 1, 1, 1, tzinfo=UTC))  # 2:00 del 1 de enero: jornada del 31
    _log(session, result="win", settled_at=NOW)
    alerts._store(session, "HISTORY", ["history-month:2026-11:-", *(f"history-week:2026-12:{k}:-" for k in (1, 2, 3))])
    assert alerts.close_history(datetime(2027, 1, 1, 6, tzinfo=UTC)) == 0  # 7:00: sigue siendo la jornada del 31
    assert alerts.close_history(datetime(2027, 1, 1, 7, 5, tzinfo=UTC)) == 1 and "Diciembre 2026" in sent[0] and "✅ 1 acierto" in sent[0]


def test_night_messages_are_silent():
    assert discord.quiet(datetime(2026, 12, 7, 4, 59, tzinfo=UTC))  # lunes 5:59 en Madrid
    assert not discord.quiet(datetime(2026, 12, 7, 5, 0, tzinfo=UTC))  # lunes 6:00
    assert discord.quiet(datetime(2026, 12, 6, 7, 30, tzinfo=UTC))  # domingo 8:30: el fin de semana, hasta las 9
    assert not discord.quiet(datetime(2026, 12, 6, 22, 0, tzinfo=UTC))  # domingo 23:00


def test_picks_always_sound_and_what_happens_inside_them_never_does(monkeypatch):
    posts, bot = [], []
    ok = SimpleNamespace(status_code=200, is_success=True, is_error=False, json=lambda: {"channel_id": "9", "id": "9"})
    muted = lambda body: bool(body.get("flags", 0) & discord.SILENT)
    monkeypatch.setattr(discord.httpx, "post", lambda url, timeout, json: posts.append(muted(json)) or ok)
    monkeypatch.setattr(discord, "_bot", lambda method, path, body: bot.append(muted(body)) or ok)
    for night in (True, False):
        monkeypatch.setattr(discord, "quiet", lambda night=night: night)
        discord.send_one("u", {}, thread_name="pick")  # un pick nuevo
        discord.send_one("u", {}, loud=True)  # el VIP
        discord.send_one("u", {}, thread_id="9")  # los detalles y cómo va
        discord.send_one("u", {})  # otro aviso: de noche, mudo
        assert posts == [False, False, True, night]
        posts.clear()
        discord.post_in_thread("9", "ha subido")
        discord.note_pick("9", "8", "título", "ya no está")
    assert bot == [True] * 4


def test_price_rise_is_explained_once_per_step(session, monkeypatch):
    sent = []
    monkeypatch.setattr(discord, "post_in_thread", lambda ch, text: sent.append(text) or True)
    fields = []
    monkeypatch.setattr(discord, "set_field", lambda url, mid, prefix, name, value, thread_id=None: fields.append(value) or True)
    monkeypatch.setenv("DISCORD_WEBHOOK_PICKS_NBA", "https://discord.test/picks")
    now = datetime.now(UTC)
    _setup(session, start=now + timedelta(hours=3))
    lg = _log(session, channel_id="t1", message_id="t1", bookmaker="LeoVegas", price=1.73, min_price=1.68,
              prudent_prob=0.5956, sent_at=(now - timedelta(hours=5)).replace(tzinfo=None))
    line = {"game_id": 1, "market": "player_points", "player_id": 1, "line": 8.5, "side": "over"}
    for book, was, now_ in (("Winamax", 1.68, 1.80), ("LeoVegas", 1.75, 1.67), ("Paf", 1.75, 1.67)):
        session.add(Odds(**line, bookmaker=book, price=was, fetched_at=(now - timedelta(hours=6)).replace(tzinfo=None)))
        session.add(Odds(**line, bookmaker=book, price=now_, fetched_at=(now - timedelta(minutes=3)).replace(tzinfo=None)))
    session.commit()
    assert alerts.explain_rises(now) == 1
    assert "1,80 en Winamax" in sent[0] and "solo sube en Winamax" in sent[0] and "Sigue valiendo" in sent[0]
    assert fields == ["**1,80 en Winamax** (salió a 1,73 en LeoVegas) · ✅ sigue valiendo (mínimo 1,68)"]  # y arriba del pick
    assert alerts.explain_rises(now) == 0  # la misma subida no se repite
    session.add(Odds(**line, bookmaker="Winamax", price=1.86, fetched_at=(now - timedelta(minutes=1)).replace(tzinfo=None)))
    session.commit()
    assert alerts.explain_rises(now) == 1 and "1,86" in sent[1]  # sube otro escalón: otro aviso
    assert "1,86 en Winamax" in fields[-1]

    def winamax(price):
        session.add(Odds(**line, bookmaker="Winamax", price=price, fetched_at=now.replace(tzinfo=None)))
        session.commit()
        assert alerts.explain_rises(now) == 0  # sin avisos nuevos dentro del pick
        return len(fields), fields[-1]

    n, value = winamax(1.78)  # baja, pero aún mejora la de salida: el campo de arriba lo dice
    assert n == 3 and "1,78 en Winamax" in value
    assert winamax(1.60) == (4, None)  # ya no mejora la de salida: se quita
    assert winamax(1.60) == (4, None)  # y no se edita otra vez sin cambios
    assert lg.id


def test_set_field_without_value_only_removes_it(monkeypatch):
    import httpx

    req = httpx.Request("GET", "https://discord.test")
    embed = {"fields": [{"name": "📈 Mejor cuota ahora", "value": "1,67"}, {"name": "Otro", "value": "x"}]}
    monkeypatch.setattr(httpx, "get", lambda *a, **k: httpx.Response(200, json={"embeds": [embed]}, request=req))
    patched = []
    monkeypatch.setattr(httpx, "patch", lambda *a, json, **k: patched.append(json) or httpx.Response(200, request=req))
    assert discord.set_field("https://discord.test", "m1", "📈 Mejor cuota", "📈 Mejor cuota ahora", None)
    assert [f["name"] for f in patched[0]["embeds"][0]["fields"]] == ["Otro"]



def test_value_alert_says_when_its_price_changes(session, monkeypatch):
    edits = []
    monkeypatch.setattr(discord, "edit_content", lambda url, mid, text: edits.append(text) or True)
    monkeypatch.setenv("DISCORD_WEBHOOK_NBA_VALUE", "https://discord.test/value")
    now = datetime.now(UTC)
    _setup(session, start=now + timedelta(hours=3))
    line = {"game_id": 1, "market": "totals", "line": 230.5, "side": "under", "bookmaker": "Paf"}
    session.add(Odds(**line, price=2.14, fetched_at=(now - timedelta(minutes=6)).replace(tzinfo=None)))
    session.add(AlertSent(key="valmsg:m1:2.14:1.95:value:1:totals:None:230.5:under:Paf", channel="NBA_VALUE", sent_at=now))
    session.commit()
    assert alerts.update_values(now) == 0  # igual que al salir
    session.add(Odds(**line, price=1.98, fetched_at=now.replace(tzinfo=None)))
    session.commit()
    assert alerts.update_values(now) == 1
    assert "Ha bajado: Paf paga 1,98" in edits[0] and "ya no tiene valor" in edits[0]
    assert alerts.update_values(now) == 0  # una vez por cambio


def test_price_state_shows_the_best_price_now_against_the_minimum(session):
    now = datetime.now(UTC)
    _setup(session, start=now + timedelta(hours=3))
    lg = _log(session, min_price=1.68, channel_id="t1", message_id="t1", sent_at=(now - timedelta(hours=1)).replace(tzinfo=None))
    line = {"game_id": 1, "market": "player_points", "player_id": 1, "line": 8.5, "side": "over"}
    assert alerts._price_state(session, lg, now) == "❌ ya no se ofrece"
    session.add(Odds(**line, bookmaker="Paf", price=1.67, fetched_at=(now - timedelta(minutes=2)).replace(tzinfo=None)))
    session.commit()
    assert alerts._price_state(session, lg, now) == "❌ 1,67 en Paf, ya sin valor (mín. 1,68)"
    session.add(Odds(**line, bookmaker="Winamax", price=1.80, fetched_at=(now - timedelta(minutes=2)).replace(tzinfo=None)))
    session.commit()
    assert alerts._price_state(session, lg, now) == "✅ **1,80 en Winamax** (mín. 1,68)"
    assert "1,80 en Winamax" in alerts._open_picks(session, set(), now)
    assert alerts._open_picks(session, {lg.id}, now) == ""  # ya marcado: va en "En juego"


def test_closing_uses_pinnacle_on_a_nearby_line(session):
    start = datetime.now(UTC) + timedelta(minutes=5)
    _setup(session, start=start)
    lg = _log(session, line=4.5, sent_at=(start - timedelta(hours=3)).replace(tzinfo=None))
    at = (start - timedelta(minutes=12)).replace(tzinfo=None)
    for side, price in (("over", 1.70), ("under", 2.08)):  # Pinnacle solo da 3,5
        session.add(Odds(game_id=1, market="player_points", player_id=1, line=3.5, side=side, bookmaker="Pinnacle",
                         price=price, fetched_at=at))
    session.commit()
    _, prob = tracking.closing(session, lg, start)
    over_35 = tracking.devig({"over": 1.70, "under": 2.08})["over"]
    assert prob == pytest.approx(tracking.shifted_over(over_35, 3.5, 4.5, tracking.DISPERSION["player_points"]))
    assert prob < over_35
    assert tracking.shifted_over(0.5, 6.5, 6.5) == pytest.approx(0.5, abs=1e-6)  # misma línea: igual


def test_count_over_matches_poisson_and_spreads_wider():
    assert tracking.count_over(5.0, 4.5, 1.0) == pytest.approx(tracking.poisson_over(5.0, 4.5))
    assert tracking.count_over(5.0, 4.5, 1.0001) == pytest.approx(tracking.poisson_over(5.0, 4.5), abs=1e-3)
    # con más dispersión, bajar 2 puntos de línea sube menos el «más de» que con Poisson
    poisson, wide = tracking.shifted_over(0.5, 21.5, 19.5), tracking.shifted_over(0.5, 21.5, 19.5, 2.7)
    assert 0.5 < wide < poisson
    assert 0.60 < wide < 0.66  # media ~21,5 y desviación ~7,6: P(X > 19,5) ≈ 0,62


def test_closing_alt_line_uses_other_books_main_line(session):
    """Línea alternativa (solo «más de»): el consenso del resto de casas en la línea principal cercana, trasladado."""
    start = datetime.now(UTC) + timedelta(minutes=5)
    _setup(session, start=start)
    lg = _log(session, line=19.5, sent_at=(start - timedelta(hours=3)).replace(tzinfo=None))
    at = (start - timedelta(minutes=12)).replace(tzinfo=None)
    rows = [("Winamax", 19.5, "over", 1.60), ("Winamax", 21.5, "over", 1.90), ("Winamax", 21.5, "under", 1.90),
            ("Bet365", 21.5, "over", 1.85), ("Bet365", 21.5, "under", 1.95)]
    for book, line, side, price in rows:
        session.add(Odds(game_id=1, market="player_points", player_id=1, line=line, side=side, bookmaker=book,
                         price=price, fetched_at=at))
    session.commit()
    _, prob = tracking.closing(session, lg, start)
    fair, _ = tracking.fair_probs({"Winamax": {"over": 1.90, "under": 1.90}, "Bet365": {"over": 1.85, "under": 1.95}},
                                  ["over", "under"])
    assert prob == pytest.approx(tracking.shifted_over(fair["over"], 21.5, 19.5, 2.7)) and prob > fair["over"]


def test_closing_with_a_single_complete_book(session):
    start = datetime.now(UTC) + timedelta(minutes=5)
    _setup(session, start=start)
    lg = _log(session, line=4.5, sent_at=(start - timedelta(hours=3)).replace(tzinfo=None))
    at = (start - timedelta(minutes=12)).replace(tzinfo=None)
    for book, side, price in (("Paf", "over", 1.80), ("Paf", "under", 1.95), ("LeoVegas", "under", 1.90)):
        session.add(Odds(game_id=1, market="player_points", player_id=1, line=4.5, side=side, bookmaker=book,
                         price=price, fetched_at=at))
    session.commit()
    _, prob = tracking.closing(session, lg, start)
    assert prob == pytest.approx(tracking.devig({"over": 1.80, "under": 1.95})[lg.side])


def _bet(market, side, line, player=None, sport="nba"):
    return {"game": {"id": 1, "sport": sport}, "market": market, "player": player, "line": line, "side": side,
            "bookmaker": "Winamax", "price": 2.10, "fair_price": 1.95}


def test_value_alerts_are_logged_settled_and_measured_at_one_unit(session):
    _setup(session, score=(100, 100))
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"pts": 12}))
    tracking.log_value(session, "value:a", _bet("player_points", "over", 8.5, {"id": 1}), NOW)  # gana
    tracking.log_value(session, "value:b", _bet("h2h", "draw", None, sport="football"), NOW)  # empate: gana
    tracking.log_value(session, "value:c", _bet("totals", "over", 210.5), NOW)  # 200 puntos: pierde
    tracking.log_value(session, "value:d", _bet("h2h_2up", "home", None), NOW)  # no se puede liquidar: no se apunta
    session.commit()
    assert {lg.result for lg in tracking.settle_values(session, NOW)} == {"win", "loss"}
    r = tracking.value_record(session)
    assert (r["n"], r["won"], r["lost"], r["units"]) == (3, 2, 1, 1.2)  # 2 × 1,10 − 1
    assert not tracking.settle_values(session, NOW)  # ya liquidados


def test_shadow_football_props_are_settled_but_not_in_value_record(session):
    _setup(session, score=(1, 0))
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"sot": 2}))
    row = {**_bet("player_shots_on_target", "over", 0.5, {"id": 1}, sport="football"), "stat": "sot", "prob": 0.6}
    assert tracking.log_shadow(session, [row, row], NOW) == 1  # una vez por prop
    assert tracking.log_shadow(session, [row], NOW) == 0
    assert [lg.result for lg in tracking.settle_values(session, NOW)] == ["win"]
    assert tracking.value_record(session)["n"] == 0


def test_shadow_lineups_only_close_to_kickoff(session):
    _setup(session, start=NOW + timedelta(minutes=60))
    session.add(Player(id=2, name="Q", team_id=1))
    for pid in (1, 2):
        row = {**_bet("player_fouls", "over", 0.5, {"id": pid}, sport="football"), "stat": "fouls", "prob": 0.6}
        tracking.log_shadow(session, [row], NOW)
    calls = []
    fetch = lambda s, game: calls.append(game.id) or {1: "bench"}  # el 2 no está convocado
    assert tracking.shadow_lineups(session, NOW - timedelta(hours=1), fetch) == 0 and not calls  # aún lejos
    assert tracking.shadow_lineups(session, NOW, fetch) == 2 and calls == [1]  # una petición por partido
    got = dict(session.execute(select(ValueLog.player_id, ValueLog.lineup)).all())
    assert got == {1: "bench", 2: "out"}
    assert tracking.shadow_lineups(session, NOW, fetch) == 0  # ya puestas


def test_choose_shadow_starters_best_first_with_own_cap(session, monkeypatch):
    _setup(session, start=NOW)
    session.add_all(Player(id=i, name=f"P{i}", team_id=1) for i in range(2, 15))
    rows = [(1, "player_fouls", "starter", 0.9), (1, "player_shots_on_target", "starter", 0.95),  # mismo jugador
            (2, "player_fouls", "bench", 2.0), (3, "player_fouls", "out", 2.0)]  # suplente y fuera: no
    rows += [(i, "player_fouls", "starter", 0.5) for i in range(4, 15)]  # 11 más: el tope deja 9
    for pid, market, lineup, score in rows:
        session.add(tracking.ValueLog(key=f"shadow:1:{market}:{pid}", sent_at=NOW, game_id=1, sport="football",
                                      market=market, player_id=pid, stat="fouls", side="over", line=0.5,
                                      bookmaker="Winamax", price=1.6, prob=0.6, lineup=lineup, score=score,
                                      prudent_ev=0.0))
    session.commit()
    assert tracking.choose_shadow(session) == 10
    chosen = session.execute(select(ValueLog.player_id, ValueLog.market).where(ValueLog.chosen.is_(True))).all()
    assert (1, "player_shots_on_target") in chosen and (1, "player_fouls") not in chosen  # el de mejor nota
    assert not {2, 3} & {p for p, _ in chosen}
    monkeypatch.setattr(tracking, "SHADOW_STRONG_UNITS", 11.0)
    session.add(tracking.ValueLog(key="shadow:1:x:15", sent_at=NOW, game_id=1, sport="football", market="x",
                                  player_id=None, stat="fouls", side="over", line=0.5, bookmaker="Winamax",
                                  price=1.6, prob=0.6, lineup="starter", score=0.1, prudent_ev=0.1))
    session.commit()
    assert tracking.choose_shadow(session) == 1  # muy bueno: cabe en la reserva
    assert tracking.choose_shadow(session) == 0


def test_value_report_every_25_settled(session, monkeypatch):
    _setup(session, score=(110, 100))
    for i in range(25):
        tracking.log_value(session, f"value:{i}", _bet("h2h", "home", None), NOW)
    session.commit()
    tracking.settle_values(session, NOW)
    sent = []
    monkeypatch.setenv("DISCORD_WEBHOOK_STATUS", "https://discord.test/s")
    monkeypatch.setattr(discord, "send", lambda url, embeds: sent.append(embeds[0]) or True)
    monkeypatch.setattr(alerts, "SessionLocal", lambda: session)
    alerts.value_report(session)
    alerts.value_report(session)  # una vez por cada 25
    assert len(sent) == 1 and sent[0]["title"] == "💰 Repaso del value (25 avisos)"
    assert "25 acertados y 0 fallados · +27,50 u" in sent[0]["description"]


def test_top_pick_per_matchday_and_record(session):
    _setup(session, start=NOW)
    session.add_all(Player(id=i, name=f"P{i}", team_id=1) for i in range(2, 5))
    for pid, score in ((2, 0.5), (3, 0.9), (4, 0.7)):
        session.add(tracking.ValueLog(key=f"shadow:1:player_fouls:{pid}", sent_at=NOW, game_id=1, sport="football",
                                      market="player_fouls", player_id=pid, stat="fouls", side="over", line=0.5,
                                      bookmaker="Winamax", price=1.8, prob=0.6, lineup="starter", score=score,
                                      prudent_ev=0.0))
    session.commit()
    tracking.choose_shadow(session)
    assert session.scalars(select(ValueLog.player_id).where(ValueLog.top.is_(True))).all() == [3]
    session.add(tracking.ValueLog(key="shadow:1:x:5", sent_at=NOW, game_id=1, sport="football", market="x",
                                  player_id=None, stat="fouls", side="over", line=0.5, bookmaker="Winamax",
                                  price=1.6, prob=0.6, lineup="starter", score=5.0, prudent_ev=0.0))
    session.commit()
    tracking.choose_shadow(session)  # uno mejor más tarde: el nº1 de la jornada ya está fijado
    assert session.scalars(select(ValueLog.player_id).where(ValueLog.top.is_(True))).all() == [3]
    top = session.scalar(select(ValueLog).where(ValueLog.top.is_(True)))
    top.result = "win"
    session.add(tracking.AlertSent(key="star-of:99:nba:2026-12-02:m", channel="STAR_NBA", sent_at=NOW))
    session.commit()
    rec = tracking.top_record(session)
    assert rec["football"]["n"] == 1 and rec["football"]["units"] == 0.8 and rec["nba"]["n"] == 0


def test_streak_pick_is_not_born_below_its_min_price():
    """12/12: la cuota mínima salía por encima de la de salida y el pick se retiraba nada más enviarse."""
    from bet321.picks import with_min_price

    pick = with_min_price({"price": 1.80, "prob": 0.62, "market_prob": 0.52})
    assert round(1 / tracking.conservative_prob(pick), 2) < pick["price"]


def test_timing_study_logs_each_window_once_and_apart(session):
    _setup(session, score=(110, 100), start=NOW)
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"pts": 12}))

    def row(price, l20=0.75, line=8.5):
        bet = _bet("player_points", "over", line, {"id": 1})
        return {**bet, "game": {**bet["game"], "start_time": NOW.isoformat()}, "stat": "pts", "price": price, "prob": 0.65,
                "market_prob": 0.55, "edge": 0.1, "rates": [("L20", l20 * 20, 20)]}

    def variants():
        return {lg.key.split(":")[1]: (lg.price, lg.line) for lg in session.scalars(select(tracking.ValueLog))}

    log = tracking.log_study
    assert log(session, [row(1.70, 0.7, 9.5), row(1.65)], NOW - timedelta(hours=20)) == 1  # mal precio: solo "36h"
    assert variants() == {"36h": (1.65, 8.5)}  # uno por jugador: el de mejor racha
    assert log(session, [row(1.80)], NOW - timedelta(hours=5)) == 3  # buen precio (0,99)
    assert log(session, [row(1.80)], NOW - timedelta(hours=4)) == 0
    assert log(session, [row(1.60)], NOW - timedelta(minutes=30)) == 1
    assert variants() == {"36h": (1.65, 8.5), "36h-precio": (1.80, 8.5), "6h": (1.80, 8.5), "6h-precio": (1.80, 8.5),
                          "1h": (1.60, 8.5)}
    assert len(tracking.settle_values(session, NOW)) == 5
    assert tracking.value_record(session)["n"] == 0  # no cuenta en el repaso del value
    r = tracking.study_record(session)["36h"]
    assert (r["won"], r["lost"], r["units"], r["clv"]) == (1, 0, 0.65, None)
    two = [row(2.0, line=10.5) | {"score": 0.7, "prudent_ev": None}, row(2.1) | {"score": 0.8, "prudent_ev": 0.02}]
    assert tracking.log_versions(session, {"unidades": two, "clv": two[:1]}, NOW) == 2  # uno por jugador en cada versión
    assert tracking.log_versions(session, {"unidades": two}, NOW) == 0
    tracking.settle_values(session, NOW)
    assert tracking.study_record(session)["unidades"]["units"] == 1.1  # el de más nota; sale sola en el repaso
    team = row(2.0) | {"player": None, "market": "totals", "stat": "v", "side": "over", "line": 1.0, "bet_side": "under",
                       "bet_line": 215.5, "score": 0.1, "prudent_ev": None}  # fmt: skip
    assert tracking.log_versions(session, {"equipo": [team, team | {"score": 0.05}]}, NOW) == 1  # una por partido
    tracking.settle_values(session, NOW)
    assert tracking.study_record(session)["equipo"]["won"] == 1  # 110-100: menos de 215,5 (la apuesta, no el gráfico)


def test_team_study_only_looks_at_games_without_one(session):
    from bet321 import picks

    _setup(session)
    game = session.get(Game, 1)
    game.start_time = datetime.now(UTC).replace(tzinfo=None) + timedelta(hours=6)
    session.commit()
    assert picks._games_without_team_study(session) == {1}
    team = {"game": {"id": 1}, "player": None, "market": "totals", "stat": "v", "side": "over", "line": 1.0, "bet_side": "under",
            "bet_line": 215.5, "bookmaker": "Paf", "price": 1.9, "prob": 0.6, "score": 0.1, "prudent_ev": None}  # fmt: skip
    tracking.log_versions(session, {"equipo": [team]}, NOW)
    assert picks._games_without_team_study(session) == set()


def test_nba_test_picks_are_apart_from_football_shadow_and_value(session):
    _setup(session, score=(110, 100))
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"pts": 12}))
    row = {**_bet("player_points", "over", 8.5, {"id": 1}), "stat": "pts", "prob": 0.6, "score": 0.8, "prudent_ev": -0.04}
    assert tracking.log_shadow(session, [row], NOW, tracking.TEST) == 1
    assert tracking.log_shadow(session, [row], NOW, tracking.TEST) == 0  # una vez por prop
    assert tracking.log_shadow(session, [row], NOW) == 1  # la sombra de fútbol lleva su propia lista
    (lg,) = session.scalars(select(tracking.ValueLog).where(tracking.ValueLog.key.like("prueba:%"))).all()
    assert (lg.sport, lg.prudent_ev) == ("nba", -0.04)
    assert len(tracking.settle_values(session, NOW)) == 2
    assert tracking.value_record(session)["n"] == 0


def test_withdrawn_pick_comes_back_when_line_returns_with_value(session, monkeypatch):
    calls = []
    monkeypatch.setattr(discord, "_bot", lambda method, path, body=None: calls.append((method, path, body)) or
                        type("R", (), {"is_success": True})())
    now = datetime.now(UTC)
    _setup(session, start=now + timedelta(hours=3))
    _log(session, channel_id="t1", message_id="t1", min_price=1.85, bet="+8,5 puntos P", sent_at=now,
         withdrawn_at=now - timedelta(minutes=30))
    line = dict(game_id=1, market="player_points", player_id=1, line=8.5, side="over", bookmaker="Winamax")
    session.add(Odds(**line, price=1.80, fetched_at=(now - timedelta(minutes=1)).replace(tzinfo=None)))
    session.commit()
    assert alerts.restore_back(now) == 0  # vuelve la línea pero a 1,80: sigue sin valor
    session.add(Odds(**line, price=1.95, fetched_at=now.replace(tzinfo=None)))
    session.commit()
    assert alerts.restore_back(now + timedelta(seconds=1)) == 1
    (_, _, msg), (_, _, rename) = calls
    assert "Vuelve a valer" in msg["content"] and "1,95" in msg["content"] and not rename["name"].startswith("📉")
    session.expire_all()
    assert session.scalar(select(PickLog)).withdrawn_at is None
    assert alerts.restore_back(now + timedelta(seconds=2)) == 0  # una sola vez


def test_line_error_backs_the_side_its_odd_line_favours():
    even = {"over": 1.9, "under": 1.9}
    books = {"Pinnacle": {30.5: even}, "Bet365": {30.5: even}, "Betway": {30.5: even},
             "Winamax": {28.5: {"over": 1.9, "under": 1.9}}}  # dos puntos más baja: el más está regalado
    [e] = tracking.line_errors(books)
    assert (e["bookmaker"], e["line"], e["side"], e["consensus"]) == ("Winamax", 28.5, "over", 30.5)
    assert e["prob"] > 0.6 and e["ev"] > 0.1
    assert tracking.line_errors({k: v for k, v in books.items() if k != "Betway"}) == []  # pocas casas: sin consenso


def test_line_errors_are_logged_once_in_secret(session):
    from bet321.models import Odds, Team

    now = datetime(2026, 12, 13, 18, tzinfo=UTC)
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Player(id=1, name="P", team_id=1))
    session.add(Game(id=1, sport="nba", league="nba", start_time=(now + timedelta(hours=3)).replace(tzinfo=None),
                     home_team_id=1, away_team_id=2, status="scheduled"))
    session.flush()
    at = (now - timedelta(minutes=10)).replace(tzinfo=None)
    for book, line in (("Pinnacle", 30.5), ("Bet365", 30.5), ("Betway", 30.5), ("Winamax", 28.5)):
        for side in ("over", "under"):
            session.add(Odds(game_id=1, market="player_points", player_id=1, line=line, side=side, bookmaker=book,
                             price=1.9, fetched_at=at))
    session.commit()
    assert tracking.log_line_errors(session, now) == 1
    assert tracking.log_line_errors(session, now) == 0  # la cuota de la primera vez
    lg = session.scalar(select(ValueLog).where(ValueLog.key.like("linea:%")))
    assert (lg.bookmaker, lg.side, lg.line, lg.stat, lg.score) == ("Winamax", "over", 28.5, "pts", 30.5)
    assert tracking.log_line_errors(session, now - timedelta(hours=3)) == 0  # aún lejos del partido


def test_no_clv_without_fair_closing_prob(session):
    """Con solo la cuota de nuestra casa al cierre (sin el otro lado) no hay CLV: la cuota a secas lleva el margen."""
    from bet321.models import Odds

    start = NOW - timedelta(hours=12)
    _setup(session, score=(110, 100), start=start)
    session.add(PlayerGameStats(player_id=1, game_id=1, team_id=1, stats={"pts": 12}))
    session.add(Odds(game_id=1, market="player_points", player_id=1, line=8.5, side="over", bookmaker="Winamax",
                     price=1.75, fetched_at=start - timedelta(hours=1)))
    session.commit()
    _log(session)
    (done,) = tracking.settle(session, NOW)
    assert done.close_price == 1.75 and done.close_prob is None and done.clv is None


def test_under_is_withdrawn_when_the_star_is_ruled_out_later(session, monkeypatch):
    calls = []
    monkeypatch.setattr(discord, "_bot", lambda method, path, body=None: calls.append((method, path, body)) or
                        type("R", (), {"is_success": True})())
    now = datetime.now(UTC)
    _setup(session, start=now + timedelta(hours=3))
    session.add(Player(id=2, name="Estrella", team_id=1))
    for i in range(6):
        session.add(Game(id=10 + i, sport="nba", league="nba", start_time=now - timedelta(days=2 + i), home_team_id=1,
                         away_team_id=2, status="final", home_score=100, away_score=90))
        session.flush()
        session.add_all([PlayerGameStats(player_id=p, game_id=10 + i, team_id=1, minutes=30, stats={"pts": pts, "reb": 1, "ast": 1})
                         for p, pts in ((1, 8), (2, 30))])
    line = dict(game_id=1, market="player_points", player_id=1, line=9.5, bookmaker="Paf", price=1.9)
    for key, side in (("pick:1:1", "under"), ("pick:1:9", "over")):
        _log(session, key=key, channel_id=key, message_id=key, side=side, line=9.5, bookmaker="Paf", price=1.9, min_price=1.7, sent_at=now)
        session.add(Odds(**line, side=side, fetched_at=now.replace(tzinfo=None)))
    session.commit()
    assert alerts.withdraw_lost(now) == 0  # juega la estrella
    session.add(Injury(sport="nba", player_id=2, team_id=1, status="Out", source="espn", reported_at=now))
    session.commit()
    assert alerts.withdraw_lost(now) == 1 and "Estrella es baja" in calls[0][2]["content"]  # el «más de» se queda
    assert alerts.withdraw_lost(now) == 0 and alerts.restore_back(now) == 0  # la cuota vale, pero sigue faltando
    session.execute(delete(Injury))
    session.commit()
    assert alerts.restore_back(now) == 1  # al final juega


def test_withdrawn_vip_is_told_in_telegram(session, monkeypatch):
    sent = []
    monkeypatch.setattr(discord, "note_pick", lambda *args: True)
    monkeypatch.setattr(telegram, "_cfg", lambda: ("t", "pub", "vip", None))
    monkeypatch.setattr(telegram, "send_message", lambda chat, text, **kw: sent.append((chat, text)) or 7)
    _setup(session)
    for key, vip in (("pick:1:1", True), ("pick:1:2", False)):
        _log(session, key=key, channel_id="c", message_id="m", bet="-8,5 puntos P", vip=vip)
    session.commit()
    for lg in session.scalars(select(PickLog)).all():
        assert alerts._withdraw(session, lg, "🚑", "🚑 **A & B es baja.** Sin más.", NOW)
    assert sent == [("vip", "<b>★ VIP · -8,5 puntos P</b>\n🚑 <b>A &amp; B es baja.</b> Sin más.")]  # solo el VIP
    assert session.scalar(select(AlertSent.key).where(AlertSent.key.like("tg:%"))) == "tg:pick:1:1:vip:7"
    edited = []
    monkeypatch.setattr(telegram, "edit_message", lambda chat, mid, text, **kw: edited.append((chat, mid)) or True)
    alerts._tell_vip(session, session.scalar(select(PickLog).where(PickLog.vip)), "✅ **Vuelve a valer**")
    assert edited == [("vip", 7)] and len(sent) == 1  # el mismo mensaje, corregido


def test_shown_clv_is_our_price_against_the_closing_price():
    """28/12: Schröder a 1,83 que cierra a 1,74 es CLV positivo, diga lo que diga la probabilidad sin margen."""
    def clv(price, close):
        return PickLog(price=price, close_price=close, clv=-0.02).price_clv

    assert (clv(1.83, 1.74), clv(1.85, 1.83), clv(2.0, 1.5)) == (0.0517, 0.0109, 0.3333)
    assert clv(1.8, 2.0) == -0.1 and clv(1.8, 1.8) == 0 and clv(1.8, None) is None

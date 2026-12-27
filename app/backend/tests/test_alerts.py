import json as jsonlib
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from bet321.db import SessionLocal
from bet321.models import AlertSent, Game, Odds, PickLog, Player, Team
from bet321 import tracking
from bet321.notify import alerts, discord

NOW = datetime.now(UTC).replace(microsecond=0)
CHANNELS = ("NBA_VALUE", "FOOTBALL_VALUE", "SUREBETS", "ODDS_ERRORS", "DAILY_SUMMARY", "PICKS_NBA", "PICKS_FOOTBALL", "BALANCE")


class Posts(list):
    status = 204


@pytest.fixture(autouse=True)
def posts(monkeypatch):
    """Sin red: cada POST al webhook se guarda aquí; status puede cambiarse por test."""
    sent = Posts()

    def post(url, timeout, json=None, data=None, files=None):
        body = json or (jsonlib.loads(data["payload_json"]) if data and "payload_json" in data else (data or {}))
        sent.append((url, body | ({"files": files} if files else {})))
        return httpx.Response(sent.status, json={"retry_after": 0, "id": str(len(sent)), "channel_id": "c1", "ok": True})

    for ch in CHANNELS:
        monkeypatch.setenv(f"DISCORD_WEBHOOK_{ch}", f"https://discord.test/{ch}")
    for var in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_PUBLIC_CHAT_ID", "TELEGRAM_PRIVATE_CHAT_ID", "WHOP_URL", "DISCORD_WEBHOOK_VIP_PRIVATE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(alerts, "VIP_MIN_EV", 9.0)
    monkeypatch.setattr(discord.httpx, "post", post)
    monkeypatch.setattr(discord.time, "sleep", lambda s: None)
    return sent


def _game(gid=1, sport="nba", league="nba"):
    return {"id": gid, "sport": sport, "league": league, "start_time": (NOW + timedelta(days=1)).isoformat(),
            "home": {"id": gid * 10 + 1, "name": "Boston Celtics", "short_name": "BOS"},
            "away": {"id": gid * 10 + 2, "name": "Miami Heat", "short_name": "MIA"}}


def _bet(ev, book="Bet365", price=2.0, n=5, gid=1, sport="nba", side="home", player=None):
    return {"game": _game(gid, sport, "nba" if sport == "nba" else "laliga"),
            "market": "player_threes" if player else "h2h", "player": player, "line": 2.5 if player else None,
            "side": side, "label": "Boston Celtics", "bookmaker": book, "price": price,
            "fair_price": price / (1 + ev), "ev": ev, "n_books": n}


def _arb(profit, books=("Bet365", "Winamax"), gid=1):
    return {"game": _game(gid), "market": "totals", "player": None, "line": 220.5, "profit": profit,
            "legs": [{"side": s, "label": lbl, "bookmaker": b, "price": 2.05, "stake_pct": 0.5}
                     for s, lbl, b in zip(("over", "under"), ("Más de 220.5", "Menos de 220.5"), books)]}


@pytest.fixture
def feed(monkeypatch):
    data = {"bets": [], "arbs": [], "picks": []}
    monkeypatch.setattr(alerts, "find_picks", lambda s: data["picks"])
    monkeypatch.setattr(alerts, "value_bets", lambda s, min_ev: [b for b in data["bets"] if b["ev"] >= min_ev])
    monkeypatch.setattr(alerts, "list_arbitrage", lambda s: data["arbs"])
    return data


def test_selection_thresholds(feed):
    feed["bets"] = [
        _bet(0.05, side="home"),                                   # value NBA
        _bet(0.06, book="Winamax", gid=2, sport="football"),       # value fútbol
        _bet(0.05, book="Pinnacle", side="away"),                  # casa sin licencia en España
        _bet(0.05, book="Winamax (FR)", side="draw"),              # nombre exacto: la francesa no cuenta
        _bet(0.049, side="draw"),                                  # por debajo del 5 %
        _bet(0.05, book="Betway", n=4),                            # pocas casas
        _bet(0.05, book="Bet365", price=10.5),                    # probabilidad ~10 %: muy poco probable
        _bet(0.05, book="Betway", price=2.66, gid=7),              # justa 2.53 → 39.5 %: no llega al 40 %
        _bet(0.05, book="Betway", price=2.55, gid=8),              # justa 2.43 → 41.2 %: sí
        _bet(0.30, book="Winamax", gid=3),                         # error de cuota (≥ 25 %): ya no sale
        _bet(0.25, book="Bet365", gid=4),                          # ni como value
        _bet(0.40, book="Bet365", gid=5, price=11),                # error pero probabilidad < 40 %
        _bet(0.40, book="Betway", gid=6, n=4),                     # error pero pocas casas
        _bet(0.30, book="Pinnacle", gid=9),                        # error en una casa no española: no sirve
        _bet(0.30, book="Winamax (FR)", gid=10),
    ]  # fmt: skip
    # surebets: solo desde el 25 % (las de los superaumentos), y con las dos patas en casas españolas
    feed["arbs"] = [_arb(0.25), _arb(0.30, ("Bet365", "Betfair Exchange"), 2), _arb(0.40, ("Matchbook", "Bet365"), 3),
                    _arb(0.20, gid=4), _arb(0.30, ("Bet365", "Winamax (FR)"), 5), _arb(0.30, ("Pinnacle", "Betway"), 6)]
    assert alerts.send_alerts(dry_run=True) == {
        "NBA_VALUE": ["value:1:h2h:None:None:home:Bet365", "value:8:h2h:None:None:home:Betway"],
        "FOOTBALL_VALUE": ["value:2:h2h:None:None:home:Winamax"],
        "SUREBETS": ["surebet:1:totals:None:220.5"],
    }


def test_dry_run_sends_and_stores_nothing(feed, posts, session):
    feed["bets"] = [_bet(0.05)]
    assert alerts.send_alerts(dry_run=True)
    assert posts == [] and session.scalars(select(AlertSent)).all() == []


def test_dedupe_and_failure(feed, posts, session):
    feed["bets"] = [_bet(0.05, player={"id": 7, "name": "Jayson Tatum"})]
    posts.status = 500
    assert alerts.send_alerts() == {"NBA_VALUE": []}
    assert session.scalars(select(AlertSent)).all() == []  # Discord falló: se reintenta la próxima vez

    posts.status = 204
    assert alerts.send_alerts() == {"NBA_VALUE": ["value:1:player_threes:7:2.5:home:Bet365"]}
    assert session.scalar(select(AlertSent.channel)) == "NBA_VALUE"
    n = len(posts)
    assert alerts.send_alerts() == {} and len(posts) == n


def test_sent_alerts_remember_when_to_delete_them(feed, posts, session):
    feed["bets"] = [_bet(0.05)]
    alerts.send_alerts()
    kickoff = int((NOW + timedelta(days=1)).timestamp())  # el partido de _bet es mañana
    assert f"msg:NBA_VALUE:1:{kickoff}" in set(session.scalars(select(AlertSent.key)))


def test_alerts_go_when_their_game_starts(session, monkeypatch):
    deleted = []
    monkeypatch.setattr(discord, "delete_message", lambda url, mid, **k: deleted.append(mid) or True)
    past, future = int((NOW - timedelta(hours=1)).timestamp()), int((NOW + timedelta(days=1)).timestamp())
    session.add_all([AlertSent(key=f"msg:NBA_VALUE:m1:{past}", channel="NBA_VALUE", sent_at=NOW),
                     AlertSent(key=f"msg:SUREBETS:m2:{future}", channel="SUREBETS", sent_at=NOW)])
    session.commit()
    assert alerts.clean_channels(NOW) == 1  # el del partido ya empezado; el de mañana se queda
    assert deleted == ["m1"] and list(session.scalars(select(AlertSent.key))) == [f"msg:SUREBETS:m2:{future}"]


def test_old_balance_messages_are_removed(monkeypatch):
    deleted = []

    class Reply:
        is_success = True

        @staticmethod
        def json():
            return [{"id": "1", "timestamp": (NOW - timedelta(days=5)).isoformat()},
                    {"id": "2", "timestamp": NOW.isoformat()}]

    monkeypatch.setenv("DISCORD_WEBHOOK_BALANCE", "https://discord.test/BALANCE")
    monkeypatch.setattr(discord, "channel_of", lambda url: "c9")
    monkeypatch.setattr(discord, "_bot", lambda *a, **k: Reply())
    monkeypatch.setattr(discord, "delete_message", lambda url, mid, **k: deleted.append(mid) or True)
    assert alerts._clean_old("BALANCE", NOW, alerts.BALANCE_DAYS) == ["1"] and deleted == ["1"]  # el panel de ahora se queda



def test_missing_webhook_skips_channel(feed, posts, monkeypatch):
    monkeypatch.delenv("DISCORD_WEBHOOK_NBA_VALUE")
    feed["bets"] = [_bet(0.05)]
    assert alerts.send_alerts() == {} and posts == []


def test_cap_sorted_and_more_line(feed, posts):
    feed["bets"] = [_bet(0.05 + i / 1000, gid=i) for i in range(13)]
    sent = alerts.send_alerts()["NBA_VALUE"]
    assert len(sent) == 10 and sent[0].startswith("value:12:")  # mayor EV primero
    # un mensaje por aviso, como en los canales de picks, con su tarjeta PNG
    assert len(posts) == 10
    assert all(url.endswith("NBA_VALUE?wait=true") and len(p["embeds"]) == 1 for url, p in posts)
    assert all(p["files"]["files[0]"][1][1:4] == b"PNG" for _, p in posts)
    assert posts[0][1]["embeds"][0]["image"] == {"url": "attachment://card0.png"}
    assert [p.get("content") for _, p in posts] == [None] * 9 + ["…y 3 más en la web"]


def test_card_counts_hits_for_the_bet_side():
    from bet321.notify import card

    games = [{"date": NOW.isoformat(), "home": i % 2 == 0, "opponent": {"short_name": "MIA"},
              "stats": {"pts": 10, "reb": 5, "ast": v}} for i, v in enumerate([3, 0, 1])]
    assert [card.stat_value(g["stats"], "pra") for g in games] == [18, 15, 16]
    assert card.hit(3, "over", 2.5) and card.hit(2, "under", 2.5) and not card.hit(3, "under", 2.5)
    png = card.render_value(_bet(0.05, side="over", player={"id": 1, "name": "Tyler Herro"}), games=games, stat="ast")
    assert png[1:4] == b"PNG"


def test_send_batches_and_retries_429(posts, monkeypatch):
    assert discord.send("https://discord.test/x", [{"title": str(i)} for i in range(23)], "fin") == 23
    assert [len(p["embeds"]) for _, p in posts] == [10, 10, 3]
    assert [p.get("content") for _, p in posts] == [None, None, "fin"]

    replies = iter([429, 204, 429, 429])
    monkeypatch.setattr(discord.httpx, "post",
                        lambda url, timeout, json=None: httpx.Response(next(replies), json={"retry_after": 0}))
    assert discord.send("https://discord.test/x", [{}] * 11) == 10  # el segundo mensaje da 429 dos veces


def test_embeds():
    value = discord.bet_embed(_bet(0.05, side="over", player={"id": 7, "name": "Jayson Tatum"}))
    assert value["color"] == 0x22C55E and value["title"] == "💎 Apuesta de valor · Jayson Tatum"
    assert value["url"] == "http://localhost:5173/?view=games&game=1"
    assert value["footer"]["text"] == "+18 · La ludopatía es un riesgo del juego · juegoseguro.es"
    assert value["description"].startswith("**+2,5 triples Jayson Tatum @ 2,00 (Bet365)**")
    assert "52,5%" in value["description"] and "Ventaja: **+5,0%**" in value["description"]
    ts = int((NOW + timedelta(days=1)).timestamp())
    assert {f["name"]: f["value"] for f in value["fields"]} == {
        "Partido": "Boston Celtics – Miami Heat · NBA", "Inicio": f"<t:{ts}:f> (<t:{ts}:R>)",
        "Mercado": "Triples de Jayson Tatum", "Selección": "Boston Celtics", "Casa": "Bet365",
        "Cuota": "2,00", "Cuota justa": "1,90", "Prob. casa": "50,0%", "Prob. consenso": "52,5%",
        "Ventaja (EV)": "+5,0%", "Casas": "5"}  # fmt: skip

    error = discord.bet_embed(_bet(0.3), error=True)
    assert error["color"] == 0xEF4444 and "error palpable" in error["description"]
    assert error["title"] == "🚨 Posible error de cuota · Boston Celtics – Miami Heat"

    sure = discord.surebet_embed(_arb(0.025))
    assert sure["color"] == 0x3B82F6 and sure["title"] == "Surebet +2.50%"
    assert sure["footer"] == discord.FOOTER
    fields = {f["name"]: f["value"] for f in sure["fields"]}
    assert fields["Mercado"] == "Más/menos"
    assert fields["Más de 220.5"] == "Bet365 @ 2.05\nApostar 50.00 €"
    assert fields["Retorno garantizado (100 €)"] == "102.50 €"


@pytest.fixture
def real_odds(session):
    """Bet365 paga 2.20 al local y las demás 2.00/2.00: valor (~7.8 %) y surebet con Winamax (~4.8 %), salvo en el
    empezado. Las internacionales solo entran en la cuota justa."""
    bos = Team(sport="nba", league="nba", name="Boston Celtics", short_name="BOS")
    mia = Team(sport="nba", league="nba", name="Miami Heat", short_name="MIA")
    session.add_all([bos, mia])
    session.flush()
    games = [Game(sport="nba", league="nba", start_time=NOW + delta, home_team_id=bos.id, away_team_id=mia.id,
                  status="scheduled") for delta in (timedelta(days=1), timedelta(hours=-1))]
    session.add_all(games)
    session.flush()
    books = {"Bet365": (2.20, 1.80), **{b: (2.00, 2.00) for b in ("Winamax", "Pinnacle", "Unibet (NL)", "1xBet")}}
    session.add_all(Odds(game_id=g.id, market="h2h", side=side, bookmaker=book, price=price, fetched_at=NOW)
                    for g in games for book, prices in books.items() for side, price in zip(("home", "away"), prices))
    session.commit()
    return games[0].id


def test_real_feed_and_started_games_excluded(real_odds):
    assert alerts.send_alerts(dry_run=True) == {
        "NBA_VALUE": [f"value:{real_odds}:h2h:None:None:home:Bet365"],
    }  # la surebet del 4,8 % ya no llega al 25 %



def test_no_news_channels(feed, session):
    # el usuario: las noticias y bajas no se publican, solo las usan los picks
    assert not {"NBA_NEWS", "FOOTBALL_NEWS"} & set(alerts.candidates(session))


def _picks(n, start=1):
    """Picks de prueba con su partido creado en la base de datos (pick_log tiene clave ajena a games)."""
    from tests.test_card import _pick

    out = []
    with SessionLocal() as s:
        if s.get(Team, 1) is None:
            s.add_all([Team(id=1, sport="nba", league="nba", name="New Orleans Pelicans", short_name="NOP"),
                       Team(id=2, sport="nba", league="nba", name="Portland Trail Blazers", short_name="POR")])
            s.flush()
        for i in range(start, start + n):
            s.add(Game(id=i, sport="nba", league="nba", start_time=NOW + timedelta(hours=10), home_team_id=1,
                       away_team_id=2, status="scheduled"))
            s.add(Player(id=i, name=f"Jugador {i}", team_id=1))
        s.commit()
    for i in range(start, start + n):
        p = _pick()
        p["game"] = {**p["game"], "id": i, "sport": "nba", "start_time": (NOW + timedelta(hours=10)).isoformat()}
        p["player"] = {**p["player"], "id": i}
        p["edge"] = 0.1 + i / 100
        p["bet_side"], p["bet_line"] = "over", 8.5
        p["alternatives"] = [{"bookmaker": "Bet365", "price": 1.87}]
        out.append(p)
    return out


def test_football_picks_are_not_published_anywhere(feed, session):
    feed["picks"] = _picks(2)
    feed["picks"][1]["game"]["sport"] = "football"
    assert [(channel, len(rows)) for channel, rows in alerts.candidates(session).items()] == [("PICKS_NBA", 1)]


def test_picks_go_to_their_channel_with_card_stake_and_daily_limit(feed, posts, session, monkeypatch):
    monkeypatch.setattr(alerts, "UNITS_PER_DAY", 10.0)  # la mecánica del tope, con el de antes
    monkeypatch.setattr(alerts, "STRONG_UNITS_PER_DAY", 10.0)
    monkeypatch.setattr(tracking, "CAP_UNITS", tracking.MAX_UNITS)  # aquí se prueba el tope diario, no el de 1,5 u
    monkeypatch.setattr(tracking, "FLAT_UNITS", None)  # ni el stake fijo
    monkeypatch.setattr(alerts, "STRONG_EV", 9.0)  # sin picks "muy buenos": tope de 10 u = 5 picks de 2 u
    feed["picks"] = _picks(7)
    sent = alerts.send_alerts()["PICKS_NBA"]
    assert len(sent) == 5 and sent[0] == "pick:7:7"  # mayor ventaja primero
    # foro: cada pick es una publicación (con título) y dentro van sus detalles
    threads = [(u, pl) for u, pl in posts if "thread_name" in pl]
    assert len(threads) == 5 and len(posts) == 10 and all("thread_id=" in u for u, pl in posts if "thread_name" not in pl)
    url, payload = threads[0]
    assert url.endswith("PICKS_NBA?wait=true") and len(payload["embeds"]) == 1
    assert payload["thread_name"].startswith("+8,5 puntos Derik Queen · 1,92 Winamax")
    assert payload["files"]["files[0]"][1][1:4] == b"PNG"
    embed = payload["embeds"][0]
    assert "10 de sus últimos 10 partidos" in embed["description"]
    fields = {f["name"]: f["value"] for f in embed["fields"]}
    # Kelly 1/4 con la prob. encogida al mercado da 2,5 u; juega back-to-back: 2 u
    assert fields["Stake recomendado"] == "**2 u**" and fields["También en"] == "1.87 en Bet365"  # solo unidades
    assert embed["description"].startswith("**+8,5 puntos Derik Queen @ 1,92 (Winamax) · 2 u**")  # para copiar
    logs = session.scalars(select(PickLog)).all()
    assert len(logs) == 5 and logs[0].units == 2.0 and logs[0].side == "over"  # los euros, al marcar cada uno
    assert (logs[0].channel_id, logs[0].message_id) == ("c1", "1") and not logs[0].placed
    assert "Reacciona con" in {f["name"]: f["value"] for f in embed["fields"]}["¿La apuestas?"]
    feed["picks"] = _picks(3, start=10)  # mismo día: ya se mandaron 5
    assert "PICKS_NBA" not in alerts.send_alerts()


def test_matchday_counts_the_nba_small_hours_as_the_night_before():
    from datetime import date

    assert alerts.matchday("2026-11-30T02:30:00+00:00") == date(2026, 11, 29)  # 3:30 en Madrid: noche del 29
    assert alerts.matchday("2026-11-29T19:00:00+00:00") == date(2026, 11, 29)  # 20:00 del 29
    assert alerts.matchday("2026-11-30T17:00:00+00:00") == date(2026, 11, 30)  # 18:00 del 30


def test_picks_cap_is_per_matchday_not_per_calendar_day(feed, posts, session, monkeypatch):
    monkeypatch.setattr(alerts, "UNITS_PER_DAY", 10.0)  # la mecánica del tope, con el de antes
    monkeypatch.setattr(alerts, "STRONG_UNITS_PER_DAY", 10.0)
    monkeypatch.setattr(tracking, "CAP_UNITS", tracking.MAX_UNITS)  # aquí se prueba el tope diario, no el de 1,5 u
    monkeypatch.setattr(tracking, "FLAT_UNITS", None)  # ni el stake fijo
    monkeypatch.setattr(alerts, "STRONG_EV", 9.0)
    feed["picks"] = _picks(5)
    assert len(alerts.send_alerts()["PICKS_NBA"]) == 5
    feed["picks"] = _picks(3, start=10)  # mismos partidos de esta noche (aunque sea otro día del calendario): no
    assert "PICKS_NBA" not in alerts.send_alerts()
    later = _picks(2, start=20)
    for p in later:  # partidos de la noche siguiente: hay hueco
        p["game"] = {**p["game"], "start_time": (NOW + timedelta(days=1, hours=10)).isoformat()}
    with SessionLocal() as s:
        for p in later:
            s.get(Game, p["game"]["id"]).start_time = NOW + timedelta(days=1, hours=10)
        s.commit()
    feed["picks"] = later
    assert len(alerts.send_alerts()["PICKS_NBA"]) == 2


def test_forum_title_keeps_dots_in_names():
    pick = {"game": {}, "player": {"name": "Kelly Oubre Jr."}, "market": "player_points", "side": "over", "line": 13.5,
            "price": 2.6, "bookmaker": "LeoVegas", "units": 1.5}
    assert discord.pick_title(pick) == "+13,5 puntos Kelly Oubre Jr. · 2,60 LeoVegas · 1,5 u"


def test_oddspapi_picks_are_confirmed_once_before_sending(feed, posts, session, monkeypatch):
    from bet321.collectors import oddspapi

    synced = []
    monkeypatch.setenv("ODDSPAPI_KEY", "test")
    monkeypatch.setattr(oddspapi, "account", lambda: (0, 250))
    monkeypatch.setattr(oddspapi, "budget_ok", lambda *a: True)  # el ritmo del mes depende de la fecha: test aparte
    monkeypatch.setattr(oddspapi, "sync_book", lambda slug: synced.append(slug) or {})
    found = {"PICKS_NBA": [("pick:1:1", 0.1, {"bookmaker": "Winamax"}), ("pick:1:2", 0.1, {"bookmaker": "Winamax"})]}
    assert alerts._confirm(session, found, set()) is False and synced == []  # Winamax: cada 15 min, no hace falta
    found = {"PICKS_NBA": [(k, e, {"bookmaker": "Bet365"}) for k, e, _ in found["PICKS_NBA"]]}
    assert alerts._confirm(session, found, set()) is True and synced == ["bet365.es"]  # una petición para los dos
    seen = set(session.scalars(select(AlertSent.key)))
    assert alerts._confirm(session, found, seen) is False and synced == ["bet365.es"]  # cada pick, una sola vez
    assert posts == []  # confirmar no manda nada


def test_bet365_moved_on_moviodds_is_not_sent(feed, posts, session, monkeypatch):
    # bet365.es se bajó hace 1 h; MoviOdds dice que Bet365 movió el ganador y el prop de Tatum después: no salen
    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=NOW.replace(tzinfo=None), home_team_id=1, away_team_id=2, status="scheduled"))
    session.flush()
    session.add(Odds(game_id=1, market="h2h", side="home", bookmaker="Bet365", price=2.0,
                     fetched_at=(NOW - timedelta(hours=1)).replace(tzinfo=None)))
    session.commit()
    feed["bets"] = [_bet(0.05), _bet(0.05, player={"id": 7, "name": "Jayson Tatum"}), _bet(0.05, book="Winamax", gid=2)]
    ts = lambda h: (NOW - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")
    quotes = [{"group_name": "Game", "line": "To Win", "ts": ts(0.5)}, {"group_name": "Threes Made", "line": "Jayson Tatum", "ts": ts(0.2)}]
    match = {"home": "BOS Celtics", "away": "MIA Heat", "kickoff_utc": ts(-24), "quotes": quotes}
    monkeypatch.setattr(alerts.moviodds, "snapshot", lambda: [match])
    monkeypatch.setattr(alerts, "_confirm", lambda *a, **k: False)
    assert alerts.send_alerts() == {"NBA_VALUE": ["value:2:h2h:None:None:home:Winamax"]}  # los dos de Bet365, movidos

    quotes[0]["ts"] = ts(2)  # el ganador no se ha movido desde nuestra descarga: ya sale; el prop de Tatum, no
    assert alerts.send_alerts() == {"NBA_VALUE": ["value:1:h2h:None:None:home:Bet365"]}


def test_books_report_down_and_back(session, posts, monkeypatch):
    monkeypatch.setenv("DISCORD_WEBHOOK_STATUS", "https://discord.test/STATUS")
    monkeypatch.setattr(alerts, "WATCHED_BOOKS", {b: ("nba",) for b in ("Winamax", "LeoVegas", "Paf", "Kirolbet")})
    now = datetime(2026, 12, 17, 18, tzinfo=UTC)
    bos, mia = Team(sport="nba", league="nba", name="Boston Celtics", short_name="BOS"), Team(sport="nba", league="nba", name="Miami Heat", short_name="MIA")
    session.add_all([bos, mia])
    session.flush()
    g = Game(sport="nba", league="nba", start_time=now + timedelta(hours=5), home_team_id=bos.id, away_team_id=mia.id, status="scheduled")
    session.add(g)
    session.flush()
    session.add_all([Odds(game_id=g.id, market="h2h", side="home", bookmaker="LeoVegas", price=2.0, fetched_at=now),
                     Odds(game_id=g.id, market="h2h", side="home", bookmaker="Paf", price=2.0, fetched_at=now),
                     Odds(game_id=g.id, market="h2h", side="home", bookmaker="Kirolbet", price=2.0, fetched_at=now),
                     Odds(game_id=g.id, market="h2h", side="home", bookmaker="Winamax", price=2.0, fetched_at=now - timedelta(hours=4))])
    session.commit()
    alerts.books_report(now)
    alerts.books_report(now)  # una sola vez mientras siga caída
    titles = [b["embeds"][0]["title"] for _, b in posts]
    assert titles == ["🚨 Winamax lleva más de 3 h sin cuotas"]
    session.add(Odds(game_id=g.id, market="h2h", side="away", bookmaker="Winamax", price=2.0, fetched_at=now))
    session.commit()
    alerts.books_report(now)
    assert posts[-1][1]["embeds"][0]["title"] == "✅ Winamax vuelve a dar cuotas"
    assert not session.scalars(select(AlertSent).where(AlertSent.key == "books:down:Winamax")).all()


def test_store_skips_keys_already_there():
    """Dos VIP el mismo día: el segundo repite "vip:nba:<día>" y aun así queda apuntado (17/12)."""
    with SessionLocal() as s:
        alerts._store(s, "VIP_PRIVATE", ["pick:1:1", "vip:nba:2026-12-17"])
        alerts._store(s, "VIP_PRIVATE", ["pick:1:2", "vip:nba:2026-12-17", "pick:1:2"])
        keys = set(s.scalars(select(AlertSent.key)))
    assert {"pick:1:1", "pick:1:2", "vip:nba:2026-12-17"} <= keys

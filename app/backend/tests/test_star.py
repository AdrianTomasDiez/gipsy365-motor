import itertools
from datetime import UTC, datetime

from bet321.notify import alerts


def _pick(edge, start="2026-12-02T01:00:00+00:00", sport="nba"):
    return {"edge": edge, "game": {"start_time": start, "sport": sport}}


def test_star_is_the_best_pick_of_each_matchday_once(session, monkeypatch):
    posts, deleted = [], []
    monkeypatch.setenv("DISCORD_WEBHOOK_STAR_NBA", "https://discord.test/star-nba")
    monkeypatch.setenv("DISCORD_WEBHOOK_STAR_FOOTBALL", "https://discord.test/star-futbol")
    monkeypatch.setattr(alerts.discord, "pick_embed", lambda p: {"title": "x"})
    monkeypatch.setattr(alerts.discord, "bet_text", lambda p: f"edge {p['edge']}")
    monkeypatch.setattr(alerts, "_image", lambda *a: None)
    monkeypatch.setattr(alerts.discord, "delete_message", lambda url, mid, **k: deleted.append(mid) or True)
    monkeypatch.setattr(alerts.discord, "send_one", lambda url, embed, image=None: posts.append(embed["title"]) or ("c", f"m{len(posts)}"))
    alerts._post_star(session, [("PICKS_NBA", _pick(0.10)), ("PICKS_NBA", _pick(0.21)),
                                ("PICKS_FOOTBALL", _pick(0.15, sport="football"))])
    assert sorted(posts) == ["⭐ PICK ESTRELLA · edge 0.15", "⭐ PICK ESTRELLA · edge 0.21"]  # una por deporte
    alerts._post_star(session, [("PICKS_NBA", _pick(0.30))])  # misma jornada: ya hay estrella
    assert len(posts) == 2 and deleted == []
    # jornada siguiente: la estrella nueva sustituye a la de anoche en el canal (ya se jugó)
    alerts._post_star(session, [("PICKS_NBA", _pick(0.40, start="2026-12-03T01:00:00+00:00"))])
    assert posts[-1] == "⭐ PICK ESTRELLA · edge 0.4" and deleted == ["m1"]


def test_star_is_chosen_without_a_star_channel(session, monkeypatch):
    # 13/12/2026: los canales de estrella se borraron; la ⭐ se sigue eligiendo sin publicarla
    monkeypatch.delenv("DISCORD_WEBHOOK_STAR_NBA", raising=False)
    monkeypatch.setattr(alerts.discord, "send_one", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no publica")))
    alerts._post_star(session, [("PICKS_NBA", _pick(0.10)), ("PICKS_NBA", {**_pick(0.21), "log_id": 7})])
    keys = set(session.scalars(alerts.select(alerts.AlertSent.key)))
    assert "star:nba:2026-12-01" in keys and "star-of:7:nba:2026-12-01:0" in keys


def _tweet_mocks(monkeypatch, sent):
    ids = itertools.count(1)
    monkeypatch.setenv("DISCORD_WEBHOOK_TWEETS_NBA", "https://discord.test/tweets-nba")
    monkeypatch.setenv("DISCORD_WEBHOOK_TWEETS_FOOTBALL", "https://discord.test/tweets-futbol")
    monkeypatch.setattr(alerts.discord, "send_tweet",
                        lambda url, content, images: sent.append((content, [n for n, _ in images], url)) or f"m{next(ids)}")
    monkeypatch.setattr(alerts, "_image", lambda *a: b"PNG")
    monkeypatch.setattr(alerts.images, "for_pick", lambda s, p: {"photo": None, "home_logo": None, "away_logo": None})
    monkeypatch.setattr(alerts.card, "render_pick_list", lambda title, rows: b"LIST")


def _tweet_pick(i, name="J", start="2026-12-02T01:00:00+00:00", sport="nba", log_id=None):
    return {**_pick(0.1 + i / 100), "game": {"start_time": start, "sport": sport}, "player": {"name": f"{name}{i}"},
            "side": "over", "line": 10.5, "market": "player_points", "price": 1.9, "bookmaker": "Winamax", "units": 1.0,
            "log_id": log_id}


def test_tweets_fill_280_characters_and_skip_the_summary_of_one_pick(session, monkeypatch):
    sent = []
    _tweet_mocks(monkeypatch, sent)
    monkeypatch.setattr(alerts.discord, "get_tweet", lambda url, mid: None)  # ya tuiteados: no se junta nada
    picks = [("PICKS_NBA", _tweet_pick(i, name="Giannis Antetokounmpo")) for i in range(7)]
    alerts.post_tweets(session, picks)
    # sin "(1/2)": el título es el deporte y el día del partido (2:00), no la jornada
    assert sent[0][0].startswith("```\n🚨 PICKS NBA (02/12) 🚨 👇\n\n🎯")
    assert all(alerts.discord.tweet_len(c.strip("`\n")) <= 280 for c, *_ in sent) and len(sent) == 2
    assert sum(c.count("🎯") for c, *_ in sent) == 7 and sent[0][1][0] == "resumen.png"
    assert {u for *_, u in sent} == {"https://discord.test/tweets-nba"}  # cada deporte, a su canal
    sent.clear()
    alerts.post_tweets(session, [("PICKS_FOOTBALL", _tweet_pick(0, sport="football"))])
    assert len(sent) == 1 and sent[0][2] == "https://discord.test/tweets-futbol"
    assert sent[0][1] == ["pickNone.png"] or "resumen.png" not in sent[0][1]  # un pick: sin resumen
    sent.clear()
    alerts.post_tweets(session, [picks[0], ("PICKS_NBA", _tweet_pick(1, start="2026-12-02T23:30:00+00:00"))])
    assert "🚨 PICKS NBA (02/12–03/12) 🚨" in sent[0][0]  # si mezcla días, los dos


def test_new_picks_join_the_open_tweet_until_it_is_full(session, monkeypatch):
    from bet321.models import Game, PickLog, Team

    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=datetime(2026, 12, 2, 1, tzinfo=UTC), home_team_id=1,
                     away_team_id=2, status="scheduled"))
    logs = [PickLog(key=f"k{i}", sent_at=datetime.now(UTC), game_id=1, sport="nba", market="player_points", side="over",
                    title="t", bet=f"+10,5 puntos J{i}", bookmaker="Winamax", price=1.9, prob=0.6, units=1.0, stake=0.0)
            for i in range(9)]
    session.add_all(logs)
    session.commit()
    sent, deleted, messages = [], [], {}
    _tweet_mocks(monkeypatch, sent)

    def send(url, content, images):
        sent.append((content, [n for n, _ in images], url))
        mid = f"m{len(sent)}"
        messages[mid] = {"content": content, "attachments": [{"filename": n, "url": n} for n, _ in images]}
        return mid

    monkeypatch.setattr(alerts.discord, "send_tweet", send)
    monkeypatch.setattr(alerts.discord, "get_tweet", lambda url, mid: messages.get(mid))
    monkeypatch.setattr(alerts.discord, "download", lambda url: b"OLD")
    monkeypatch.setattr(alerts.discord, "delete_tweet", lambda url, mid: deleted.append(mid) or messages.pop(mid, 0) or True)
    alerts.post_tweets(session, [("PICKS_NBA", _tweet_pick(0, name="Shai Gilgeous-Alexander", log_id=logs[0].id))])
    assert sent[-1][1] == [f"pick{logs[0].id}.png"]  # uno solo: sin resumen
    alerts.post_tweets(session, [("PICKS_NBA", _tweet_pick(1, name="Shai Gilgeous-Alexander", log_id=logs[1].id))])
    # se rehace con los dos (resumen incluido) y el de antes sale del canal
    assert sent[-1][0].count("🎯") == 2 and sent[-1][1][0] == "resumen.png" and deleted == ["m1"]
    for i in range(2, 9):
        alerts.post_tweets(session, [("PICKS_NBA", _tweet_pick(i, name="Shai Gilgeous-Alexander", log_id=logs[i].id))])
    live = [m["content"] for m in messages.values()]
    assert len(live) == 3 and sum(c.count("🎯") for c in live) == 9  # lleno (con sitio para los hashtags): el resto, en otro
    assert all(alerts.discord.tweet_len(c.strip("`\n")) <= 280 for c in live)
    messages.clear()  # "Ya tuiteado": el siguiente pick empieza mensaje nuevo
    n = len(deleted)
    alerts.post_tweets(session, [("PICKS_NBA", _tweet_pick(0, name="Shai Gilgeous-Alexander", log_id=logs[0].id))])
    assert sent[-1][0].count("🎯") == 1 and len(deleted) == n


def test_nba_picks_do_not_pile_up_when_buffer_tweets(session, monkeypatch):
    sent = []
    monkeypatch.setenv("BUFFER_API_KEY", "clave")
    monkeypatch.setattr(alerts, "_webhook", lambda name: name)
    monkeypatch.setattr(alerts, "_image", lambda *a: None)
    monkeypatch.setattr(alerts.discord, "send_tweet", lambda url, *a: sent.append(url))
    alerts.post_tweets(session, [("c", _tweet_pick(1)), ("c", _tweet_pick(2, sport="football"))])
    assert sent == ["TWEETS_FOOTBALL"]


def test_tweet_is_deleted_when_all_its_picks_are_settled(session, monkeypatch):
    from bet321.models import AlertSent, Game, PickLog, Team

    session.add_all([Team(id=1, sport="nba", league="nba", name="A", short_name="A"),
                     Team(id=2, sport="nba", league="nba", name="B", short_name="B")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=datetime.now(UTC), home_team_id=1, away_team_id=2, status="final"))
    monkeypatch.setenv("DISCORD_WEBHOOK_TWEETS_NBA", "https://discord.test/tweets-nba")
    deleted = []
    monkeypatch.setattr(alerts.discord, "delete_tweet", lambda url, mid: deleted.append(mid) or True)
    logs = [PickLog(key=f"k{i}", sent_at=datetime.now(UTC), game_id=1, sport="nba", market="h2h", side="home", title="t",
                    bookmaker="b", price=2.0, prob=0.5, units=1.0, stake=0.0) for i in range(2)]
    session.add_all(logs)
    session.flush()
    session.add(AlertSent(key=f"tweet:nba:m1:{logs[0].id},{logs[1].id}", channel="TWEETS_NBA", sent_at=datetime.now(UTC)))
    logs[0].result = "win"
    session.commit()
    assert alerts.clean_tweets() == 0  # aún queda uno por jugar
    logs[1].result = "loss"
    session.commit()
    assert alerts.clean_tweets() == 1 and deleted == ["m1"]
    assert alerts.clean_tweets() == 0  # una sola vez


def test_tweets_go_with_the_tweeted_button_and_are_deleted_by_the_bot(monkeypatch):
    from bet321.notify import discord

    calls = []

    class R:
        def __init__(self, code):
            self.status_code, self.is_success = code, code < 300

        def json(self):
            return {"id": "55"}

    monkeypatch.setattr(discord, "channel_of", lambda url: "c9")
    monkeypatch.setattr(discord, "quiet", lambda: False)
    monkeypatch.setattr(discord, "_bot", lambda method, path, body=None, files=None: calls.append((method, path, body, files)) or R(200))
    assert discord.send_tweet("https://hook", "texto", [("a.png", b"png")]) == "55"
    method, path, body, files = calls[0]
    assert (method, path) == ("POST", "/channels/c9/messages") and "files[0]" in files
    assert body["components"][0]["components"][0]["custom_id"] == "tweeted" and "flags" not in body
    discord.send_tweet("https://hook", "texto", [], [("Buscar", "Dillon Brooks")] * 6)  # respuestas: con botones para buscar a quién responder
    rows = calls[1][2]["components"]
    assert rows[0]["components"][1]["url"] == "https://x.com/search?q=Dillon+Brooks&f=live" and [len(r["components"]) for r in rows] == [5, 2]
    monkeypatch.setattr(discord, "_bot", lambda *a, **k: R(403))  # uno de antes, del webhook: el bot no puede
    monkeypatch.setattr(discord, "delete_message", lambda url, mid: mid == "old")
    assert discord.delete_tweet("https://hook", "old") is True


def test_star_is_deleted_when_its_pick_is_withdrawn(session, monkeypatch):
    deleted = []
    monkeypatch.setenv("DISCORD_WEBHOOK_STAR_NBA", "https://discord.test/star-nba")
    monkeypatch.setattr(alerts.discord, "pick_embed", lambda p: {"title": "x"})
    monkeypatch.setattr(alerts.discord, "bet_text", lambda p: "x")
    monkeypatch.setattr(alerts, "_image", lambda *a: None)
    monkeypatch.setattr(alerts.discord, "delete_message", lambda url, mid, **k: deleted.append(mid) or True)
    monkeypatch.setattr(alerts.discord, "send_one", lambda url, embed, image=None: ("c", "m1"))
    alerts._post_star(session, [("PICKS_NBA", _pick(0.2) | {"log_id": 7})])
    alerts._drop_star(session, type("L", (), {"id": 8})())  # otro pick: la estrella sigue
    assert deleted == []
    alerts._drop_star(session, type("L", (), {"id": 7})())
    assert deleted == ["m1"]
    keys = set(session.scalars(alerts.select(alerts.AlertSent.key)))
    assert not any(k.startswith("star") for k in keys)  # la jornada puede tener otra estrella

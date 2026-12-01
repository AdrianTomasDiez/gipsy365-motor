from bet321.notify import alerts


def _pick(edge, start="2026-12-02T01:00:00+00:00", sport="nba"):
    return {"edge": edge, "game": {"start_time": start, "sport": sport}}


def test_star_is_the_best_pick_of_each_matchday_once(session, monkeypatch):
    posts = []
    monkeypatch.setenv("DISCORD_WEBHOOK_STAR_NBA", "https://discord.test/star-nba")
    monkeypatch.setenv("DISCORD_WEBHOOK_STAR_FOOTBALL", "https://discord.test/star-futbol")
    monkeypatch.setattr(alerts.discord, "pick_embed", lambda p: {"title": "x"})
    monkeypatch.setattr(alerts.discord, "bet_text", lambda p: f"edge {p['edge']}")
    monkeypatch.setattr(alerts, "_image", lambda *a: None)
    monkeypatch.setattr(alerts.discord, "send_one", lambda url, embed, image=None: posts.append(embed["title"]) or ("c", "m"))
    alerts._post_star(session, [("PICKS_NBA", _pick(0.10)), ("PICKS_NBA", _pick(0.21)),
                                ("PICKS_FOOTBALL", _pick(0.15, sport="football"))])
    assert sorted(posts) == ["⭐ PICK ESTRELLA · edge 0.15", "⭐ PICK ESTRELLA · edge 0.21"]  # una por deporte
    alerts._post_star(session, [("PICKS_NBA", _pick(0.30))])  # misma jornada: ya hay estrella
    assert len(posts) == 2


def test_tweets_channel_gets_summary_and_threads_of_five(session, monkeypatch):
    sent = []
    monkeypatch.setenv("DISCORD_WEBHOOK_TWEETS_NBA", "https://discord.test/tweets-nba")
    monkeypatch.setenv("DISCORD_WEBHOOK_TWEETS_FOOTBALL", "https://discord.test/tweets-futbol")
    monkeypatch.setattr(alerts.discord, "send_files", lambda url, content, images: sent.append((content, len(images), url)) or True)
    monkeypatch.setattr(alerts, "_image", lambda *a: b"PNG")
    monkeypatch.setattr(alerts.images, "for_pick", lambda s, p: {"photo": None, "home_logo": None, "away_logo": None})
    monkeypatch.setattr(alerts.card, "render_pick_list", lambda title, rows: b"LIST")
    picks = [("PICKS_NBA", {**_pick(0.1 + i / 100), "game": {"start_time": "2026-12-02T01:00:00+00:00", "sport": "nba"},
                            "player": {"name": f"J{i}"}, "side": "over", "line": 10.5, "market": "player_points",
                            "price": 1.9, "bookmaker": "Winamax", "units": 1.0}) for i in range(7)]
    alerts.post_tweets(session, picks)
    # un mensaje por tweet: su resumen (de sus 5 picks) y sus tarjetas
    assert len(sent) == 2 and sent[0][0].startswith("```\n🚨 PICKS NBA (02/12) 🚨 (1/2) 👇")
    assert sent[0][1] == 1 + 5 and sent[1][1] == 1 + 2
    assert {u for *_, u in sent} == {"https://discord.test/tweets-nba"}  # cada deporte, a su canal
    sent.clear()
    alerts.post_tweets(session, [("PICKS_FOOTBALL", picks[0][1] | {"game": picks[0][1]["game"] | {"sport": "football"}})])
    assert len(sent) == 1 and sent[0][2] == "https://discord.test/tweets-futbol"

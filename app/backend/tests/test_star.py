from bet321.notify import alerts


def _pick(edge, start="2026-12-02T01:00:00+00:00"):
    return {"edge": edge, "game": {"start_time": start}}


def test_star_is_the_best_pick_of_each_matchday_once(session, monkeypatch):
    posts = []
    monkeypatch.setenv("DISCORD_WEBHOOK_STAR", "https://discord.test/star")
    monkeypatch.setattr(alerts.discord, "pick_embed", lambda p: {"title": "x"})
    monkeypatch.setattr(alerts.discord, "bet_text", lambda p: f"edge {p['edge']}")
    monkeypatch.setattr(alerts, "_image", lambda *a: None)
    monkeypatch.setattr(alerts.discord, "send_one", lambda url, embed, image=None: posts.append(embed["title"]) or ("c", "m"))
    alerts._post_star(session, [("PICKS_NBA", _pick(0.10)), ("PICKS_NBA", _pick(0.21)), ("PICKS_FOOTBALL", _pick(0.15))])
    assert posts == ["⭐ PICK ESTRELLA · edge 0.21"]
    alerts._post_star(session, [("PICKS_NBA", _pick(0.30))])  # misma jornada: ya hay estrella
    assert len(posts) == 1

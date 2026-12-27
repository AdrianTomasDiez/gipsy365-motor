import io

from PIL import Image

from bet321.notify.card import (
    hit_count,
    render_calendar,
    render_pick,
    render_summary,
    render_value,
)


def _games(n: int, stats: dict) -> list[dict]:
    return [{"date": f"2026-11-{28 - i:02d}T02:00:00+00:00", "home": i % 2 == 0,
             "opponent": {"short_name": f"Rival{i}"}, "stats": {k: v + i % 4 for k, v in stats.items()}}
            for i in range(n)]  # fmt: skip


def _pick(**over) -> dict:
    team = lambda i, name: {"id": i, "name": name, "short_name": name[:3].upper()}
    pick = {
        "game": {"id": 1, "sport": "nba", "league": "nba", "start_time": "2026-11-30T01:00:00+00:00",
                 "home": team(1, "New Orleans Pelicans"), "away": team(2, "Portland Trail Blazers")},
        "market": "player_points", "player": {"id": 1, "name": "Derik Queen"}, "line": 8.5, "side": "over",
        "bet_side": "over", "bet_line": 8.5,
        "label": "Más de 8.5", "bookmaker": "Winamax", "price": 1.92, "implied": 0.52, "prob": 0.79, "edge": 0.27,
        "rates": [["L5", 5, 5], ["L10", 10, 10], ["L20", 17, 20], ["H2H", 2, 3], ["Temporada", 15, 18]],
        "average": 12.3, "median": 11.0, "stat": "pts", "units": 1.5,
        "opponent": {"name": "Portland Trail Blazers", "rank": 7, "of": 30, "allowed": 26.1},
        "insights": ["Ha superado 8,5 puntos en 10 de sus últimos 10 partidos (11,9 de media). " * 3],
        "pros": ["Ha superado 8,5 puntos en 10 de sus últimos 10 partidos (11,9 de media). " * 2,
                 "Portland es el 7.º equipo que más puntos concede.", "Tercero que no se pinta."],
        "cons": ["Juega el segundo de dos días seguidos (back-to-back)."],
        "games": _games(12, {"pts": 9}),
    }  # fmt: skip
    return pick | over


def _png(data: bytes) -> Image.Image:
    img = Image.open(io.BytesIO(data))
    assert img.format == "PNG"
    return img


def test_render_pick_player():
    rates = [["L5", 5, 5], ["L10", 10, 10], ["L20", 17, 20], ["H2H", 2, 3], ["Temporada", 15, 18], ["Sin Edey", 4, 6]]
    assert _png(render_pick(_pick(rates=rates))).size == (1200, 675)


def test_render_pick_team():
    pick = _pick(player=None, market="spreads", title="New Orleans Pelicans – Portland Trail Blazers",
                 chart_team="Portland Trail Blazers", bet_side="away", bet_line=-4.5, side="over", line=-4.5,
                 stat="v", opponent=None, bookmaker="Casa Desconocida", games=_games(10, {"v": -3}))
    assert _png(render_pick(pick)).size == (1200, 675)


def test_render_pick_minimal():
    pick = _pick(rates=[["L5", 1, 5], ["H2H", 0, 0]], opponent=None, insights=[], market="player_cards",
                 stat="cards", line=0.5, bet_line=0.5, label="Más de 0.5", games=_games(12, {"yellow": 0, "red": 0}))
    pick["game"] = pick["game"] | {"league": "ucl", "sport": "football"}
    for key in ("units", "pros", "cons"):
        del pick[key]
    assert _png(render_pick(pick)).size == (1200, 675)


def _bet(**over) -> dict:
    bet = {
        "game": {"id": 1, "sport": "nba", "league": "nba", "start_time": "2026-11-30T01:00:00+00:00",
                 "home": {"id": 1, "name": "New Orleans Pelicans", "short_name": "NOP"},
                 "away": {"id": 2, "name": "Portland Trail Blazers", "short_name": "POR"}},
        "market": "player_threes", "player": {"id": 1, "name": "Derik Queen"}, "line": 2.5, "side": "over",
        "label": "Más de 2.5", "bookmaker": "Bet365", "price": 2.05, "fair_price": 1.90, "ev": 0.078,
        "n_books": 6,
    }  # fmt: skip
    return bet | over


def test_render_value_player():
    assert _png(render_value(_bet(), games=_games(12, {"fg3m": 3}), stat="fg3m")).size == (1200, 675)


def test_render_value_team():
    bet = _bet(player=None, market="h2h", line=None, side="home", label="New Orleans Pelicans")
    assert _png(render_value(bet)).size == (1200, 675)


def test_render_calendar():
    img = _png(render_calendar(2026, 12, {1: 1.8, 3: -1, 4: 0, 15: 2.45}, 3.25, "Historial Gipsy365"))
    assert img.size == (800, 700)


def test_render_summary_for_x():
    rows = [("win", "−23,5 PRA Terrence Shannon Jr", 1.98, 1.5, 1.47), ("loss", "−2,5 rebotes Bones Hyland", 1.84, 1.5, -1.5)] * 4
    assert _png(render_summary("30/11", rows)).size == (1200, 675)  # 16:9, lo que X enseña entero


def test_render_pick_list():
    rows = [{"photo": None, "bet": "+13,5 puntos Kelly Oubre Jr.", "price": 2.6, "bookmaker": "LeoVegas", "units": 1.5}] * 10
    from bet321.notify.card import render_pick_list
    assert _png(render_pick_list("Picks NBA · 02/12", rows)).size == (1200, 150 + 110 * 10 + 60)


def test_sportsdb_photo_prefers_player_team(monkeypatch):
    from bet321.notify import images

    found = {"player": [{"strSport": "Soccer", "strTeam": "Otro", "strThumb": "otro.jpg"},
                        {"strSport": "Basketball", "strTeam": "Real Madrid", "strCutout": "basket.png"},
                        {"strSport": "Soccer", "strTeam": "Real Madrid", "strCutout": "bueno.png"}]}  # fmt: skip
    seen = {}

    def fake_get(url, params, timeout):
        seen.update(params)
        return type("R", (), {"json": lambda self: found, "raise_for_status": lambda self: None})()

    monkeypatch.setattr(images.httpx, "get", fake_get)
    images._sportsdb_url.cache_clear()
    assert images._sportsdb_url("Kylian Mbappé", "Real Madrid") == "bueno.png"
    assert seen["p"] == "Kylian Mbappe"  # sin tildes, que TheSportsDB no siempre las encuentra
    assert images._sportsdb_url("Kylian Mbappé", "Sin equipo") == "otro.jpg"


def test_fill_football_photos_saves_marks_and_retries(session, monkeypatch, client):
    import httpx

    from bet321.models import Player, Team
    from bet321.notify import images

    fc = Team(sport="football", league="ucl", name="Real Madrid", short_name="RMA", external_ids={})
    session.add(fc)
    session.flush()
    ps = [Player(name=n, team_id=fc.id, external_ids={"espn": e}) for n, e in (("Courtois", "1"), ("Nadie", "2"), ("Caído", "3"))]
    session.add_all(ps + [Player(name="SinEspn", team_id=fc.id, external_ids={})])
    session.commit()

    def find(name, team):
        if name == "Caído":
            raise httpx.ConnectError("x")
        return "courtois.png" if name == "Courtois" else None

    monkeypatch.setattr(images, "_sportsdb_find", find)
    images.fill_football_photos(pause=0)
    session.expire_all()
    assert ps[0].external_ids["photo"] == "courtois.png"
    assert ps[1].external_ids["photo"] == ""  # no tiene: no se vuelve a buscar
    assert "photo" not in ps[2].external_ids  # falló la petición: se reintenta
    m = client.get("/api/media").json()
    assert m["players"][str(ps[0].id)] == "courtois.png" and m["football_espn"] == {"1": "courtois.png"}


def test_hit_count_uses_the_last_games():
    games = _games(12, {"pts": 9})  # 9, 10, 11, 12, 9…
    assert hit_count(games, "pts", "over", 9.5) == (7, 10)
    assert hit_count(games, "pts", "under", 9.5, 20) == (3, 12)  # con menos de 20, los que haya

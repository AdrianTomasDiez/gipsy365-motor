"""Los formatos de vídeo, con una liga pequeña inventada: lo que dicen tiene que salir de los datos."""

import json
import re
from datetime import UTC, datetime, timedelta

import pytest
from PIL import Image

from bet321.models import Game, Player, PlayerGameStats, Team
from bet321.notify import clips, dossier, images

TODAY = datetime(2026, 12, 19, 14, tzinfo=UTC)
ZERO = dict.fromkeys(("pts", "reb", "ast", "stl", "blk", "tov", "pf", "oreb", "dreb", "fgm", "fga", "fg3m", "fg3a", "ftm", "fta"), 0)
TEAMS = {1: ("San Antonio Spurs", "SAS"), 2: ("Chicago Bulls", "CHI"), 3: ("New York Knicks", "NYK"), 4: ("Washington Wizards", "WAS"), 5: ("Philadelphia 76ers", "PHI"), 6: ("Miami Heat", "MIA")}


class League:
    def __init__(self, s):
        self.s, self.game = s, 0
        s.add_all([Team(id=i, sport="nba", league="nba", name=n, short_name=a) for i, (n, a) in TEAMS.items()])
        s.flush()

    def player(self, pid, name, team):
        self.s.add(Player(id=pid, team_id=team, name=name, external_ids={"espn": str(pid)}))
        self.s.flush()

    def play(self, days_ago, home, away, score, **lines):
        """Un partido de hace tantas noches (1 = anoche). lines: p10={"pts": 20, "min": 30}, del equipo de cada jugador."""
        self.game += 1
        start = datetime(2026, 12, 20, 1) - timedelta(days=days_ago)
        self.s.add(Game(id=self.game, sport="nba", league="nba", start_time=start, home_team_id=home, away_team_id=away, status="final", home_score=score[0], away_score=score[1], external_ids={"espn": str(self.game)}))
        self.s.flush()
        for key, line in lines.items():
            pid = int(key[1:])
            stats = {**ZERO, **line}
            self.s.add(PlayerGameStats(player_id=pid, game_id=self.game, team_id=self.s.get(Player, pid).team_id, minutes=stats.pop("min", 30), stats=stats))
        self.s.commit()
        return self.game


@pytest.fixture
def league(session, monkeypatch):
    monkeypatch.setattr(clips.espn_nba, "_get", lambda path, **kw: {"athletes": [{"id": "10", "displayName": "Jalen Suggs", "jersey": "4"}]} if "roster" in path else {})
    monkeypatch.setattr(images, "_fetch", lambda url: None)
    return League(session)


def _texts(g):
    return [b["options"][0][0] if b.get("options") else b["text"] for b in g["beats"]]


def _night(league, skip=frozenset()):
    return clips.Night(league.s, TODAY, skip)


def _season(league, pid, team, rival, points, first=2, **more):
    """Un partido cada dos noches, del más nuevo al más viejo."""
    for i, pts in enumerate(points):
        league.play(first + 2 * i, team, rival, (100, 90), **{f"p{pid}": {"pts": pts, **more}})


def test_last_night_is_by_american_day(league):
    league.player(10, "Jalen Suggs", 2)
    late, old = league.play(1, 1, 2, (107, 111), p10={"pts": 45}), league.play(2, 1, 2, (100, 90), p10={"pts": 9})
    n = _night(league)
    assert [g.id for g in n.last] == [late] and old in {g.id for g in n.games}
    assert n.day.isoformat() == "2026-12-19" and n.who(10) == {"name": "Jalen Suggs", "team": "CHI", "num": "4"}


def test_burst_tells_the_real_average_and_total(league):
    league.player(10, "Jalen Suggs", 2)
    league.play(1, 1, 2, (107, 111), p10={"pts": 45, "fg3m": 5})
    _season(league, 10, 2, 1, [10, 11, 9, 12, 8, 10, 10, 14, 10])
    g = clips.burst(_night(league))
    assert _texts(g)[0] == "Este tío mete unos 10 puntos por partido." and "¡Y acaba con 45 puntos!" in _texts(g) and "Clava 5 triples." in _texts(g)
    assert g["beats"][0]["viz"]["who"][0] | {"num": ""} == {"name": "Jalen Suggs", "team": "CHI", "num": "", "value": "10,4", "label": "PUNTOS DE MEDIA"}
    assert g["players"] == [10] and clips.burst(_night(league, {10})) is None  # ha salido hace poco: otro


def test_streaks_and_records_count_only_this_season(league):
    for d, score in ((1, (90, 100)), (3, (100, 90)), (5, (100, 90)), (7, (100, 90)), (9, (80, 90)), (200, (100, 90))):
        league.play(d, 1, 2, score)
    n = _night(league)
    assert n.streak(1) == -1 and n.streak(2) == 1
    assert n.streak(1, n.last[0]) == 3  # con lo que llegaba a anoche
    assert n.record(n.last[0], 1) == (3, 1)


def test_recap_explains_the_upset(league, monkeypatch):
    for pid, name, team in ((10, "Jalen Suggs", 6), (11, "Josh Giddey", 2), (12, "Norman Powell", 2), (13, "Kyshawn George", 4)):
        league.player(pid, name, team)
    for d in range(3, 15):  # los Spurs lo ganan todo y los Bulls lo pierden todo
        league.play(d, 1, 5, (100, 90))
        league.play(d, 2, 3, (90, 100))
    league.play(1, 1, 2, (107, 111), p11={"pts": 13, "reb": 10, "ast": 10}, p12={"pts": 24})
    league.play(1, 4, 3, (108, 105), p13={"pts": 18})
    league.play(1, 6, 5, (130, 99), p10={"pts": 45, "fgm": 15, "fga": 25})
    g = clips.recap(_night(league))
    said = " ".join(_texts(g))
    assert "Los Spurs venían de ganar 12 seguidos… y los tumban los Bulls, con triple doble de Josh Giddey." in said
    assert "Paliza de los Heat. Ganan de 31 a los Sixers." in said and "¿El jugador de la noche? Jalen Suggs, con 45 puntos." in said
    assert g["ticker"].count("·") == 2 and "BULLS 111-107 SPURS" in g["ticker"] and g["set"] == "news"


def test_a_player_is_back_only_if_he_missed_games(league):
    league.player(10, "Jalen Suggs", 2)
    league.play(1, 2, 1, (100, 90), p10={"pts": 25, "min": 28})
    for d in range(3, 15, 2):
        league.play(d, 2, 1, (100, 90))
    _season(league, 10, 2, 1, [20, 22, 18, 20, 20], first=16)
    assert _texts(clips.back(_night(league)))[0] == "6 partidos. 6 partidos sin ver a Jalen Suggs."
    assert "lesi" not in json.dumps(clips.back(_night(league)), ensure_ascii=False).lower()  # el motivo no lo sabemos


def test_carbon_copy_needs_the_same_points_and_something_else(league):
    league.player(10, "Jalen Suggs", 2)
    league.play(1, 2, 1, (100, 90), p10={"pts": 24, "reb": 8, "ast": 3})
    league.play(3, 2, 3, (100, 90), p10={"pts": 24, "reb": 8, "ast": 5})
    _season(league, 10, 2, 1, [10, 11, 12], first=5)
    g = clips.carbon(_night(league))
    assert _texts(g)[1:7] == ["Miércoles. Jalen Suggs, contra los Knicks.", "Mete 24 puntos.", "Coge 8 rebotes.", "Viernes. Otro partido, otro rival.", "24 puntos.", "Y… 8 rebotes."]
    assert [c["day"] for c in g["beats"][7]["viz"]["cards"]] == ["MIÉRCOLES", "VIERNES"] and g["beats"][7]["viz"]["link"] is True


def test_always_is_really_always(league):
    league.player(10, "Jalen Suggs", 2)
    for i, (pts, won) in enumerate([(31, 1), (12, 0), (33, 1), (10, 0), (30, 1), (14, 0), (35, 1), (12, 0), (32, 1), (11, 0), (30, 1), (12, 0)]):
        league.play(1 + i, 2, 1, (100, 90) if won else (90, 100), p10={"pts": pts})
    g = clips.always(_night(league))
    assert "Este año ha metido 30 puntos o más en 6 partidos." in _texts(g) and "Cero. Los han ganado todos." in _texts(g)
    league.play(40, 2, 1, (90, 100), p10={"pts": 30})  # una derrota con 30: ya no es siempre
    again = clips.always(_night(league))
    assert again is None or "30 puntos o más en 7" not in " ".join(_texts(again))


def test_year_change_uses_last_season(league):
    league.player(10, "Jalen Suggs", 2)
    _season(league, 10, 2, 1, [28, 30, 26, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28, 28], first=1)
    for d in range(250, 285):
        league.play(d, 2, 1, (100, 90), p10={"pts": 18})
    n = _night(league)
    assert clips.drop(n) is None
    assert _texts(clips.leap(n))[1:3] == ["El año pasado, Jalen Suggs metía unos 18 puntos.", "¿Este año? ¡28!"]


def test_final_is_told_with_the_basket_that_put_them_ahead(league, monkeypatch):
    league.player(10, "Jalen Suggs", 2)
    league.play(1, 1, 2, (107, 110), p10={"pts": 20})
    play = lambda home, away, clock, kind="Jump Shot", pts=2: {"type": {"text": kind}, "text": "", "scoringPlay": True, "scoreValue": pts, "homeScore": home, "awayScore": away,
                                                               "period": {"number": 4}, "clock": {"displayValue": clock}, "participants": [{"athlete": {"id": "10"}}]}  # fmt: skip
    plays = [play(105, 103, "2:00"), play(107, 105, "40.0"), play(107, 108, "12.4", pts=3), play(107, 110, "3.0", "Free Throw - 1 of 2", 1)]
    monkeypatch.setattr(clips.espn_nba, "_get", lambda path, **kw: {"athletes": []} if "roster" in path else {"plays": plays})
    g = clips.thriller(_night(league))
    assert _texts(g)[1:5] == ["Bulls contra Spurs. Los Bulls pierden de 2.", "Quedan 12 segundos…", "La tiene Jalen Suggs, se la juega él, tira, y…", "¡DENTRO! ¡DENTRO! ¡Toma ya!"]
    assert [b["viz"].get("end") for b in g["beats"] if b["viz"]["kind"] == "last"] == [None, "in"]  # primero en el aire y luego cómo acaba
    plays += [play(107, 110, "2.1") | {"scoringPlay": False, "shootingPlay": True, "text": "Curry misses"}, play(107, 110, "31.0") | {"scoringPlay": False, "shootingPlay": True, "text": "Green misses"}]
    told = " ".join(dossier._game(_night(league), league.s.get(clips.Game, 1)))
    assert "quedan 2.1: Curry misses" in told and "Green misses" not in told  # el tiro que pudo ganarlo también se cuenta
    plays[2]["type"]["text"] = "Free Throw - 2 of 2"  # si se decide en un tiro libre no hay canasta que contar
    assert clips.thriller(_night(league)) is None


def _card(id_, name, num, country="USA", height=78.0, **more):
    return {"id": str(id_), "displayName": name, "jersey": num, "height": height, "dateOfBirth": "1999-02-28T08:00Z", "birthPlace": {"country": country}, **more}


def _clue_lines(g):
    return [b["text"] for b in g["beats"] if b["viz"]["kind"] == "clue"]


def test_who_am_i_goes_from_hard_to_what_only_he_has(league, monkeypatch):
    me = _card(10, "Jalen Suggs", "77", "Slovenia")
    people = [me, *(_card(100 + i, f"Otro {i}", "4") for i in range(20))]
    monkeypatch.setattr(clips.espn_nba, "_get", lambda path, **kw: {"athletes": people})
    league.player(10, "Jalen Suggs", 2)
    _season(league, 10, 2, 1, [30, 28, 26, 31, 29, 46, 30, 28], first=1, reb=8, ast=7)
    seen = set()
    for day in range(4):
        g = clips.who_am_i(clips.Night(league.s, TODAY + timedelta(days=day)))
        clues = _clue_lines(g)
        assert len(clues) == 5 and not re.search("anoche|ayer|hoy", " ".join(_texts(g)), re.I)
        assert clues[3:] == ["Cuarta. Soy de los poquísimos de la NBA que nacieron en Eslovenia.", "Y la última. Llevo el número 77, que casi nadie lleva."]
        assert not any("Bulls" in c for c in clues)  # con el 77 y Eslovenia, el equipo sobra
        seen.add(tuple(clues))
    assert len(seen) > 1  # no siempre las mismas pistas
    me |= {"jersey": "4", "birthPlace": {"country": "USA"}}
    clues = _clue_lines(clips.who_am_i(_night(league)))
    assert clues[4] == "Y la última. Juego en los Bulls." and "Llevo el número 4." in clues[3]
    me["jersey"] = ""  # sin dorsal falta una pista: otro jugador, o nada
    assert clips.who_am_i(_night(league)) is None


def test_height_is_said_as_people_say_it():
    assert [clips._tall({"height": h}) for h in (80, 77, 78.74)] == ["2 metros y 3 centímetros", "1 metro y 96", "2 metros justos"]


def test_every_format_survives_an_empty_night(league):
    n = _night(league)
    from bet321.notify import tiktok

    assert [f.__name__ for _, _, formats in list(tiktok.SLOTS.values())[:3] for f in formats if f(n)] == []


def test_skin_is_the_closest_tone_of_the_palette():
    photo = Image.new("RGBA", (600, 436), (0, 0, 0, 0))
    photo.paste((120, 72, 50, 255), (200, 40, 400, 436))
    assert clips.skin(photo) in clips.SKINS[2:] and clips.skin(None) is None and clips.skin(Image.new("RGBA", (10, 10))) is None
    assert all(re.fullmatch(r"#[0-9a-f]{6}", c) for c in clips.SKINS)


def _shot(pid, period, clock, home, away, made, three=False):
    return {"type": {"text": "Jump Shot"}, "text": f"{pid} {'makes' if made else 'misses'}\n a shot", "scoringPlay": made, "shootingPlay": True, "pointsAttempted": 3 if three else 2, "scoreValue": 3 if three else 2,
            "homeScore": home, "awayScore": away, "period": {"number": period}, "clock": {"displayValue": clock}, "participants": [{"athlete": {"id": str(pid)}}]}  # fmt: skip


def _revenge(league, monkeypatch):
    """Suggs (Heat) lleva 16 de media, hace 3 noches metió 6 a los Bulls y anoche les metió 28 remontando 15."""
    league.player(10, "Jalen Suggs", 6)
    league.player(20, "Josh Giddey", 2)
    _season(league, 10, 6, 1, [16] * 8, first=5)
    league.play(3, 6, 2, (90, 99), p10={"pts": 6, "fg3m": 1, "fg3a": 3}, p20={"pts": 20})
    last = league.play(1, 6, 2, (101, 97), p10={"pts": 28, "fg3m": 2, "fg3a": 3}, p20={"pts": 22})
    plays = {str(last - 1): [_shot(10, 1, "9:00", 3, 0, True, True), _shot(10, 2, "8:00", 3, 5, False, True), _shot(10, 4, "0.0", 90, 99, False, True)],
             str(last): [_shot(10, 1, "9:00", 0, 2, False, True), _shot(10, 2, "8:00", 30, 45, True, True), _shot(10, 4, "20.0", 99, 97, True, True), _shot(10, 4, "5.0", 101, 97, True)]}  # fmt: skip
    monkeypatch.setattr(clips.espn_nba, "_get", lambda path, event=None, **kw: {"plays": plays.get(event, [])} if path == "summary" else {"athletes": [{"id": "10", "displayName": "Jalen Suggs", "jersey": "4", "age": 25, "experience": {"years": 0}}]})


def test_the_stories_find_the_contrast(league, monkeypatch):
    _revenge(league, monkeypatch)
    g = clips.rematch(_night(league))
    assert _texts(g) == ["2 días antes, contra el mismo rival, Jalen Suggs se quedó en 6 puntos.", "Anoche metió 28."] and g["players"] == [10]
    assert _texts(clips.comeback(_night(league))) == ["Los Heat perdían de 15.", "Y le dieron la vuelta a los Bulls."]
    assert clips.rematch(_night(league, {10})) is None


def test_the_dossier_says_which_game_each_thing_is_from(league, monkeypatch):
    _revenge(league, monkeypatch)
    n = _night(league)
    d = dossier.build(n, clips.rematch(n))
    facts = "\n".join(d["facts"])
    for line in ("Jalen Suggs, de los Heat: 25 años, novato: es su primer año en la NBA.", "Jalen Suggs, anoche, en casa contra los Bulls: 28 puntos", "Los Heat llegaron a ir perdiendo de 15 y acabaron ganando.",
                 "Antes, esta temporada, ya había jugado contra los Bulls: Jalen Suggs, el miércoles, hace 3 días, en casa contra los Bulls: 6 puntos", "anoche, sus triples en orden: fallado, dentro, dentro.",
                 "4º cuarto, quedan 20.0: 10 makes a shot (MIA 99, CHI 97)", "El mejor de los rivales, Josh Giddey"):  # fmt: skip
        assert line in facts, line
    assert d["scenes"]["triples_1_los_dos"]["rows"] == [{"title": "PRIMER PARTIDO", "shots": [True, False, False]}, {"title": "SEGUNDO PARTIDO", "shots": [False, True, True]}]
    assert list(d["cast"]) == ["Jalen Suggs", "Josh Giddey"] and d["cast"]["Jalen Suggs"]["num"] == "4"


def test_triples_that_do_not_add_up_are_left_out(league, monkeypatch):
    _revenge(league, monkeypatch)
    n = _night(league)
    n.logs[10][0]["fg3m"] = 3
    assert "triples_1_los_dos" not in dossier.build(n, clips.rematch(n))["scenes"]


def test_a_game_of_this_afternoon_is_not_last_night(league):
    league.player(10, "Jalen Suggs", 1)
    league.play(1, 1, 2, (100, 90), p10={"pts": 20})
    today = league.play(0, 1, 3, (100, 90), p10={"pts": 5})
    league.s.get(Game, today).start_time = datetime(2026, 12, 19, 13)
    league.s.commit()
    n = clips.Night(league.s, TODAY + timedelta(hours=8))
    assert [g.id for g in n.games] == [1] and n.logs[10][0]["pts"] == 20
    assert dossier._when(n, n.day) == "hoy" and dossier._when(n, n.day - timedelta(days=1)) == "anoche"

"""Fotos de jugadores y escudos de ESPN para la tarjeta de los picks (con caché: se repiten mucho en un día)."""

import io
import logging
import unicodedata
from functools import lru_cache

import httpx
from PIL import Image

from bet321.models import Player, Team

log = logging.getLogger(__name__)

ESPN = "https://a.espncdn.com/i"
SPORTSDB = "https://www.thesportsdb.com/api/v1/json/123/searchplayers.php"
NBA_ABBR ={"GSW": "gs", "NOP": "no", "NYK": "ny", "SAS": "sa", "UTA": "utah", "WAS": "wsh"}  # NBA.com -> ESPN


@lru_cache(maxsize=256)
def _fetch(url: str) -> Image.Image | None:
    try:
        r = httpx.get(url, timeout=15, follow_redirects=True)
        if r.status_code != 200 or not r.headers.get("content-type", "").startswith("image"):
            return None
        return Image.open(io.BytesIO(r.content)).convert("RGBA")
    except (httpx.HTTPError, OSError) as e:  # sin foto la tarjeta sale igual
        log.warning("Image %s: %s", url.rsplit("/", 1)[-1], type(e).__name__)
        return None


def team_logo_url(team: Team) -> str | None:
    if team.sport == "nba":
        return f"{ESPN}/teamlogos/nba/500/{NBA_ABBR.get(team.short_name, team.short_name.lower())}.png"
    espn = (team.external_ids or {}).get("espn")
    return f"{ESPN}/teamlogos/soccer/500/{espn}.png" if espn else None


def nba_photo_url(espn: str | int) -> str:
    return f"{ESPN}/headshots/nba/players/full/{espn}.png"


def team_logo(team: Team | None) -> Image.Image | None:
    url = team and team_logo_url(team)
    return _fetch(url) if url else None


@lru_cache(maxsize=256)
def _sportsdb_url(name: str, team: str) -> str | None:
    """Foto de un futbolista en TheSportsDB (gratis, clave pública 123): ESPN casi no tiene fotos de fútbol."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    try:
        r = httpx.get(SPORTSDB, params={"p": plain}, timeout=15)
        found = [p for p in (r.json().get("player") or []) if p.get("strSport") == "Soccer" and (p.get("strCutout") or p.get("strThumb"))]
    except (httpx.HTTPError, ValueError) as e:
        log.warning("TheSportsDB %s: %s", plain, type(e).__name__)
        return None
    best = next((p for p in found if p.get("strTeam") == team), found[0] if found else None)  # tocayos: el de su equipo
    return best and (best.get("strCutout") or best.get("strThumb"))


def player_photo(player: Player | None, sport: str, team: Team | None = None) -> Image.Image | None:
    if player is None:
        return None
    if sport != "nba" and (url := _sportsdb_url(player.name, team.name if team else "")):
        return _fetch(url)
    espn = (player.external_ids or {}).get("espn")
    return espn and _fetch(f"{ESPN}/headshots/{'nba' if sport == 'nba' else 'soccer'}/players/full/{espn}.png") or None


def for_pick(session, pick: dict) -> dict:
    """Fotos para card.render_pick: la del jugador (sin foto, el escudo de su equipo; en picks de equipo, el escudo)
    y los dos escudos."""
    game = pick["game"]
    home, away = session.get(Team, game["home"]["id"]), session.get(Team, game["away"]["id"])
    logos = (team_logo(home), team_logo(away))
    if pick.get("player"):
        player = session.get(Player, pick["player"]["id"])
        team = player and session.get(Team, player.team_id)
        photo = player_photo(player, game["sport"], team) or team_logo(team)
    else:
        named = pick.get("chart_team")
        photo = logos[1] if away and named == away.name else logos[0]
    return {"photo": photo, "home_logo": logos[0], "away_logo": logos[1]}


def for_bet(session, bet: dict) -> dict:
    """Fotos para card.render_value: la del jugador o el escudo del equipo al que se apuesta, y los dos escudos."""
    game = bet["game"]
    home, away = session.get(Team, game["home"]["id"]), session.get(Team, game["away"]["id"])
    logos = (team_logo(home), team_logo(away))
    if bet.get("player"):
        player = session.get(Player, bet["player"]["id"])
        team = player and session.get(Team, player.team_id)
        photo = player_photo(player, game["sport"], team) or team_logo(team)
    else:  # equipo: el escudo del lado apostado; en más/menos, el logo de Gipsy365
        photo = {"home": logos[0], "away": logos[1]}.get(bet["side"])
    return {"photo": photo, "home_logo": logos[0], "away_logo": logos[1]}


"""Fotos de jugadores y escudos de ESPN para la tarjeta de los picks (con caché: se repiten mucho en un día)."""

import io
import logging
from functools import lru_cache

import httpx
from PIL import Image

from bet321.models import Player, Team

log = logging.getLogger(__name__)

ESPN = "https://a.espncdn.com/i"
NBA_ABBR = {"GSW": "gs", "NOP": "no", "NYK": "ny", "SAS": "sa", "UTA": "utah", "WAS": "wsh"}  # NBA.com -> ESPN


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


def team_logo(team: Team | None) -> Image.Image | None:
    if team is None:
        return None
    if team.sport == "nba":
        return _fetch(f"{ESPN}/teamlogos/nba/500/{NBA_ABBR.get(team.short_name, team.short_name.lower())}.png")
    espn = (team.external_ids or {}).get("espn")
    return _fetch(f"{ESPN}/teamlogos/soccer/500/{espn}.png") if espn else None


def player_photo(player: Player | None, sport: str) -> Image.Image | None:
    espn = player and (player.external_ids or {}).get("espn")
    if not espn:
        return None
    return _fetch(f"{ESPN}/headshots/{'nba' if sport == 'nba' else 'soccer'}/players/full/{espn}.png")


def for_pick(session, pick: dict) -> dict:
    """Fotos para card.render_pick: la del jugador (o el escudo de su equipo, en picks de equipo) y los dos escudos."""
    game = pick["game"]
    home, away = session.get(Team, game["home"]["id"]), session.get(Team, game["away"]["id"])
    logos = (team_logo(home), team_logo(away))
    if pick.get("player"):
        photo = player_photo(session.get(Player, pick["player"]["id"]), game["sport"])
    else:
        named = pick.get("chart_team")
        photo = logos[1] if away and named == away.name else logos[0]
    return {"photo": photo, "home_logo": logos[0], "away_logo": logos[1]}


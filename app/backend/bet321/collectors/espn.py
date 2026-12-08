"""Lesiones NBA desde la API no oficial de ESPN (gratis, sin clave, 1 petición)."""

import logging

import httpx
from sqlalchemy import delete, select

from bet321.collectors.odds import _name_key, _utc
from bet321.db import Base, SessionLocal, engine
from bet321.models import Injury, Player, Team

log = logging.getLogger(__name__)

URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
STATUS_ES = {
    "Out": "Baja",
    "Day-To-Day": "Duda (día a día)",
    "Questionable": "Duda",
    "Doubtful": "Muy dudoso",
    "Probable": "Probable",
    "Suspension": "Sancionado",
}


def status_es(status: str) -> str:
    return STATUS_ES.get(status, status)


def _status(inj: dict) -> str:
    """ESPN pone "Out" a jugadores que el parte oficial da en duda; su fantasyStatus "GTD" lo delata."""
    gtd = inj.get("details", {}).get("fantasyStatus", {}).get("abbreviation") == "GTD"
    return "Questionable" if gtd and inj["status"] == "Out" else inj["status"]


def injury_rows(data: dict, player_ids: dict[str, int], team_ids: dict[str, int]) -> tuple[list[dict], list[str]]:
    """JSON de ESPN -> (filas de Injury, nombres sin emparejar). player_ids va por _name_key, team_ids por nombre."""
    rows, unmatched = [], []
    for team in data["injuries"]:
        for inj in team["injuries"]:
            name = inj["athlete"]["displayName"]
            player_id = player_ids.get(_name_key(name))
            if player_id is None:
                unmatched.append(name)
                continue
            rows.append({"sport": "nba", "player_id": player_id, "team_id": team_ids.get(team["displayName"]),
                         "status": _status(inj), "comment": inj.get("shortComment"),
                         "reported_at": _utc(inj["date"]), "source": "espn"})
    return rows, unmatched


def sync_injuries() -> dict:
    r = httpx.get(URL, timeout=30)
    r.raise_for_status()
    with SessionLocal() as s:
        nba = select(Player.name, Player.id).join(Team, Team.id == Player.team_id).where(Team.sport == "nba")
        player_ids = {_name_key(name): pid for name, pid in s.execute(nba)}
        team_ids = dict(s.execute(select(Team.name, Team.id).where(Team.sport == "nba")).all())
        team_ids["LA Clippers"] = team_ids.get("Los Angeles Clippers")  # ESPN usa el nombre corto
        rows, unmatched = injury_rows(r.json(), player_ids, team_ids)
        # es un estado, no un historial: se sustituye entero en la misma transacción
        s.execute(delete(Injury).where(Injury.sport == "nba"))
        s.add_all(Injury(**row) for row in rows)
        s.commit()
    if unmatched:
        log.warning("%d unmatched ESPN injured players: %s", len(unmatched), sorted(unmatched))
    return {"injuries": len(rows), "unmatched": len(unmatched)}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    Base.metadata.create_all(engine)
    print(sync_injuries())

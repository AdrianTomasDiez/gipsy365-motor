"""Lesiones NBA desde la API no oficial de ESPN (gratis, sin clave, 1 petición)."""

import logging
import re
from datetime import UTC, datetime

import httpx
from sqlalchemy import delete, select

from bet321.collectors.odds import _name_key, _utc
from bet321.db import Base, SessionLocal, engine
from bet321.models import AlertSent, Injury, Player, Team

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


# shortComment de ESPN viene en inglés: la nota se monta en español con la zona, el tipo, el lado y la vuelta prevista
PART_ES = {
    "Knee": "Rodilla", "Ankle": "Tobillo", "Hamstring": "Isquiotibial", "Foot": "Pie", "Calf": "Gemelo", "Back": "Espalda",
    "Illness": "Enfermedad", "Shoulder": "Hombro", "Groin": "Ingle", "Achilles": "Tendón de Aquiles", "Toe": "Dedo del pie",
    "Leg": "Pierna", "Rest": "Descanso", "Hand": "Mano", "Finger": "Dedo", "Heel": "Talón", "Thumb": "Pulgar", "Elbow": "Codo",
    "Wrist": "Muñeca", "Personal": "Motivos personales", "Hip": "Cadera", "Lower Leg": "Pierna", "Lower Body": "Tren inferior", "Neck": "Cuello",
    "Concussion": "Conmoción", "Head": "Cabeza", "Face": "Cara", "Eye": "Ojo", "Nose": "Nariz", "Chest": "Pecho", "Ribs": "Costillas",
    "Abdomen": "Abdomen", "Oblique": "Oblicuo", "Quadriceps": "Cuádriceps", "Thigh": "Muslo", "Shin": "Espinilla", "Arm": "Brazo",
    "Forearm": "Antebrazo", "Upper Body": "Tren superior", "Not Injury Related": "Sin lesión", "Suspension": "Sanción",
}  # fmt: skip
DETAIL_ES = {
    "Surgery": "operación", "Sprain": "esguince", "Strain": "distensión", "Soreness": "molestias", "Inflammation": "inflamación",
    "Fracture": "fractura", "Bruise": "golpe", "Spasms": "espasmos", "Plantar Fasciitis": "fascitis plantar",
    "Pinched Nerve": "nervio pinzado", "Tear": "rotura", "Tendinitis": "tendinitis", "Dislocation": "luxación",
    "Contusion": "contusión", "Torn": "rotura", "Rupture": "rotura", "Stress Fracture": "fractura por estrés",
    "Tightness": "sobrecarga", "Laceration": "corte", "Infection": "infección",
}  # fmt: skip
SIDE_ES = {"Left": "izquierda", "Right": "derecha"}


def comment_es(details: dict) -> str | None:
    """«Rodilla (esguince, derecha) · vuelta prevista 07/01». Lo que no está en los diccionarios se omite."""
    part = PART_ES.get(details.get("type") or "")
    if not part:
        return None
    extra = [x for x in (DETAIL_ES.get(details.get("detail") or ""), SIDE_ES.get(details.get("side") or "")) if x]
    text = part + (f" ({', '.join(extra)})" if extra else "")
    if ret := details.get("returnDate"):  # "2027-01-07"
        text += f" · vuelta prevista {ret[8:10]}/{ret[5:7]}"
    return text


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
                         "status": _status(inj), "comment": comment_es(inj.get("details") or {}),
                         "reported_at": _utc(inj["date"]), "source": "espn"})
    return rows, unmatched


HISTORY = "parte:"  # parte:<jugador>:<estado o «-» si ya no está en el parte>:<ms>, con la hora en que lo vimos


def _log_changes(s, rows: list[dict]) -> None:
    """Guarda cada cambio de estado con su hora (22/12): la tabla de lesiones se sustituye entera y sin esto no se puede
    medir cuánto tardan las casas en mover la cuota tras una baja."""
    old = dict(s.execute(select(Injury.player_id, Injury.status).where(Injury.sport == "nba")).all())
    new, now = {r["player_id"]: r["status"] for r in rows}, datetime.now(UTC)
    for pid in old.keys() | new.keys():
        if old.get(pid) != new.get(pid):
            s.add(AlertSent(key=f"{HISTORY}{pid}:{new.get(pid, '-')}:{int(now.timestamp() * 1000)}", channel="PARTE", sent_at=now))


def _save_espn_ids(s, data: dict, player_ids: dict[str, int]) -> None:
    """El id de ESPN sale de los partidos que se juegan: quien llevaba de baja desde antes no lo tenía y salía sin foto (24/12)."""
    found = {}
    for athlete in (inj["athlete"] for team in data["injuries"] for inj in team["injuries"]):
        link = next((m for x in athlete.get("links") or [] if (m := re.search(r"/id/(\d+)/", x["href"]))), None)
        if link and (pid := player_ids.get(_name_key(athlete["displayName"]))):
            found[pid] = link[1]
    for p in s.scalars(select(Player).where(Player.id.in_(found))):
        if not (p.external_ids or {}).get("espn"):
            p.external_ids = (p.external_ids or {}) | {"espn": found[p.id]}


def sync_injuries() -> dict:
    r = httpx.get(URL, timeout=30)
    r.raise_for_status()
    with SessionLocal() as s:
        nba = select(Player.name, Player.id).join(Team, Team.id == Player.team_id).where(Team.sport == "nba")
        player_ids = {_name_key(name): pid for name, pid in s.execute(nba)}
        team_ids = dict(s.execute(select(Team.name, Team.id).where(Team.sport == "nba")).all())
        team_ids["LA Clippers"] = team_ids.get("Los Angeles Clippers")  # ESPN usa el nombre corto
        rows, unmatched = injury_rows(r.json(), player_ids, team_ids)
        _save_espn_ids(s, r.json(), player_ids)
        # es un estado, no un historial (los cambios van aparte): se sustituye entero en la misma transacción
        _log_changes(s, rows)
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

import base64
import gzip
import json

from bet321.collectors.daznbet import _market, frames, market_rows, teams_of

# mensajes reales (07/12/2026), recortados
H2H = r'''a["MESSAGE\ndestination:markets/U-463443952\nsubscription:sub-0\ncontent-type:application/json-patch+json\nis-compressed:false\nmessage-id:1\n\n[{\"op\":\"add\",\"path\":\"\",\"value\":{\"id\":\"U-463443952\",\"sportId\":\"BKB\",\"eventId\":\"U-6201471\",\"name\":\"Tiempo Regular (Incl. Tiempo Extra) - Ganador\",\"status\":\"OFFERED\",\"tradeStatus\":\"TRADABLE\",\"taxonomy\":{\"type\":\"WINNER2\",\"period\":\"FLGMOT\",\"scoreType\":\"PT\"},\"selections\":[[{\"id\":\"W2-1\",\"name\":\"Toronto Raptors\",\"status\":\"OFFERED\",\"price\":{\"dec\":\"1.42\"},\"side\":\"HOME\",\"line\":0},{\"id\":\"W2-2\",\"name\":\"Charlotte Hornets\",\"status\":\"OFFERED\",\"price\":{\"dec\":\"2.85\"},\"side\":\"AWAY\",\"line\":0}]]}}]\u0000"]'''
PROP = {"id": "OO-463503605", "eventId": "U-6201471", "name": "Miller, Brandon Puntos Totales (Más/Menos) 20.5", "status": "OFFERED",
        "tradeStatus": "TRADABLE", "taxonomy": {"type": "TOTALS-OU-PT", "period": "FLGMOT", "scoreType": "PT"},
        "selections": [[{"id": "T2-O", "status": "OFFERED", "price": {"dec": "1.98"}, "side": "OVER", "line": 20.5},
                        {"id": "T2-U", "status": "OFFERED", "price": {"dec": "1.78"}, "side": "UNDER", "line": 20.5}]],
        "properties": {"playerName": "Miller, Brandon"}}  # fmt: skip


def _compressed(dest, value):
    body = base64.b64encode(gzip.compress(json.dumps([{"op": "add", "path": "", "value": value}]).encode())).decode()
    stomp = f"MESSAGE\ndestination:{dest}\nsubscription:sub-1\nis-compressed:true\nmessage-id:2\n\n{body}\x00"
    return "a" + json.dumps([stomp])


def test_frames_plain_and_gzip_base64():
    [(cmd, dest, patch)] = frames(H2H)
    assert (cmd, dest, patch[0]["value"]["id"]) == ("MESSAGE", "markets/U-463443952", "U-463443952")
    [(_, dest, patch)] = frames(_compressed("markets/OO-463503605", PROP))
    assert dest == "markets/OO-463503605" and patch[0]["value"]["properties"]["playerName"] == "Miller, Brandon"
    assert frames("o") == [] and frames("h") == []
    assert frames('a["ERROR\\nmessage:wrong subscription destination\\n\\n\\u0000"]')[0][0] == "ERROR"


def test_market_rows():
    h2h = frames(H2H)[0][2][0]["value"]
    assert [(r["market"], r["side"], r["line"], r["price"]) for r in market_rows(h2h)] == [("h2h", "home", None, 1.42), ("h2h", "away", None, 2.85)]
    assert market_rows(PROP)[0] == {"market": "player_points", "side": "over", "line": 20.5, "price": 1.98, "player": "Brandon Miller", "ref": "OO-463503605:T2-O"}
    spread = {**PROP, "id": "U-1", "properties": {}, "taxonomy": {"type": "HANDICAP2", "period": "FLGMOT"},
              "selections": [[{"id": "H2-1", "status": "OFFERED", "price": {"dec": "1.8"}, "side": "HOME", "line": -5.5},
                              {"id": "H2-2", "status": "OFFERED", "price": {"dec": "1.98"}, "side": "AWAY", "line": 5.5}]]}  # fmt: skip
    assert [(r["side"], r["line"]) for r in market_rows(spread)] == [("home", -5.5), ("away", -5.5)]  # línea del local
    assert market_rows({**PROP, "taxonomy": {"type": "TOTALS-OU", "period": "1HLF"}}) == []  # fuera mitades
    assert market_rows({**PROP, "status": "SUSPENDED"}) == []


def test_market_filter_and_teams():
    assert _market({"type": "TOTALS-OU-PLA", "period": "FLGMOT", "scoreType": "BLK"}) == "player_blocks"
    assert _market({"type": "TOTALS-OU-PLA", "period": "FLGMOT", "scoreType": "STEAL"}) == "player_steals"
    assert _market({"type": "TOTALS-OU", "period": "FLGM"}) is None  # tiempo regular sin prórroga
    assert _market({"type": "DOU-DOU-PLA", "period": "FLGMOT"}) is None
    ev = {"participants": [[{"name": "Toronto Raptors", "participantTeamData": {"participantSide": 1}},
                            {"name": "Charlotte Hornets", "participantTeamData": {"participantSide": 2}}]]}  # fmt: skip
    assert teams_of(ev) == ("Toronto Raptors", "Charlotte Hornets")

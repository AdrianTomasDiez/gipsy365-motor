from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from bet321.models import AlertSent, Game, PickLog, Team
from bet321.notify import alerts, telegram

START = datetime(2026, 12, 13, 1, 0, tzinfo=UTC)  # 02:00 en Madrid: jornada del 12/12


def _lg(**over):
    return SimpleNamespace(**({"id": 1, "bet": "+8,5 puntos P", "title": "P", "price": 1.92, "bookmaker": "Winamax", "units": 1.0,
                               "result": None, "withdrawn_at": None} | over))


def test_public_day_text_strikes_settles_and_trims():
    rows = [(_lg(), START, "LAL-BOS"), (_lg(withdrawn_at=START), START, "LAL-BOS"), (_lg(result="win"), START, "A-B")]
    txt = telegram.public_day_text("nba", date(2026, 12, 12), rows)
    assert txt.startswith("<b>📋 Picks de hoy · NBA · 12/12</b>")
    assert "02:00 · LAL-BOS · <b>+8,5 puntos P</b> · 1,92 Winamax · 1 u" in txt
    assert "<s>" not in txt and "1 u · 📉 ya no está a esta cuota" in txt and "✅ 02:00 · A-B" in txt
    done = telegram.public_day_text("nba", date(2026, 12, 12), [(_lg(withdrawn_at=START, result="win"), START, "A-B")])
    assert "✅ 02:00" in done and "📉" not in done  # con resultado, solo el resultado
    assert txt.endswith(f"<i>{telegram.LEGAL_PUBLIC}</i>")
    long = telegram.public_day_text("nba", date(2026, 12, 12), [(_lg(bet="x" * 100), START, "A-B")] * 60)
    assert len(long) <= 4096 and "más en la web" in long and long.endswith("</i>")


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body, self.text = status, body, str(body)

    def json(self):
        return self._body


def test_refresh_telegram_day_edits_instead_of_sending(session, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_PUBLIC_CHAT_ID", "pub")
    calls, replies = [], []
    monkeypatch.setattr(telegram.httpx, "post", lambda url, json, timeout: calls.append((url.rsplit("/", 1)[-1], json))
                        or replies.pop(0))
    session.add_all([Team(id=1, sport="nba", league="nba", name="Lakers", short_name="LAL"),
                     Team(id=2, sport="nba", league="nba", name="Celtics", short_name="BOS")])
    session.flush()
    session.add(Game(id=1, sport="nba", league="nba", start_time=START.replace(tzinfo=None), home_team_id=1,
                     away_team_id=2, status="scheduled"))
    fields = {"sent_at": START - timedelta(hours=5), "game_id": 1, "sport": "nba", "market": "player_points",
              "side": "over", "title": "P · Más de 8.5", "bookmaker": "Winamax", "price": 1.92, "prob": 0.6, "units": 1.0,
              "stake": 0.0}
    session.add_all([PickLog(key="a", bet="+8,5 puntos P", **fields), PickLog(key="vip", bet="secreto", vip=True, **fields)])
    session.commit()
    day = alerts.matchday(START)

    replies.append(_Resp(200, {"ok": True, "result": {"message_id": 55}}))
    assert alerts.refresh_telegram_day(session, "nba", day)
    assert calls[-1][0] == "sendMessage" and "LAL-BOS" in calls[-1][1]["text"] and "secreto" not in calls[-1][1]["text"]

    session.scalar(select(PickLog).where(PickLog.key == "a")).withdrawn_at = START
    session.commit()
    replies.append(_Resp(200, {"ok": True, "result": {}}))
    assert alerts.refresh_telegram_day(session, "nba", day)
    assert calls[-1][0] == "editMessageText" and calls[-1][1]["message_id"] == 55 and "ya no está a esta cuota" in calls[-1][1]["text"]
    assert len(calls) == 2  # editado, no otro mensaje

    # lo borraron del canal: se manda uno nuevo y la clave pasa a su id
    replies += [_Resp(400, {"ok": False, "description": "Bad Request: message to edit not found"}),
                _Resp(200, {"ok": True, "result": {"message_id": 77}})]
    assert alerts.refresh_telegram_day(session, "nba", day)
    assert [c[0] for c in calls[2:]] == ["editMessageText", "sendMessage"]
    keys = list(session.scalars(select(AlertSent.key).where(AlertSent.key.like("tg-day:%"))))
    assert keys == [f"tg-day:nba:{day}:77"]

    # un fallo pasajero no duplica el mensaje
    replies.append(_Resp(500, {"ok": False}))
    assert not alerts.refresh_telegram_day(session, "nba", day)
    assert calls[-1][0] == "editMessageText" and len(calls) == 5


def test_vip_messages_are_stored_and_dropped(session, monkeypatch):
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "t")
    monkeypatch.setenv("TELEGRAM_PUBLIC_CHAT_ID", "-100pub")
    monkeypatch.setenv("TELEGRAM_PRIVATE_CHAT_ID", "-100priv")
    calls, ids = [], iter([11])
    monkeypatch.setattr(telegram, "vip_result_text", lambda lg, record=None: "VIP GANADO")

    def post(url, json, timeout):
        calls.append((url.rsplit("/", 1)[-1], json))
        return _Resp(200, {"ok": True, "result": {"message_id": next(ids)}} if url.endswith("sendMessage") else {"ok": True})

    monkeypatch.setattr(telegram.httpx, "post", post)
    sent = telegram.send_vip_result(SimpleNamespace(), None)
    assert sent == [("-100priv", 11)]  # en el gratis, con los demás resultados a las 10:00 (tg_channel)
    alerts._store_tg(session, "pick:1:2", [*sent, ("-100pub", 12)])
    alerts._store_tg(session, "pick:1:22", [("-100pub", 99)])  # otro pick con clave parecida: no se toca
    assert alerts.drop_telegram(session, "pick:1:2") == 2
    assert [(c, j["chat_id"], j["message_id"]) for c, j in calls[1:]] == [("deleteMessage", "-100priv", 11),
                                                                          ("deleteMessage", "-100pub", 12)]
    assert list(session.scalars(select(AlertSent.key))) == ["tg:pick:1:22:-100pub:99"]

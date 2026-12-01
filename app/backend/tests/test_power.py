from datetime import UTC, datetime, timedelta

from bet321.power import AutoHibernate

T0 = datetime(2026, 11, 29, 10, 40, tzinfo=UTC)
NEXT = T0 + timedelta(hours=3)  # siguiente actualización
m = lambda n: T0 + timedelta(minutes=n)


def _away(auto, until, step=5):
    """Comprobaciones cada 5 min con la pantalla bloqueada; devuelve la última respuesta."""
    got = None
    for n in range(0, until + 1, step):
        got = auto.check(m(n), active=False, busy=False, next_job=NEXT)
    return got


def test_hibernates_after_grace_and_20_min_locked_with_wake_3_min_early():
    auto = AutoHibernate(T0)
    assert _away(auto, 15) is None  # margen tras arrancar y menos de 20 min bloqueado
    assert auto.check(m(20), False, False, NEXT) == NEXT - timedelta(minutes=3)


def test_never_while_someone_uses_the_pc():
    auto = AutoHibernate(T0 - timedelta(hours=1))
    for n in range(0, 300, 5):
        assert auto.check(m(n), active=True, busy=False, next_job=NEXT) is None


def test_short_lock_resets():
    auto = AutoHibernate(T0 - timedelta(hours=1))
    _away(auto, 15)
    auto.check(m(20), active=True, busy=False, next_job=NEXT)  # vuelves y desbloqueas
    for n in range(25, 45, 5):
        assert auto.check(m(n), False, False, NEXT) is None
    assert auto.check(m(45), False, False, NEXT) is not None


def test_stays_on_if_busy_or_job_soon():
    auto = AutoHibernate(T0 - timedelta(hours=1))
    _away(auto, 20)
    assert auto.check(m(25), False, True, NEXT) is None
    assert auto.check(m(30), False, False, m(44)) is None
    assert auto.check(m(35), False, False, None) is None


def test_after_our_wake_no_grace_but_after_manual_wake_grace():
    auto = AutoHibernate(T0 - timedelta(hours=1))
    wake = _away(auto, 20)
    # nuestro despertador: durante la actualización sigue, y al acabar vuelve a hibernar sin esperar
    assert auto.check(wake + timedelta(minutes=4), False, True, wake + timedelta(hours=2)) is None
    assert auto.check(wake + timedelta(minutes=9), False, False, wake + timedelta(hours=2)) is not None
    # lo enciendes tú a otra hora: margen para meter la contraseña
    later = wake + timedelta(hours=1)
    assert auto.check(later, False, False, later + timedelta(hours=3)) is None
    assert auto.check(later + timedelta(minutes=10), False, False, later + timedelta(hours=3)) is None


def test_night_shutdown_only_when_nobody_uses_the_pc(monkeypatch):
    from bet321 import power

    calls = []
    monkeypatch.setattr(power.subprocess, "run", lambda cmd, **k: calls.append(cmd))
    monkeypatch.setattr(power, "user_active", lambda: True)
    power.night_shutdown()
    assert calls == []
    monkeypatch.setattr(power, "user_active", lambda: False)
    power.night_shutdown()
    assert calls == [["shutdown", "/s", "/t", "60"]]

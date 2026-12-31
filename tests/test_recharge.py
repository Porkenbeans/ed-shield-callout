from types import SimpleNamespace

import pytest

from ship_monitor import telemetry
from ship_monitor.journal import ShipMetadata, status_details
from ship_monitor.recharge import ShieldRecharge
from ship_monitor.telemetry import TelemetryController, demo_sample, engine


@pytest.mark.parametrize('hz', [5, 20, 60])
def test_demo_counts_down_to_full_at_different_poll_rates(hz):
    charge = ShieldRecharge()
    for tick in range(66 * hz):
        elapsed = tick / hz
        pct = demo_sample(elapsed)[0] * 100
        eta = charge.update(elapsed, pct, pct > 0)
        if elapsed <= 39 or elapsed >= 60:
            assert eta is None
        elif 40 <= elapsed < 59.5:
            assert abs(eta - (60 - elapsed)) <= 0.51
        if 31 <= elapsed <= 37:
            assert not charge.online


def test_rate_handles_stepped_gains_and_restarts_after_damage_or_a_pause():
    charge = ShieldRecharge()
    for n in range(81):
        eta = charge.update(n / 10, 40 + n // 10, None)
    assert eta == 52
    assert charge.update(8.05, 46, None) is None
    assert not charge.recharging
    assert charge.update(8.1, 61, None) is None  # one sudden gain is not a rate
    for n in range(1, 11):
        eta = charge.update(8.1 + n / 2, 61 + n, None)
    assert eta == 14 or eta == 15
    assert charge.update(14.7, 71, None) is None
    assert not charge.recharging
    assert charge.update(15, 100, None) is None


def test_rebuild_is_not_an_active_shield_and_a_missing_flag_is_not_restoration():
    charge = ShieldRecharge()
    for t, pct in enumerate([0, 10, 20, 30, 40]):
        assert charge.update(t, pct, False if not t else None) is None
        assert not charge.online and not charge.recharging
    assert charge.update(5, 50, True) is None
    assert charge.online
    for t in range(6, 11):
        eta = charge.update(t, 50 + (t - 5) * 0.02, True)
    assert eta == 2495  # slow online regen; broken-shield rate is excluded


def test_percentage_fallback_resists_near_zero_chatter_and_noise():
    charge = ShieldRecharge()
    for t, pct in enumerate([0, 0.04, 0.08, 0.2, 0.01, 0.4]):
        assert charge.update(t, pct, None) is None and not charge.online
    assert charge.update(6, 1, None) is None and charge.online
    for t in range(7, 25):
        assert charge.update(t, 1 + (t % 2) * 0.001, None) is None


@pytest.mark.parametrize('change', ['entity', 'ident', 'capacity', 'gap', 'reconnect'])
def test_estimate_never_crosses_ship_or_reader_boundaries(monkeypatch, change):
    now = 100.0
    monkeypatch.setattr(telemetry, 'time', SimpleNamespace(monotonic=lambda: now, time=lambda: now))
    monitor = TelemetryController(SimpleNamespace(set_live=lambda _: None))
    meta = ShipMetadata()

    def send(level, entity=1, capacity=1000):
        sample = engine.ShieldSample(level / 100, 1, capacity, None, entity, 1, now)
        monitor._publish(sample, meta, status_details(None, 0), demo=False, generation=0, shields_up=True)
        return monitor.snapshot()

    for i in range(9):
        now += 0.5
        previous = send(42 + i)
    assert previous['shield_eta_s'] == 25
    if change == 'ident':
        meta.apply({'event': 'SetUserShipName', 'ShipIdent': 'NEW'})
    elif change == 'reconnect':
        monitor._waiting('waiting', 'Reconnecting', 0)
    elif change == 'gap':
        now += 2
        stale = monitor.snapshot()
        assert stale['mode'] == 'stale' and stale['shield_eta_s'] is None and stale['shield_online'] is None
    now += 0.5
    current = send(51, 2 if change == 'entity' else 1, 1400 if change == 'capacity' else 1000)
    assert current['shield_eta_s'] is None and not current['shield_recharging']
    assert current['shield_epoch'] != previous['shield_epoch']

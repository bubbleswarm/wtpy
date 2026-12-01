"""健康指标契约：名称、计数、状态判定。"""

from __future__ import annotations

import pytest

from wtpy.apps.EltdxCommon import (
    HEALTH_COUNTERS,
    HEALTH_GAUGES,
    HEALTH_SCHEMA,
    HEALTH_STALE_AFTER_SEC,
    HEALTH_STATUS_DEGRADED,
    HEALTH_STATUS_FAILED,
    HEALTH_STATUS_OK,
    HEALTH_STATUS_STALE,
    EltdxRecordError,
    HealthMetrics,
)


def test_metric_names_are_frozen():
    assert HEALTH_COUNTERS == (
        "ticks_received",
        "ticks_pushed",
        "ticks_dropped_duplicate",
        "ticks_dropped_invalid",
        "push_gaps",
        "snapshots_resynced",
        "reconnects",
        "callback_errors",
        "record_errors",
        "subscribe_rebuilds",
    )
    assert HEALTH_GAUGES == (
        "worker_running",
        "last_tick_wall_ts",
        "last_push_wall_ts",
        "last_quote_action_date",
        "last_quote_action_time",
        "subscribed_codes",
        "connections",
        "dedupe_entries",
    )
    assert HEALTH_SCHEMA == "eltdx.health.v1"


def _metrics(now):
    return HealthMetrics(clock=lambda: now[0])


def test_status_transitions_are_deterministic():
    now = [1000.0]
    metrics = _metrics(now)
    assert metrics.status() == HEALTH_STATUS_FAILED

    metrics.mark_running(True)
    assert metrics.status() == HEALTH_STATUS_STALE

    metrics.mark_tick(action_date=20261127, action_time=93001000)
    assert metrics.status() == HEALTH_STATUS_OK
    assert metrics.gauge("last_quote_action_date") == 20261127.0
    assert metrics.gauge("last_quote_action_time") == 93001000.0

    now[0] += HEALTH_STALE_AFTER_SEC + 1
    assert metrics.status() == HEALTH_STATUS_STALE

    now[0] = 1000.0
    metrics.mark_tick()
    metrics.incr("reconnects")
    assert metrics.status() == HEALTH_STATUS_DEGRADED

    metrics.mark_running(False)
    assert metrics.status() == HEALTH_STATUS_FAILED


def test_disabled_metrics_never_report_healthy():
    metrics = HealthMetrics(enabled=False, clock=lambda: 0.0)
    metrics.mark_running(True)
    metrics.mark_tick()
    assert metrics.status() == HEALTH_STATUS_FAILED


def test_snapshot_shape_and_counters():
    metrics = HealthMetrics(clock=lambda: 0.0)
    metrics.incr("ticks_received", 3)
    metrics.incr("ticks_pushed", 2)
    metrics.set_gauge("subscribed_codes", 10)
    snapshot = metrics.snapshot()
    assert set(snapshot) == {"schema", "counters", "gauges"}
    assert snapshot["counters"]["ticks_received"] == 3
    assert snapshot["counters"]["ticks_pushed"] == 2
    assert snapshot["gauges"]["subscribed_codes"] == 10.0
    health = metrics.health()
    assert health["status"] == HEALTH_STATUS_FAILED
    assert set(health) == {"schema", "status", "counters", "gauges"}


def test_unknown_metric_names_are_rejected():
    metrics = HealthMetrics(clock=lambda: 0.0)
    with pytest.raises(EltdxRecordError):
        metrics.incr("ticks_pushed_total")
    with pytest.raises(EltdxRecordError):
        metrics.set_gauge("last_tick", 1.0)

"""Regression tests for wtpy.monitor.PushSvr broadcasts on a real uvicorn loop.

These tests run a real uvicorn server with real websockets clients, so a
broadcast has to be delivered from the background worker thread onto the event
loop that owns the connections (no temporary loop may be created).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
import threading

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from pushsvr_testlib import (
    PUSHSVR_SOURCE,
    StalledConnection,
    assert_silent,
    await_until,
    forbid_private_loop_use,
    has_connection,
    recv_json,
    wait_until,
)

pytestmark = pytest.mark.timeout(180)


def test_multi_client_groupid_filter_and_json_protocol(harness):
    """Fan-out to several real clients, group filtering, heartbeat and subscribe."""

    async def scenario():
        alice = await harness.connect("alice", "G1")
        bob = await harness.connect("bob", "G1")
        carol = await harness.connect("carol", "G2")
        dave = await harness.connect("dave", None)  # no group: receives every group log
        erin = await harness.connect("erin", "G2")
        await await_until(lambda: harness.connection_count() == 5, message="clients were not registered")

        # heartbeat protocol is unchanged
        await dave.send(json.dumps({"type": "heartbeat"}))
        assert await recv_json(dave) == {"type": "heartbeat", "message": "pong"}

        # subscribe echoes the request and moves the connection into the group
        await carol.send(json.dumps({"type": "subscribe", "groupid": "G1"}))
        assert await recv_json(carol) == {"type": "subscribe", "groupid": "G1"}
        await await_until(
            lambda: harness.svr.active_connections[2].session.get("groupid") == "G1",
            message="subscribe did not update the session group",
        )

        # group log reaches exactly the G1 members plus the ungrouped connection
        harness.svr.notifyGrpLog("G1", "strategy", 1700000000, "hello G1")
        expected_log = {
            "type": "gplog",
            "groupid": "G1",
            "tag": "strategy",
            "time": 1700000000,
            "message": "hello G1",
        }
        for ws in (alice, bob, carol, dave):
            assert await recv_json(ws) == expected_log
        await assert_silent(erin)  # still in G2: strictly filtered out

        # a G2 log reaches the G2 member and the ungrouped connection only
        harness.svr.notifyGrpLog("G2", "strategy", 1700000001, "hello G2")
        for ws in (erin, dave):
            assert (await recv_json(ws))["message"] == "hello G2"
        await assert_silent(alice)

        # event/channel events are group-scoped as well (carol now belongs to G1)
        harness.svr.notifyGrpEvt("G1", "start")
        expected_evt = {"type": "gpevt", "groupid": "G1", "evttype": "start"}
        for ws in (alice, bob, carol, dave):
            assert await recv_json(ws) == expected_evt
        await assert_silent(erin)

        harness.svr.notifyGrpChnlEvt("G1", "chan1", "order", {"id": 7})
        expected_chnl = {
            "type": "chnlevt",
            "groupid": "G1",
            "channel": "chan1",
            "data": {"id": 7},
            "evttype": "order",
        }
        for ws in (alice, bob, carol, dave):
            assert await recv_json(ws) == expected_chnl
        await assert_silent(erin)

    asyncio.run(scenario())


def test_group_events_are_isolated_for_every_message_type(harness):
    """gplog/gpevt/chnlevt all honour groupid; a missing groupid still broadcasts to all."""

    async def scenario():
        g1_a = await harness.connect("alice", "G1")
        g1_b = await harness.connect("bob", "G1")
        g2_a = await harness.connect("carol", "G2")
        g2_b = await harness.connect("dave", "G2")
        ungrouped = await harness.connect("erin", None)  # never subscribed to a group
        await await_until(lambda: harness.connection_count() == 5, message="clients were not registered")

        # 1) group log: G1 only, plus the ungrouped connection (unchanged semantics)
        harness.svr.notifyGrpLog("G1", "strategy", 100, "log for G1")
        for ws in (g1_a, g1_b, ungrouped):
            assert (await recv_json(ws))["message"] == "log for G1"
        await assert_silent(g2_a, timeout=0.3)
        await assert_silent(g2_b, timeout=0.3)

        # 2) group event: G1 only
        harness.svr.notifyGrpEvt("G1", "start")
        expected_evt = {"type": "gpevt", "groupid": "G1", "evttype": "start"}
        for ws in (g1_a, g1_b, ungrouped):
            assert await recv_json(ws) == expected_evt
        await assert_silent(g2_a, timeout=0.3)
        await assert_silent(g2_b, timeout=0.3)

        # 3) channel event: G1 only
        harness.svr.notifyGrpChnlEvt("G1", "chan1", "order", {"id": 11})
        expected_chnl = {
            "type": "chnlevt",
            "groupid": "G1",
            "channel": "chan1",
            "data": {"id": 11},
            "evttype": "order",
        }
        for ws in (g1_a, g1_b, ungrouped):
            assert await recv_json(ws) == expected_chnl
        await assert_silent(g2_a, timeout=0.3)
        await assert_silent(g2_b, timeout=0.3)

        # 4) the other group is isolated symmetrically
        harness.svr.notifyGrpLog("G2", "strategy", 200, "log for G2")
        for ws in (g2_a, g2_b, ungrouped):
            assert (await recv_json(ws))["message"] == "log for G2"
        await assert_silent(g1_a, timeout=0.3)
        await assert_silent(g1_b, timeout=0.3)

        harness.svr.notifyGrpEvt("G2", "stop")
        for ws in (g2_a, g2_b, ungrouped):
            assert (await recv_json(ws))["evttype"] == "stop"
        await assert_silent(g1_a, timeout=0.3)
        await assert_silent(g1_b, timeout=0.3)

        harness.svr.notifyGrpChnlEvt("G2", "chan2", "trade", {"id": 22})
        for ws in (g2_a, g2_b, ungrouped):
            assert (await recv_json(ws))["data"] == {"id": 22}
        await assert_silent(g1_a, timeout=0.3)
        await assert_silent(g1_b, timeout=0.3)

        # 5) legacy worker messages without a groupid key must still reach everyone
        with harness.svr.mutex:
            harness.svr.messages.append({"type": "gpevt", "evttype": "legacy"})
            harness.svr.messages.append(
                {"type": "chnlevt", "channel": "chan3", "data": {"id": 33}, "evttype": "notify"}
            )
        everyone = (g1_a, g1_b, g2_a, g2_b, ungrouped)
        for ws in everyone:
            assert await recv_json(ws) == {"type": "gpevt", "evttype": "legacy"}
        for ws in everyone:
            assert await recv_json(ws) == {
                "type": "chnlevt",
                "channel": "chan3",
                "data": {"id": 33},
                "evttype": "notify",
            }

    asyncio.run(scenario())


def test_subscribe_normalizes_groupid_types(harness):
    """Numeric subscribe ids match string server ids; None/"" stay unsubscribed."""

    async def scenario():
        numeric = await harness.connect("numeric", None)
        text = await harness.connect("text", None)
        other = await harness.connect("other", "2")
        lazy = await harness.connect("lazy", None)
        await await_until(lambda: harness.connection_count() == 4, message="clients were not registered")
        numeric_srv, text_srv, other_srv, lazy_srv = list(harness.svr.active_connections)

        # a JSON number must be stored as the string the server side emits
        await numeric.send(json.dumps({"type": "subscribe", "groupid": 1}))
        assert await recv_json(numeric) == {"type": "subscribe", "groupid": 1}
        await await_until(
            lambda: numeric_srv.session.get("groupid") == "1",
            timeout=5,
            message="numeric groupid was not normalized to str",
        )
        assert isinstance(numeric_srv.session.get("groupid"), str)

        await text.send(json.dumps({"type": "subscribe", "groupid": "1"}))
        assert await recv_json(text) == {"type": "subscribe", "groupid": "1"}
        await await_until(
            lambda: text_srv.session.get("groupid") == "1",
            message="string groupid was not stored",
        )

        # None and "" are invalid: the connection keeps its state (here: unsubscribed)
        await lazy.send(json.dumps({"type": "subscribe", "groupid": None}))
        assert await recv_json(lazy) == {"type": "subscribe", "groupid": None}
        await lazy.send(json.dumps({"type": "subscribe", "groupid": ""}))
        assert await recv_json(lazy) == {"type": "subscribe", "groupid": ""}
        assert "groupid" not in lazy_srv.session

        # server-side group "1" reaches both subscribers and the unsubscribed client
        harness.svr.notifyGrpEvt("1", "start")
        expected_evt = {"type": "gpevt", "groupid": "1", "evttype": "start"}
        for ws in (numeric, text, lazy):
            assert await recv_json(ws) == expected_evt
        await assert_silent(other, timeout=0.3)

        harness.svr.notifyGrpLog("1", "strategy", 300, "group one")
        for ws in (numeric, text, lazy):
            assert (await recv_json(ws))["message"] == "group one"
        await assert_silent(other, timeout=0.3)

        harness.svr.notifyGrpChnlEvt("1", "chan1", "order", {"id": 41})
        for ws in (numeric, text, lazy):
            assert (await recv_json(ws))["data"] == {"id": 41}
        await assert_silent(other, timeout=0.3)

        # an invalid value must not clear an existing subscription
        await text.send(json.dumps({"type": "subscribe", "groupid": None}))
        assert await recv_json(text) == {"type": "subscribe", "groupid": None}
        await await_until(
            lambda: text_srv.session.get("groupid") == "1",
            message="invalid groupid cleared an existing subscription",
        )

        harness.svr.notifyGrpEvt("2", "stop")
        for ws in (lazy, other):
            assert (await recv_json(ws))["evttype"] == "stop"
        await assert_silent(numeric, timeout=0.3)
        await assert_silent(text, timeout=0.3)

    asyncio.run(scenario())


def test_background_notify_without_clients_never_creates_loop(harness, monkeypatch):
    """Idle notify* calls must be dropped without any loop juggling."""

    violations = forbid_private_loop_use(monkeypatch)
    assert harness.svr.ready is True
    assert harness.connection_count() == 0

    # real uvicorn loop is running, but no target connection exists
    harness.svr.notifyGrpLog("G1", "tag", 1, "nobody is listening")
    harness.svr.notifyGrpEvt("G1", "start")
    harness.svr.notifyGrpChnlEvt("G1", "chan", "order", {"id": 1})
    wait_until(lambda: harness.svr.messages == [], message="worker did not drain the notifications")

    # an explicit broadcast without connections is a no-op as well
    harness.svr.broadcast({"type": "gpevt", "groupid": "G1", "evttype": "start"})
    harness.svr.broadcast({"type": "gplog", "groupid": "G1", "tag": "t", "time": 0, "message": "m"}, "G1")

    assert harness.svr.worker.is_alive(), "broadcast without connections killed the worker"
    assert violations == [], "asyncio private loop APIs were used from PushSvr: {}".format(violations)
    assert harness.logger.errors() == []


def test_source_uses_only_the_captured_server_loop():
    """Static guard: the temporary-loop implementation must not come back."""

    with open(PUSHSVR_SOURCE, encoding="utf-8") as handle:
        source = handle.read()

    for forbidden in (
        "new_event_loop",
        "run_until_complete",
        "get_event_loop",
        "set_event_loop",
        "asyncio.run(",
    ):
        assert forbidden not in source, "PushSvr must not use {}".format(forbidden)
    assert "get_running_loop" in source
    assert "run_coroutine_threadsafe" in source


def test_disconnect_removes_only_the_closed_connection(harness):
    """A closed connection is dropped and its peers keep receiving pushes."""

    async def scenario():
        alice = await harness.connect("alice", "G1")
        bob = await harness.connect("bob", "G1")
        carol = await harness.connect("carol", "G1")
        await await_until(lambda: harness.connection_count() == 3, message="clients were not registered")
        # server-side websockets, in registration order (alice, bob, carol)
        alice_srv, bob_srv, carol_srv = list(harness.svr.active_connections)

        await alice.close()
        await await_until(
            lambda: harness.connection_count() == 2,
            message="the disconnected client was not removed",
        )
        connections = list(harness.svr.active_connections)
        assert not has_connection(connections, alice_srv)
        assert has_connection(connections, bob_srv) and has_connection(connections, carol_srv)

        harness.svr.notifyGrpLog("G1", "strategy", 1700000002, "after disconnect")
        for ws in (bob, carol):
            assert (await recv_json(ws))["message"] == "after disconnect"

    asyncio.run(scenario())


def test_abrupt_transport_loss_is_cleaned_up(harness):
    """A dropped TCP connection is removed without breaking the fan-out."""

    async def scenario():
        alice = await harness.connect("alice", None)
        bob = await harness.connect("bob", None)
        await await_until(lambda: harness.connection_count() == 2, message="clients were not registered")
        alice_srv, bob_srv = list(harness.svr.active_connections)

        transport = getattr(alice, "transport", None)
        assert transport is not None, "websockets client does not expose its transport"
        transport.abort()

        await await_until(
            lambda: harness.connection_count() == 1,
            message="the aborted connection was not removed",
        )
        assert not has_connection(harness.svr.active_connections, alice_srv)
        assert has_connection(harness.svr.active_connections, bob_srv)

        harness.svr.notifyGrpEvt("", "start")
        assert (await recv_json(bob))["type"] == "gpevt"

    asyncio.run(scenario())


def test_unresponsive_client_is_dropped_without_blocking_worker(harness):
    """A send that never completes is timed out, logged and cleaned up."""

    async def scenario():
        fast = await harness.connect("fast", None)
        await await_until(lambda: harness.connection_count() == 1, message="client was not registered")

        stalled = StalledConnection()
        with harness.svr.lock:
            harness.svr.active_connections.append(stalled)
        harness.svr.send_timeout = 0.3
        try:
            harness.svr.notifyGrpEvt("", "start")
            assert (await recv_json(fast))["type"] == "gpevt", "healthy client did not receive the broadcast"

            await await_until(
                lambda: not has_connection(harness.svr.active_connections, stalled),
                message="the unresponsive connection was not dropped",
            )
            assert any("timeout" in error for error in harness.logger.errors()), harness.logger.errors()

            # the worker survived and still pushes to healthy clients
            harness.svr.notifyGrpLog("", "tag", 9, "worker still alive")
            assert (await recv_json(fast))["message"] == "worker still alive"
        finally:
            harness.svr.send_timeout = 5.0
            with harness.svr.lock:
                harness.svr.active_connections = [
                    conn for conn in harness.svr.active_connections if conn is not stalled
                ]

    asyncio.run(scenario())
    assert harness.svr.worker.is_alive()


def test_slow_reader_does_not_stall_fan_out(harness):
    """A real client that stops reading must not block delivery to the others."""

    async def scenario():
        fast = await harness.connect("fast", None)
        slow = await harness.connect("slow", None)
        await await_until(lambda: harness.connection_count() == 2, message="clients were not registered")
        harness.svr.send_timeout = 0.5
        try:
            payload = "x" * (256 * 1024)
            for index in range(5):
                harness.svr.notifyGrpLog("", "tag", index, payload)

            received = [await recv_json(fast, timeout=30) for _ in range(5)]
            assert [message["time"] for message in received] == list(range(5))
            assert harness.svr.worker.is_alive()
        finally:
            harness.svr.send_timeout = 5.0
            await slow.close()

    asyncio.run(scenario())


def test_worker_and_loop_lifecycle_leaves_no_leaks(harness):
    """The worker targets the server loop, stops cleanly and leaks no threads."""

    client_loops = []

    async def scenario():
        client_loops.append(asyncio.get_running_loop())
        ws = await harness.connect("alice", None)
        harness.svr.notifyGrpEvt("", "start")
        assert (await recv_json(ws))["type"] == "gpevt"
        await ws.close()

    asyncio.run(scenario())

    server_loop = harness.svr.server_loop
    assert server_loop is not None, "the server loop was not captured in the async connection path"
    assert server_loop is not client_loops[0], "the captured loop is not the uvicorn server loop"
    assert server_loop.is_running()

    baseline_threads = {thread.ident for thread in threading.enumerate()}
    assert harness.svr.worker is not None and harness.svr.worker.is_alive()

    harness.stop()

    wait_until(lambda: not harness.svr.worker.is_alive(), message="push worker did not stop")
    wait_until(lambda: not harness._thread.is_alive(), message="uvicorn thread did not stop")
    wait_until(lambda: server_loop.is_closed(), message="the server loop was not closed by uvicorn")

    leaked = {thread.ident for thread in threading.enumerate()} - baseline_threads
    assert not leaked, "leaked thread(s): {}".format(
        [thread.name for thread in threading.enumerate() if thread.ident in leaked]
    )

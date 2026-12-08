import threading

from athena.core.events import AthenaEvent, EventBus, EventType


def test_event_types_and_athena_event_defaults() -> None:
    assert {e.value for e in EventType} == {
        "agent_started",
        "tool_call_requested",
        "approval_required",
        "tool_execution_started",
        "tool_execution_completed",
        "artifact_created",
        "verification_completed",
        "agent_completed",
        "agent_failed",
    }
    evt = AthenaEvent(event_type=EventType.AGENT_STARTED, run_id="run_1", payload={"task": "x"})
    assert evt.event_id
    assert evt.run_id == "run_1"
    assert evt.payload == {"task": "x"}


def test_event_bus_callback_and_queue_filtering_and_unsubscribe() -> None:
    bus = EventBus()
    received_cb: list[AthenaEvent] = []

    cb_id = bus.subscribe(
        received_cb.append,
        event_types=[EventType.AGENT_STARTED, EventType.AGENT_COMPLETED],
    )
    q_id, evt_queue = bus.subscribe_queue()

    bus.publish(AthenaEvent(event_type=EventType.AGENT_STARTED, run_id="r1"))
    bus.publish(AthenaEvent(event_type=EventType.TOOL_CALL_REQUESTED, run_id="r1"))
    bus.publish(AthenaEvent(event_type=EventType.AGENT_COMPLETED, run_id="r1"))

    assert [e.event_type for e in received_cb] == [
        EventType.AGENT_STARTED,
        EventType.AGENT_COMPLETED,
    ]
    queued = [evt_queue.get_nowait(), evt_queue.get_nowait(), evt_queue.get_nowait()]
    assert [e.event_type for e in queued] == [
        EventType.AGENT_STARTED,
        EventType.TOOL_CALL_REQUESTED,
        EventType.AGENT_COMPLETED,
    ]

    assert bus.unsubscribe(cb_id) is True
    assert bus.unsubscribe(cb_id) is False
    assert bus.unsubscribe(q_id) is True

    bus.publish(AthenaEvent(event_type=EventType.AGENT_FAILED, run_id="r1"))
    assert len(received_cb) == 2
    assert evt_queue.empty()


def test_event_bus_bounded_queue_and_thread_safety() -> None:
    bus = EventBus()
    _, bounded_q = bus.subscribe_queue(maxsize=1)
    _, full_q = bus.subscribe_queue()

    # Publishing from multiple threads must not drop unbounded queue events or raise on full bounded queue.
    def worker(worker_idx: int) -> None:
        for step in range(25):
            bus.publish(
                AthenaEvent(
                    event_type=EventType.ARTIFACT_CREATED,
                    run_id=f"w{worker_idx}",
                    payload={"step": step},
                )
            )

    threads = [threading.Thread(target=worker, args=(idx,)) for idx in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert bounded_q.qsize() == 1
    assert full_q.qsize() == 100

    bus.clear()
    bus.publish(AthenaEvent(event_type=EventType.AGENT_COMPLETED))
    assert full_q.qsize() == 100

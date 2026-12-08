import queue
from typing import Any

from PySide6.QtCore import QThread, Signal

from athena.core.events import AthenaEvent, EventBus
from athena.desktop.services.agent_service import AgentService
from athena.sandbox import ProjectWorkspace


class EventBusBridge(QThread):
    """Bridges thread-safe EventBus queue messages to Qt signals without blocking UI."""

    event_received = Signal(object)

    def __init__(self, event_bus: EventBus, parent=None) -> None:
        super().__init__(parent)
        self._event_bus = event_bus
        self._sub_id, self._queue = self._event_bus.subscribe_queue()
        self._running = True

    def run(self) -> None:
        while self._running and not self.isInterruptionRequested():
            try:
                event: AthenaEvent = self._queue.get(timeout=0.1)
            except queue.Empty:
                continue
            self.event_received.emit(event)

    def stop(self) -> None:
        self._running = False
        self.requestInterruption()
        self._event_bus.unsubscribe(self._sub_id)
        self.wait(1000)


class AgentWorker(QThread):
    """Executes AgentService start/resume turns off the Qt main thread."""

    result_ready = Signal(object)
    error_occurred = Signal(str)

    def __init__(
        self,
        service: AgentService,
        project: ProjectWorkspace,
        *,
        prompt: str | None = None,
        resume_value: Any = None,
        thread_id: str | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._project = project
        self._prompt = prompt
        self._resume_value = resume_value
        self._thread_id = thread_id

    def run(self) -> None:
        try:
            if self._prompt is not None:
                result = self._service.start_task(
                    self._project,
                    self._prompt,
                    thread_id=self._thread_id,
                )
            else:
                if not self._thread_id:
                    raise ValueError("thread_id is required when resuming a task.")
                result = self._service.resume_task(
                    self._project,
                    self._resume_value,
                    thread_id=self._thread_id,
                )
            self.result_ready.emit(result)
        except Exception as exc:
            self.error_occurred.emit(str(exc))

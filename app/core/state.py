"""Application state machine (Qt-free so it can be unit-tested)."""

from __future__ import annotations

from enum import Enum


class AppState(Enum):
    IDLE = "idle"
    RECORDING = "recording"
    PROCESSING = "processing"
    RESULT = "result"        # recognition completed, text ready for review / editing
    ERROR = "error"


_ALLOWED: dict[AppState, set[AppState]] = {
    AppState.IDLE: {AppState.RECORDING, AppState.ERROR, AppState.IDLE},
    AppState.RECORDING: {AppState.PROCESSING, AppState.IDLE, AppState.ERROR},
    AppState.PROCESSING: {AppState.RESULT, AppState.IDLE, AppState.ERROR},
    AppState.RESULT: {AppState.RECORDING, AppState.IDLE, AppState.ERROR, AppState.RESULT},
    AppState.ERROR: {AppState.RECORDING, AppState.IDLE, AppState.ERROR, AppState.RESULT},
}


class InvalidTransition(RuntimeError):
    pass


class StateMachine:
    def __init__(self):
        self.state = AppState.IDLE
        self.history: list[AppState] = [AppState.IDLE]

    def can(self, new: AppState) -> bool:
        return new in _ALLOWED[self.state]

    def to(self, new: AppState) -> AppState:
        if not self.can(new):
            raise InvalidTransition(f"{self.state.value} → {new.value} is not allowed")
        self.state = new
        self.history.append(new)
        return new

    # convenience predicates used by the controller
    @property
    def can_start_recording(self) -> bool:
        return self.state in (AppState.IDLE, AppState.RESULT, AppState.ERROR)

    @property
    def can_insert(self) -> bool:
        return self.state in (AppState.RESULT, AppState.ERROR)

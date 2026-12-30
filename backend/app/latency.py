"""Content-free timings scoped to one Telegram attempt or one assistant call."""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
import json
import logging
from time import monotonic_ns

_LOG = logging.getLogger(__name__)
_LOG.setLevel(logging.INFO)
_LOCAL = ('queue', 'download', 'stt', 'api', 'render', 'send')
_NESTED = ('decode', 'load', 'infer', 'stt_http', 'llm', 'tool')
_VOICE_ERRORS = ('disabled', 'limit', 'empty', 'busy', 'timeout', 'unavailable', 'invalid_audio',
                 'uncertain', 'auth', 'credit', 'rate_limit', 'rejected', 'redirect', 'invalid_response')
_OUTCOMES = ('ok', 'preview', 'clarification', 'error', 'timeout', 'uncertain', 'cancelled')
_ASSISTANT_ERRORS = ('no_key', 'model_unavailable', 'rate_limit', 'timeout', 'transport', 'invalid_frame',
                     'provider_error', 'call_limit', 'tool_limit', 'context_limit', 'message_limit',
                     'invalid_history', 'internal_error', 'invalid_tool_arguments', 'tool_not_available',
                     'tool_failed', 'read_unavailable')
_current = ContextVar('timing', default=None)


@dataclass
class Timing:
    start: int
    outcome: str = 'ok'
    totals: dict[str, int] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    intervals: list[tuple[int, int]] = field(default_factory=list)
    missing: set[str] = field(default_factory=set)
    pre_poll_age_ms: float | None = None
    assistant_error: str | None = None
    voice_error: str | None = None
    audio_ms: float | None = None

    generations: list[dict] = field(default_factory=list)
    post_count: int = 0
    cycle_count: int = 0
    continuation_messages: int = 0

    def summary(self, end_ns: int) -> dict:
        covered = 0
        cursor = self.start
        for start, end in sorted(self.intervals):
            covered += max(0, end - max(start, cursor))
            cursor = max(cursor, end)
        total = end_ns - self.start
        row = dict(schema=1, outcome=self.outcome, total_ms=total / 1e6, other_ms=(total - covered) / 1e6,
                   pre_poll_age_ms=self.pre_poll_age_ms)
        if self.assistant_error is not None:
            row['assistant_error'] = self.assistant_error
        if self.voice_error is not None:
            row['voice_error'] = self.voice_error
        if self.audio_ms is not None:
            row['audio_ms'] = self.audio_ms
        for stage in _LOCAL + _NESTED:
            unavailable = stage in ('decode', 'load', 'infer') and 'stt' in self.counts and stage not in self.counts
            known = stage not in self.missing and not unavailable
            row[stage + '_count'] = self.counts.get(stage, 0) if known else None
            row[stage + '_ms'] = self.totals[stage] / 1e6 if known and stage in self.totals else None
        return row

    def emit_generations(self) -> None:
        # Default uvicorn config attaches a handler only to its own logger hierarchy.
        logger = _LOG if _LOG.hasHandlers() else logging.getLogger("uvicorn.error")
        logger.info("LIFEOS_GENERATIONS %s", json.dumps(dict(
            schema=1, cycle_count=self.cycle_count, post_count=self.post_count,
            generations=self.generations,
        ), separators=(",", ":")))

    def emit(self, kind: str) -> None:
        if 'queue' in self.counts and kind in ('voice', 'text', 'other', 'callback'):
            _LOG.info('LIFEOS_LATENCY %s', json.dumps(dict(self.summary(monotonic_ns()), kind=kind)))


@contextmanager
def capture(start_ns: int):
    timing = Timing(start_ns)
    token = _current.set(timing)
    try:
        yield timing
    finally:
        _current.reset(token)


def model_attempt(*, new_cycle: bool, continuation_messages: int) -> None:
    timing = _current.get()
    if timing:
        if new_cycle:
            timing.cycle_count = min(timing.cycle_count + 1, 1_000_000)
        timing.continuation_messages = continuation_messages


def _tokens(value):
    return value if type(value) is int and 0 <= value <= 1_000_000_000 else None


def record_generation(*, prompt_tokens: int | None, completion_tokens: int | None,
                      ttft_ms: float | None, elapsed_ms: float, outcome: str,
                      payload=None, payload_bytes=0, requested_model=None, model=None, provider=None) -> None:
    timing = _current.get()
    if timing is None:
        return
    timing.post_count = min(timing.post_count + 1, 1_000_000)
    if len(timing.generations) >= 64:
        return
    payload = payload or {}
    messages = payload.get("messages", [])
    user = max((i for i, m in enumerate(messages) if m.get("role") == "user"), default=0)
    prior = messages[1:user]
    split = min(len(prior), timing.continuation_messages)

    def size(items):
        return len(json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode()) if items else 0

    timing.generations.append(dict(
        requested_model=requested_model, model=model, provider=provider,
        prompt_tokens=_tokens(prompt_tokens), completion_tokens=_tokens(completion_tokens),
        ttft_ms=ttft_ms, elapsed_ms=elapsed_ms,
        outcome=outcome if outcome in _ASSISTANT_ERRORS + ("ok", "cancelled") else "unknown",
        payload_bytes=payload_bytes, tools_bytes=size(payload.get("tools")),
        system_bytes=size([m for m in messages if m.get("role") == "system"]),
        history_bytes=size(prior[split:]), continuation_bytes=size(prior[:split]),
        tool_results_bytes=size([m for m in messages if m.get("role") == "tool"]),
    ))


def mark(outcome: str) -> None:
    timing = _current.get()
    if timing and outcome in _OUTCOMES and _OUTCOMES.index(outcome) >= _OUTCOMES.index(timing.outcome):
        timing.outcome = outcome


def assistant_failure(code: str | None) -> None:
    timing = _current.get()
    if timing:
        timing.assistant_error = code if code in _ASSISTANT_ERRORS else 'unknown'


def voice_failure(code: str) -> None:
    timing = _current.get()
    if timing:
        timing.voice_error = code if code in _VOICE_ERRORS else 'unknown'
        mark(code if code in ('uncertain', 'timeout') else 'error')


def voice_duration(milliseconds: float) -> None:
    timing = _current.get()
    if timing:
        timing.audio_ms = milliseconds


def record(stage: str, ns: int, count: int = 1) -> None:
    timing = _current.get()
    if timing and stage in _LOCAL + _NESTED:
        timing.totals[stage] = timing.totals.get(stage, 0) + ns
        timing.counts[stage] = timing.counts.get(stage, 0) + count


def admit(end: int) -> None:
    timing = _current.get()
    if timing:
        timing.intervals.append((timing.start, end))
        record('queue', end - timing.start)


@contextmanager
def span(stage: str):
    timing = _current.get()
    if timing is None:
        yield
        return
    start = monotonic_ns()
    try:
        yield
    finally:
        end = monotonic_ns()
        record(stage, end - start)
        if stage in _LOCAL:
            timing.intervals.append((start, end))


def agent_header(timing: Timing) -> str:
    fields = ['1']
    for stage in ('llm', 'tool'):
        fields.extend((str(timing.totals.get(stage, 0)), str(timing.counts.get(stage, 0))))
    return ','.join(fields)


def read_agent_header(value: str | None) -> None:
    timing = _current.get()
    if timing is None:
        return
    parts = value.split(',') if value and len(value) <= 96 and value.isascii() else []
    if len(parts) != 5 or parts[0] != '1' or any(not p.isdigit() or len(p) > 18 for p in parts):
        timing.missing.update(('llm', 'tool'))
        return
    record('llm', int(parts[1]), int(parts[2]))
    record('tool', int(parts[3]), int(parts[4]))

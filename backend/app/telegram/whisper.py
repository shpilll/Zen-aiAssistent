"""Local multilingual Whisper in a subprocess so inference can be cancelled."""

import asyncio
from contextlib import suppress
import json
import os
from pathlib import Path
import sys

from app import latency
from app.telegram.voice import MAX_SECONDS, MAX_TRANSCRIPT, VoiceError


SAMPLE_RATE = 16_000
_CREDENTIALS = {'TELEGRAM_BOT_TOKEN', 'LIFEOS_OWNER_TOKEN', 'OPENROUTER_API_KEY', 'POSTGRES_PASSWORD'}


_REQUEST_LIMIT = 4096
_RESPONSE_LIMIT = 65536


def _encode(fields: list, limit: int) -> bytes:
    frame = json.dumps(fields, ensure_ascii=False, separators=(',', ':')).encode('utf-8') + b'\n'
    if len(frame) > limit:
        raise VoiceError('unavailable')
    return frame


def _parse(frame: bytes, limit: int) -> list:
    if len(frame) > limit or not frame.endswith(b'\n') or frame.count(b'\n') != 1:
        raise VoiceError('unavailable')
    try:
        fields = json.loads(frame.decode('utf-8'))
    except (ValueError, RecursionError):
        raise VoiceError('unavailable') from None
    if not isinstance(fields, list) or not fields or type(fields[0]) is not int or fields[0] != 1:
        raise VoiceError('unavailable')
    return fields


def _read_result(frame: bytes) -> str:
    fields = _parse(frame, _RESPONSE_LIMIT)
    if fields == [1, 'limit']:
        raise VoiceError('limit')
    if len(fields) != 7 or fields[1] != 'ok':
        raise VoiceError('unavailable')
    _, _, decode, load, count, infer, text = fields
    if (any(type(ns) is not int or not 0 <= ns < 10**18 for ns in (decode, load, infer))
            or type(count) is not int or count not in (0, 1) or (count == 0 and load != 0)
            or not isinstance(text, str) or len(text) > MAX_TRANSCRIPT
            or any('\ud800' <= char <= '\udfff' for char in text)):
        raise VoiceError('unavailable')
    latency.record('decode', decode)
    latency.record('load', load, count=count)
    latency.record('infer', infer)
    return text


class WhisperProvider:
    def __init__(self, model: Path):
        self.model = model
        self._worker: asyncio.Task[asyncio.subprocess.Process] | None = None
        self._lock = asyncio.Lock()

    async def _spawn(self):
        env = {key: value for key, value in os.environ.items() if key.upper() not in _CREDENTIALS}
        return await asyncio.create_subprocess_exec(
            sys.executable, '-m', 'app.telegram.whisper', str(self.model),
            env=env, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=_RESPONSE_LIMIT - 1,
        )

    async def __call__(self, path: Path, *, max_seconds: int) -> str:
        if self._lock.locked():
            raise VoiceError('busy')
        async with self._lock:
            try:
                request = _encode([1, str(path), max_seconds], _REQUEST_LIMIT)
                if self._worker is not None and self._worker.result().returncode is not None:
                    await self._reset()
                if self._worker is None:
                    self._worker = asyncio.create_task(self._spawn())
                process = await asyncio.shield(self._worker)
                process.stdin.write(request)
                await process.stdin.drain()
                return _read_result(await process.stdout.readline())
            except (asyncio.CancelledError, VoiceError):
                await self._reset()
                raise
            except Exception:
                await self._reset()
                raise VoiceError('unavailable') from None

    async def aclose(self) -> None:
        async with self._lock:
            await self._reset()

    async def _reset(self):
        if self._worker is None:
            return
        worker, self._worker = self._worker, None
        # A second cancellation (e.g. shutdown during timeout) must not orphan the child.
        cleanup = asyncio.create_task(_reap(worker))
        cancelled = False
        while not cleanup.done():
            try:
                await asyncio.shield(cleanup)
            except asyncio.CancelledError:
                cancelled = True
        cleanup.result()
        if cancelled:
            raise asyncio.CancelledError


async def _reap(worker):
    try:
        process = await worker
    except Exception:
        return  # Spawn failed before there was a process to reap.
    with suppress(OSError):
        process.stdin.close()
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.kill()
    # wait() can block while a full stdout pipe has paused the asyncio transport.
    try:
        # A failed reader re-raises its transport error on every read.
        with suppress(OSError):
            while await process.stdout.read(_RESPONSE_LIMIT):
                pass
    finally:
        await process.wait()


def _decode(path: Path, max_seconds: int):
    import av
    import numpy as np

    chunks = []
    samples = 0
    with av.open(str(path), format='ogg') as source:
        if len(source.streams.audio) != 1 or source.streams.audio[0].codec_context.name != 'opus':
            raise VoiceError('unavailable')
        resampler = av.AudioResampler(format='s16', layout='mono', rate=SAMPLE_RATE)

        def append(frames):
            nonlocal samples
            for frame in frames:
                samples += frame.samples
                if samples > max_seconds * SAMPLE_RATE:
                    raise VoiceError('limit')
                chunks.append(frame.to_ndarray().reshape(-1))

        for frame in source.decode(audio=0):
            append(resampler.resample(frame))
        append(resampler.resample(None))
    if not chunks:
        raise VoiceError('empty')
    return np.concatenate(chunks).astype(np.float32) / 32_768.0


class _Recognizer:
    def __init__(self, model_path: Path, *, device: str = 'cpu'):
        if device not in ('cpu', 'cuda') or not model_path.is_dir():
            raise VoiceError('unavailable')
        self.model_path = model_path
        self.device = device
        self.model = None

    def transcribe(self, audio_path: Path, max_seconds: int) -> str:
        with latency.span('decode'):
            samples = _decode(audio_path, max_seconds)
        if self.model is None:
            from faster_whisper import WhisperModel

            with latency.span('load'):
                self.model = WhisperModel(str(self.model_path), device=self.device, compute_type='int8',
                                          cpu_threads=2, local_files_only=True)
        with latency.span('infer'):
            segments, _ = self.model.transcribe(samples, language='ru', beam_size=1,
                                                without_timestamps=True, vad_filter=True)
            text = ''
            for segment in segments:
                text += segment.text
                if len(text) > MAX_TRANSCRIPT:
                    raise VoiceError('limit')
        return text


def _handle_frame(recognizer: _Recognizer, frame: bytes) -> None:
    fields = _parse(frame, _REQUEST_LIMIT)
    if len(fields) != 3 or not isinstance(fields[1], str) or not fields[1] or type(fields[2]) is not int:
        raise VoiceError('unavailable')
    _, audio, seconds = fields
    if not 1 <= seconds <= MAX_SECONDS:
        raise VoiceError('limit')
    with latency.capture(latency.monotonic_ns()) as timing:
        result = recognizer.transcribe(Path(audio), seconds)
    sys.stdout.buffer.write(_encode([
        1, 'ok', timing.totals['decode'], timing.totals.get('load', 0),
        timing.counts.get('load', 0), timing.totals['infer'], result,
    ], _RESPONSE_LIMIT))
    sys.stdout.buffer.flush()


def main() -> int:
    try:
        model, = sys.argv[1:]
        recognizer = _Recognizer(Path(model), device=os.getenv('TELEGRAM_STT_DEVICE', 'cpu'))
        while frame := sys.stdin.buffer.readline(_REQUEST_LIMIT + 1):
            _handle_frame(recognizer, frame)
            del frame
        return 0
    except VoiceError as error:
        code = 'limit' if str(error) == 'limit' else 'unavailable'
    except Exception:
        code = 'unavailable'
    with suppress(OSError):
        sys.stdout.buffer.write(_encode([1, code], _RESPONSE_LIMIT))
        sys.stdout.buffer.flush()
    return 1


if __name__ == '__main__':
    raise SystemExit(main())

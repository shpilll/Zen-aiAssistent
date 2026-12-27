"""Bounded Telegram voice download and Ogg/Opus validation."""

import asyncio
from binascii import crc32
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from typing import TYPE_CHECKING, BinaryIO, Protocol

from app import latency

if TYPE_CHECKING:
    from app.telegram.deepgram import DeepgramClient
    from app.voice_settings import VoiceConfig


MAX_BYTES = 2 * 1024 * 1024
MAX_SECONDS = 90
MAX_TRANSCRIPT = 4_000


class VoiceError(Exception):
    """A stable, content-free reason the bot can translate for the owner."""


@dataclass(frozen=True, slots=True)
class VoiceInput:
    duration: int
    size: int | None


class Transcriber(Protocol):
    def __call__(self, path: Path, *, max_seconds: int) -> Awaitable[str]: ...


class _BoundedDownload:
    def __init__(self, file: BinaryIO):
        self.file = file
        self.received = 0

    def write(self, data: bytes) -> int:
        self.received += len(data)
        if self.received > MAX_BYTES:
            raise VoiceError('limit')
        return self.file.write(data)

    def flush(self) -> None:
        self.file.flush()


class VoiceProcessor:
    def __init__(self, transcribe: Transcriber | None, *, download_timeout: float = 25,
                 transcribe_timeout: float = 90):
        self.transcribe = transcribe
        self.download_timeout = download_timeout
        self.transcribe_timeout = transcribe_timeout
        self._active = False

    async def process(self, voice: VoiceInput, download: Callable[[_BoundedDownload], Awaitable[None]]) -> str:
        try:
            return await self._process(voice, download)
        except VoiceError as error:
            latency.mark('timeout' if str(error) == 'timeout' else 'error')
            raise

    async def _process(self, voice: VoiceInput, download: Callable[[_BoundedDownload], Awaitable[None]]) -> str:
        if self.transcribe is None:
            raise VoiceError('disabled')
        if not 1 <= voice.duration <= MAX_SECONDS or (voice.size is not None and not 1 <= voice.size <= MAX_BYTES):
            raise VoiceError('limit')
        if self._active:
            raise VoiceError('busy')
        self._active = True
        try:
            with TemporaryDirectory(prefix='lifeos-voice-') as scratch:
                path = Path(scratch) / 'voice.ogg'
                with path.open('wb') as file:
                    sink = _BoundedDownload(file)
                    async with asyncio.timeout(self.download_timeout):
                        with latency.span('download'):
                            await download(sink)
                if sink.received == 0:
                    raise VoiceError('empty')
                async with asyncio.timeout(self.transcribe_timeout):
                    with latency.span('stt'):
                        text = (await self.transcribe(path, max_seconds=MAX_SECONDS)).strip()
                if not text:
                    raise VoiceError('empty')
                if len(text) > MAX_TRANSCRIPT:
                    raise VoiceError('limit')
                return text
        except TimeoutError:
            raise VoiceError('timeout') from None
        except VoiceError:
            raise
        except Exception:
            raise VoiceError('unavailable') from None
        finally:
            self._active = False


# FFmpeg may silently skip a corrupt page or accept a truncated stream. Check
# framing and checksums before decoding, since the original bytes leave the bot.
_REVERSE = bytes(int(f'{n:08b}'[::-1], 2) for n in range(256))


def _check_pages(audio: bytes) -> None:
    offset = sequence = 0
    serial = audio[14:18]
    while offset < len(audio):
        header = audio[offset:offset + 27]
        if (len(header) != 27 or header[:5] != b'OggS\x00' or header[14:18] != serial
                or int.from_bytes(header[18:22], 'little') != sequence
                or bool(header[5] & 2) != (sequence == 0)):
            raise VoiceError('invalid_audio')
        start = offset + 27
        end = start + header[26] + sum(audio[start:start + header[26]])
        if end > len(audio) or bool(header[5] & 4) != (end == len(audio)):
            raise VoiceError('invalid_audio')
        page = header[:22] + bytes(4) + audio[offset + 26:end]
        # Ogg CRC-32 is unreflected with zero initial/final XOR.
        checksum = crc32(page.translate(_REVERSE), 0xffffffff) ^ 0xffffffff
        if checksum.to_bytes(4, 'big').translate(_REVERSE) != header[22:26]:
            raise VoiceError('invalid_audio')
        sequence += 1
        offset = end


def _validate_ogg(audio: bytes, max_seconds: int, stop: Event) -> float:
    _check_pages(audio)
    import av

    samples = 0
    try:
        with BytesIO(audio) as source, av.open(source, format='ogg') as container:
            if (len(container.streams) != 1 or len(container.streams.audio) != 1
                    or container.streams.audio[0].codec_context.name != 'opus'):
                raise VoiceError('invalid_audio')
            for frame in container.decode(audio=0):
                if stop.is_set() or frame.is_corrupt or frame.sample_rate != 48000:
                    raise VoiceError('invalid_audio')
                samples += frame.samples
                if samples > max_seconds * 48000:
                    raise VoiceError('limit')
    except av.FFmpegError:
        raise VoiceError('invalid_audio') from None
    if not samples:
        raise VoiceError('empty')
    return samples / 48


async def _check_audio(audio: bytes, max_seconds: int) -> float:
    stop = Event()
    worker = asyncio.create_task(asyncio.to_thread(_validate_ogg, audio, max_seconds, stop))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        stop.set()
        # Keep the single slot until the decoder has closed its container.
        while not worker.done():
            try:
                await asyncio.shield(worker)
            except (asyncio.CancelledError, Exception):
                continue
        if not worker.cancelled():
            worker.exception()
        raise


class DeepgramVoiceProcessor:
    def __init__(self, client: 'DeepgramClient | None'):
        self.client = client
        self._active = False

    async def process(self, voice: VoiceInput, download: Callable[[_BoundedDownload], Awaitable[None]], *,
                      config: 'VoiceConfig', claim: Callable[[], bool]) -> str:
        try:
            if self.client is None or not config.enabled:
                raise VoiceError('disabled')
            if not 1 <= voice.duration <= config.max_seconds or (
                    voice.size is not None and not 1 <= voice.size <= MAX_BYTES):
                raise VoiceError('limit')
            if self._active:
                raise VoiceError('busy')
            self._active = True
            try:
                with BytesIO() as file, latency.span('download'):
                    async with asyncio.timeout(25):
                        await download(_BoundedDownload(file))
                    audio = file.getvalue()
                if not audio:
                    raise VoiceError('empty')
                async with asyncio.timeout(MAX_SECONDS):
                    with latency.span('stt'):
                        with latency.span('decode'):
                            latency.voice_duration(await _check_audio(audio, config.max_seconds))
                        if not claim():
                            raise VoiceError('uncertain')
                        return await self.client.transcribe(audio, config)
            finally:
                self._active = False
        except VoiceError as error:
            latency.voice_failure(str(error))
            raise
        except Exception as error:
            code = 'timeout' if isinstance(error, TimeoutError) else 'unavailable'
            latency.voice_failure(code)
            raise VoiceError(code) from None

"""Single-attempt, pre-recorded Deepgram transcription for validated Telegram audio."""

import asyncio
import json
import re

import httpx

from app import latency
from app.telegram.voice import MAX_BYTES, MAX_TRANSCRIPT, VoiceError
from app.voice_settings import VoiceConfig


_ENDPOINT = 'https://api.deepgram.com/v1/listen'
_MAX_RESPONSE = 1024 * 1024
_STATUS_ERRORS = {401: 'auth', 403: 'auth', 402: 'credit', 429: 'rate_limit',
                  400: 'rejected', 413: 'rejected', 415: 'rejected', 422: 'rejected'}


class DeepgramClient:
    def __init__(self, api_key: str, *, transport: httpx.AsyncBaseTransport | None = None):
        if not re.fullmatch(r'[!-~]{1,4096}', api_key):
            raise ValueError('Invalid Deepgram configuration')
        self._api_key = api_key
        self._client = httpx.AsyncClient(
            transport=transport, trust_env=False, follow_redirects=False,
            headers={'Authorization': f'Token {api_key}', 'Content-Type': 'audio/ogg', 'Accept-Encoding': 'identity'},
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def transcribe(self, audio: bytes, config: VoiceConfig) -> str:
        if not config.enabled:
            raise VoiceError('disabled')
        if not 0 < len(audio) <= MAX_BYTES:
            raise VoiceError('limit')
        params = dict(model=config.model, language=config.language, smart_format='true',
                      numerals='true', mip_opt_out='true')
        self._client.cookies.clear()
        try:
            async with asyncio.timeout(config.timeout_seconds):
                with latency.span('stt_http'):
                    async with self._client.stream('POST', _ENDPOINT, content=audio, params=params,
                                                   timeout=config.timeout_seconds) as response:
                        return await _transcript(response, self._api_key)
        except (httpx.TimeoutException, TimeoutError):
            raise VoiceError('timeout') from None
        except VoiceError:
            raise
        except Exception:
            raise VoiceError('unavailable') from None


async def _transcript(response: httpx.Response, api_key: str) -> str:
    if response.is_redirect:
        raise VoiceError('redirect')
    if not response.is_success:
        raise VoiceError(_STATUS_ERRORS.get(response.status_code, 'unavailable'))
    if response.headers.get('Content-Encoding', 'identity').lower() != 'identity':
        raise VoiceError('invalid_response')
    body = bytearray()
    async for chunk in response.aiter_bytes():
        if len(body) + len(chunk) > _MAX_RESPONSE:
            raise VoiceError('limit')
        body.extend(chunk)
    try:
        text = json.loads(body.decode('utf-8'))['results']['channels'][0]['alternatives'][0]['transcript']
    except (ValueError, KeyError, TypeError, IndexError, RecursionError):
        raise VoiceError('invalid_response') from None
    if not isinstance(text, str) or api_key in text or any('\ud800' <= char <= '\udfff' for char in text):
        raise VoiceError('invalid_response')
    if len(text) > MAX_TRANSCRIPT:
        raise VoiceError('limit')
    if not text.strip():
        raise VoiceError('empty')
    return text.strip()

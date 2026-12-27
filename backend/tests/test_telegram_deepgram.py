import asyncio
import unittest

import httpx

from app import latency
from app.telegram.voice import VoiceError
from app.voice_settings import VoiceConfig


CONFIG = VoiceConfig(enabled=True, model='nova-3-general', language='uk', timeout_seconds=1, max_seconds=1)


def reply(text):
    return httpx.Response(200, json={'results': {'channels': [{'alternatives': [{'transcript': text}]}]}},
                          headers={'set-cookie': 'session=PRIVATE_CANARY'})


class DeepgramTests(unittest.IsolatedAsyncioTestCase):
    def client(self, handler):
        from app.telegram.deepgram import DeepgramClient

        client = DeepgramClient('KEY_CANARY', transport=httpx.MockTransport(handler))
        self.addAsyncCleanup(client.aclose)
        return client

    async def test_original_ogg_and_required_privacy(self):
        requests = []
        client = self.client(lambda request: requests.append(request) or reply(' TEXT_CANARY '))
        original_ogg = b'OggS AUDIO_CANARY'
        with self.assertLogs(level='INFO') as logs, latency.capture(0) as timing:
            latency.admit(0)
            self.assertEqual(await client.transcribe(original_ogg, CONFIG), 'TEXT_CANARY')
            timing.emit('voice')
        self.assertNotIn('CANARY', str(logs.output))
        self.assertEqual(timing.counts['stt_http'], 1)
        request, = requests
        self.assertEqual(request.method, 'POST')
        self.assertEqual(str(request.url).split('?')[0], 'https://api.deepgram.com/v1/listen')
        self.assertEqual(request.content, original_ogg)
        self.assertEqual(request.headers['authorization'], 'Token KEY_CANARY')
        self.assertEqual(request.headers['content-type'], 'audio/ogg')
        self.assertEqual(request.url.params['mip_opt_out'], 'true')
        self.assertEqual(dict(request.url.params), dict(model='nova-3-general', language='uk', smart_format='true',
                                                        numerals='true', mip_opt_out='true'))
        self.assertLessEqual(set(request.headers), {'host', 'authorization', 'content-type', 'content-length',
                                                    'accept', 'accept-encoding', 'connection', 'user-agent'})
        self.assertEqual(await client.transcribe(original_ogg, CONFIG), 'TEXT_CANARY')
        self.assertNotIn('cookie', requests[-1].headers)

    async def test_successful_response_cannot_forward_reflected_credential(self):
        requests, delivered = [], []

        def handler(request):
            requests.append(request)
            credential = request.headers['authorization'].removeprefix('Token ')
            return reply(f'RESPONSE_CANARY {credential} end')

        client = self.client(handler)
        with self.assertLogs(level='INFO') as logs, latency.capture(0) as timing:
            latency.admit(0)
            with self.assertRaisesRegex(VoiceError, '^invalid_response$'):
                delivered.append(await client.transcribe(b'AUDIO_CANARY', CONFIG))
            timing.emit('voice')
        self.assertEqual(delivered, [])
        self.assertEqual(len(requests), 1)
        self.assertNotIn('CANARY', str(logs.output))

    async def test_provider_failures_are_safe_and_single_attempt(self):
        calls = []

        def handler(request):
            calls.append(request)
            if isinstance(result, Exception):
                raise result
            return result

        client = self.client(handler)
        cases = [(httpx.Response(status, content=b'RESPONSE_CANARY KEY_CANARY',
                                 headers={'location': 'https://other.invalid/'}), code)
                 for status, code in ((401, 'auth'), (403, 'auth'), (402, 'credit'), (429, 'rate_limit'),
                                      (307, 'redirect'), (503, 'unavailable'), (400, 'rejected'), (413, 'rejected'),
                                      (415, 'rejected'), (422, 'rejected'))]
        cases += [(httpx.ConnectError('KEY_CANARY'), 'unavailable'), (httpx.ReadTimeout('KEY_CANARY'), 'timeout'),
                  (httpx.Response(200, content=b'INVALID_CANARY'), 'invalid_response'),
                  (httpx.Response(200, json={'results': {'channels': []}}), 'invalid_response'),
                  (reply(None), 'invalid_response'), (reply('  '), 'empty'), (reply('x' * 4001), 'limit'),
                  (reply(True), 'invalid_response')]
        with self.assertLogs(level='INFO') as logs:
            for index, (result, code) in enumerate(cases, 1):
                with self.subTest(index=index), self.assertRaisesRegex(VoiceError, f'^{code}$'):
                    await client.transcribe(b'AUDIO_CANARY', CONFIG)
                self.assertEqual(len(calls), index)
        self.assertNotIn('CANARY', str(logs.output))

    async def test_stream_limit_and_total_deadline_close_response(self):
        closed = []

        class Body(httpx.AsyncByteStream):
            async def __aiter__(self):
                if slow:
                    await asyncio.Event().wait()
                yield b' ' * 1048576
                yield b'x'
                closed.append('overread')

            async def aclose(self):
                closed.append('closed')

        client = self.client(lambda request: httpx.Response(200, stream=Body()))
        for slow, code in ((False, 'limit'), (True, 'timeout')):
            with self.assertRaisesRegex(VoiceError, f'^{code}$'):
                await asyncio.wait_for(client.transcribe(b'ogg', CONFIG), 3)
        self.assertEqual(closed, ['closed', 'closed'])

    async def test_cancellation_propagates(self):
        async def handler(request):
            raise asyncio.CancelledError

        with self.assertRaises(asyncio.CancelledError):
            await self.client(handler).transcribe(b'ogg', CONFIG)

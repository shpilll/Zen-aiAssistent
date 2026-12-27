import asyncio
from io import BytesIO
import unittest
from unittest.mock import AsyncMock, Mock, patch

from app import latency
from app.telegram.voice import VoiceError, VoiceInput, VoiceProcessor
from app.voice_settings import VoiceConfig


class DeepgramVoiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.config = VoiceConfig(enabled=True, model='nova-3', language='ru', timeout_seconds=30, max_seconds=1)
        self.client = AsyncMock()
        self.client.transcribe.return_value = 'ok'
        self.processor = VoiceProcessor(self.client)
        self.claim = Mock(return_value=True)

    async def process(self, data, duration=1):
        async def download(target):
            target.write(data)

        return await self.processor.process(VoiceInput(duration, None), download, config=self.config, claim=self.claim)

    async def test_metadata_rejected_before_download(self):
        download = AsyncMock()
        for meta in (VoiceInput(0, None), VoiceInput(2, 1), VoiceInput(1, 0), VoiceInput(1, 2097153)):
            with self.assertRaisesRegex(VoiceError, '^limit$'):
                await self.processor.process(meta, download, config=self.config, claim=self.claim)
        download.assert_not_awaited()
        self.claim.assert_not_called()
        self.client.transcribe.assert_not_awaited()

    async def test_invalid_audio_never_claimed(self):
        for data, duration, code in ((b'', 1, 'empty'), (b'x' * 2097153, 1, 'limit'),
                                     (b'x', 2, 'limit'), (b'RIFFnotogg', 1, 'invalid_audio')):
            with self.assertRaisesRegex(VoiceError, f'^{code}$'):
                await self.process(data, duration)
        self.claim.assert_not_called()
        self.client.transcribe.assert_not_awaited()

    async def test_cancelled_check_holds_single_slot_until_worker_stops(self):
        from threading import Event

        started, release = Event(), Event()

        def validate(*args):
            started.set()
            release.wait(3)
            return 500

        with patch('app.telegram.voice._validate_ogg', validate):
            task = asyncio.create_task(self.process(b'ogg'))
            try:
                self.assertTrue(await asyncio.to_thread(started.wait, 1))
                task.cancel()
                await asyncio.sleep(0)
                with self.assertRaisesRegex(VoiceError, '^busy$'):
                    await self.process(b'ogg')
            finally:
                release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.claim.assert_not_called()
            self.assertEqual(await self.process(b'ogg'), 'ok')

    async def test_claim_immediately_precedes_transcription(self):
        events = []
        self.claim.side_effect = lambda: events.append('claim') or False
        with patch('app.telegram.voice._validate_ogg', side_effect=lambda *a: events.append('validated') or 500):
            with latency.capture(0) as timing, self.assertRaisesRegex(VoiceError, '^uncertain$'):
                await self.process(b'ogg')
        self.assertEqual(events, ['validated', 'claim'])
        self.assertEqual(timing.summary(1)['voice_error'], 'uncertain')
        self.client.transcribe.assert_not_awaited()


# PyAV is installed only in the Telegram image.
try:
    import av
except ImportError:
    av = None


if av is not None:
    def opus(samples, streams=1):
        buffer = BytesIO()
        with av.open(buffer, 'w', format='ogg') as output:
            tracks = [output.add_stream('libopus', rate=48000) for _ in range(streams)]
            for track in tracks:
                track.layout = 'mono'
            for track in tracks:
                frame = av.AudioFrame(format='s16', layout='mono', samples=samples)
                frame.sample_rate = 48000
                frame.planes[0].update(bytes(frame.planes[0].buffer_size))
                output.mux(track.encode(frame))
                output.mux(track.encode(None))
        return buffer.getvalue()


    class OpusTests(unittest.IsolatedAsyncioTestCase):
        async def test_actual_opus_duration_before_upload(self):
            config = VoiceConfig(enabled=True, model='nova-3', language='ru', timeout_seconds=30, max_seconds=1)
            client = AsyncMock()
            client.transcribe.return_value = 'ok'
            processor = VoiceProcessor(client)
            claim = Mock(return_value=True)

            async def download(target):
                target.write(data)

            valid = opus(48000)
            corrupt = bytearray(valid)
            corrupt[-1] ^= 1
            for data, code in ((opus(48001), 'limit'), (opus(48000, 2), 'invalid_audio'),
                               (bytes(corrupt), 'invalid_audio'),
                               (valid[:-1], 'invalid_audio'), (valid + valid, 'invalid_audio')):
                with self.subTest(length=len(data)), self.assertRaisesRegex(VoiceError, f'^{code}$'):
                    await processor.process(VoiceInput(1, 1), download, config=config, claim=claim)
            client.transcribe.assert_not_awaited()
            claim.assert_not_called()
            data = valid
            with latency.capture(0) as timing:
                result = await processor.process(VoiceInput(1, 1), download, config=config, claim=claim)
            self.assertEqual(result, 'ok')
            client.transcribe.assert_awaited_once_with(valid, config)
            self.assertEqual(timing.summary(1)['audio_ms'], 1000)
            self.assertEqual(timing.counts, dict(download=1, stt=1, decode=1))

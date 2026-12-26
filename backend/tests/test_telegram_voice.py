from array import array
import asyncio
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from app import latency
from app.telegram import whisper
from app.telegram.voice import VoiceError, VoiceInput, VoiceProcessor


class VoiceTests(unittest.IsolatedAsyncioTestCase):
    def test_model_reused_per_recognizer(self):
        now = 0
        morning, evening = array('f', [0.1]), array('f', [0.2])

        def decode(path, max_seconds):
            nonlocal now
            now += 2
            return {Path('a'): morning, Path('b'): evening}[path]

        def segments(text):
            nonlocal now
            yield SimpleNamespace(text=text[:1])
            now += 13
            yield SimpleNamespace(text=text[1:])

        transcribe = Mock(side_effect=[(segments('утро'), None), (segments('вечер'), None)])

        def load(*args, **kwargs):
            nonlocal now
            now += 5
            return SimpleNamespace(transcribe=transcribe)

        model = Mock(side_effect=load)
        with patch.dict('sys.modules', faster_whisper=SimpleNamespace(WhisperModel=model)), \
                patch.object(whisper, '_decode', side_effect=decode), \
                patch.object(latency, 'monotonic_ns', side_effect=lambda: now):
            recognizer = whisper._Recognizer(Path('.'))
            with latency.capture(0) as first_timing:
                first = recognizer.transcribe(Path('a'), 90)
            with latency.capture(now) as second_timing:
                second = recognizer.transcribe(Path('b'), 90)
        self.assertEqual((first, second), ('утро', 'вечер'))
        model.assert_called_once_with('.', device='cpu', compute_type='int8', cpu_threads=2, local_files_only=True)
        options = dict(language='ru', beam_size=1, without_timestamps=True, vad_filter=True)
        self.assertEqual(transcribe.call_args_list, [call(morning, **options), call(evening, **options)])
        self.assertEqual(first_timing.counts, dict(decode=1, load=1, infer=1))
        self.assertEqual(first_timing.totals, dict(decode=2, load=5, infer=13))
        self.assertEqual(second_timing.counts, dict(decode=1, infer=1))
        self.assertEqual(second_timing.totals, dict(decode=2, infer=13))

    def test_invalid_audio_does_not_load_model(self):
        model = Mock()
        with patch.dict('sys.modules', faster_whisper=SimpleNamespace(WhisperModel=model)), \
                patch.object(whisper, '_decode', side_effect=VoiceError('empty')):
            recognizer = whisper._Recognizer(Path('.'))
            with self.assertRaisesRegex(VoiceError, '^empty$'):
                recognizer.transcribe(Path('a'), 90)
        model.assert_not_called()

    def test_failed_load_not_cached(self):
        loaded = SimpleNamespace(transcribe=lambda *args, **kw: ([SimpleNamespace(text='ok')], None))
        model = Mock(side_effect=[RuntimeError(), loaded])
        with patch.dict('sys.modules', faster_whisper=SimpleNamespace(WhisperModel=model)), \
                patch.object(whisper, '_decode', return_value=[0.1]):
            recognizer = whisper._Recognizer(Path('.'))
            with self.assertRaises(RuntimeError):
                recognizer.transcribe(Path('a'), 90)
            self.assertEqual(recognizer.transcribe(Path('b'), 90), 'ok')
        self.assertEqual(model.call_count, 2)

    def test_child_device_selection_does_not_fall_back(self):
        for env, expected in (({}, 'cpu'), ({'TELEGRAM_STT_DEVICE': 'cpu'}, 'cpu'),
                              ({'TELEGRAM_STT_DEVICE': 'cuda'}, 'cuda'), ({'TELEGRAM_STT_DEVICE': 'auto'}, None)):
            model = Mock()
            model.return_value.transcribe.return_value = ([SimpleNamespace(text='ok')], None)
            if expected == 'cuda':
                model.side_effect = RuntimeError()
            output = BytesIO()
            with self.subTest(env=env), patch.dict('os.environ', env, clear=True), \
                    patch.dict('sys.modules', faster_whisper=SimpleNamespace(WhisperModel=model)), \
                    patch.object(whisper, '_decode', return_value=[0.1]), \
                    patch('sys.argv', ['worker', '.', 'a', '90']), patch('sys.stdout', buffer=output):
                status = whisper.main()
                if expected == 'cpu':
                    self.assertEqual(status, 0)
                    self.assertEqual(whisper._read_result(output.getvalue()), 'ok')
                else:
                    self.assertEqual(status, 1)
                    self.assertEqual(output.getvalue(), b'')
                if expected:
                    model.assert_called_once_with('.', device=expected, compute_type='int8',
                                                  cpu_threads=2, local_files_only=True)
                else:
                    model.assert_not_called()

    def test_corrupt_worker_output_is_private(self):
        with latency.capture(0) as timing:
            for bad in (b'SECRET_CANARY', b'1,1,1,-1\ntext', b'1,1,2,3\n\xff', b'1,1,2,3\n' + b'x'*4001):
                with self.assertRaisesRegex(VoiceError, '^unavailable$'):
                    whisper._read_result(bad)
            self.assertEqual(whisper._read_result(b'1,1000000,2,3\nok'), 'ok')
        row = timing.summary(1)
        self.assertEqual(row['decode_ms'], 1)
        self.assertNotIn('SECRET_CANARY', str(row))

    async def test_transcribes_russian_and_removes_temporary_file(self):
        paths = []

        async def transcribe(path, *, max_seconds):
            paths.append(path)
            self.assertEqual(path.read_bytes(), b'voice-fixture')
            self.assertEqual(max_seconds, 90)
            return ' Сегодня я изучал SQL. '

        async def download(target):
            target.write(b'voice-fixture')
            target.flush()

        text = await VoiceProcessor(transcribe).process(VoiceInput(5, 13), download)
        self.assertEqual(text, 'Сегодня я изучал SQL.')
        self.assertFalse(paths[0].exists())
        self.assertFalse(paths[0].parent.exists())

    async def test_rejects_metadata_and_actual_bytes_before_provider(self):
        calls = []

        async def transcribe(path, *, max_seconds):
            calls.append(path)

        async def download(target):
            calls.append('download')
            target.write(b'a' * (2 * 1024 * 1024))
            target.write(b'b')

        processor = VoiceProcessor(transcribe)
        for voice in (VoiceInput(91, 4), VoiceInput(4, 2 * 1024 * 1024 + 1), VoiceInput(0, None)):
            with self.assertRaisesRegex(VoiceError, 'limit'):
                await processor.process(voice, download)
        self.assertEqual(calls, [])
        with self.assertRaisesRegex(VoiceError, 'limit'):
            await processor.process(VoiceInput(4, None), download)
        self.assertEqual(calls, ['download'])

    async def test_timeout_removes_file_and_releases_capacity(self):
        paths = []

        async def transcribe(path, *, max_seconds):
            paths.append(path)
            await asyncio.Event().wait()

        async def download(target):
            target.write(b'fixture')

        processor = VoiceProcessor(transcribe, transcribe_timeout=0.01)
        for _ in range(2):
            with latency.capture(0) as timing, self.assertRaisesRegex(VoiceError, 'timeout'):
                await processor.process(VoiceInput(2, 7), download)
            row = timing.summary(latency.monotonic_ns())
            self.assertEqual((row['outcome'], row['download_count'], row['stt_count']), ('timeout', 1, 1))
            self.assertIsNone(row['infer_count'])
        with latency.capture(0) as following:
            self.assertEqual(following.summary(1)['stt_count'], 0)
        processor.transcribe = AsyncMock(return_value='готово')
        self.assertEqual(await processor.process(VoiceInput(2, 7), download), 'готово')
        self.assertEqual(len(paths), 2)
        self.assertTrue(all(not path.exists() for path in paths))

    async def test_concurrent_voice_and_disabled_provider_never_download(self):
        started = asyncio.Event()
        finish = asyncio.Event()
        calls = []

        async def transcribe(path: Path, *, max_seconds):
            started.set()
            await finish.wait()
            return 'Привет'

        async def download(target):
            calls.append(1)
            target.write(b'voice')

        voice = VoiceInput(1, 5)
        with self.assertRaisesRegex(VoiceError, 'disabled'):
            await VoiceProcessor(None).process(voice, download)
        processor = VoiceProcessor(transcribe)
        first = asyncio.create_task(processor.process(voice, download))
        await started.wait()
        try:
            with self.assertRaisesRegex(VoiceError, 'busy'):
                await processor.process(voice, download)
            self.assertEqual(calls, [1])
        finally:
            finish.set()
            self.assertEqual(await first, 'Привет')

    async def test_whisper_provider_cancels_worker_and_does_not_inherit_bot_credentials(self):
        from app.telegram.whisper import WhisperProvider

        child = Mock(returncode=None, wait=AsyncMock())

        async def communicate():
            await asyncio.Event().wait()

        child.communicate = communicate
        provider = WhisperProvider(Path('local-model'))
        with patch.dict('os.environ', {'TELEGRAM_BOT_TOKEN': 'synthetic', 'LIFEOS_OWNER_TOKEN': 'synthetic'}), \
             patch('asyncio.create_subprocess_exec', new_callable=AsyncMock, return_value=child) as launch:
            with self.assertRaises(TimeoutError):
                async with asyncio.timeout(0.01):
                    await provider(Path('input.ogg'), max_seconds=90)
        child.kill.assert_called_once()
        child.wait.assert_awaited_once()
        self.assertNotIn('TELEGRAM_BOT_TOKEN', launch.await_args.kwargs['env'])
        self.assertNotIn('LIFEOS_OWNER_TOKEN', launch.await_args.kwargs['env'])

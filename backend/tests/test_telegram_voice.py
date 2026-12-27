from array import array
import asyncio
from io import BytesIO
import json
import sys
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, call, patch

from app import latency
from app.telegram import whisper
from app.telegram.voice import VoiceError, VoiceInput, VoiceProcessor


def child_with(*responses):
    child = Mock(returncode=None, wait=AsyncMock(), stdout=asyncio.StreamReader())
    child.stdin.drain = AsyncMock()
    child.kill.side_effect = child.stdout.feed_eof
    for frame in responses:
        if frame:
            child.stdout.feed_data(frame)
        else:
            child.stdout.feed_eof()
    return child


OK = b'[1,"ok",1,2,1,3,"ok"]\n'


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
                    patch('sys.argv', ['worker', '.']), patch('sys.stdout', buffer=output), \
                    patch('sys.stdin', buffer=BytesIO(b'[1,"a",90]\n')):
                status = whisper.main()
                if expected == 'cpu':
                    self.assertEqual(status, 0)
                    self.assertEqual(whisper._read_result(output.getvalue()), 'ok')
                else:
                    self.assertEqual(status, 1)
                    self.assertEqual(json.loads(output.getvalue()), [1, 'unavailable'])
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
            self.assertEqual(whisper._read_result(b'[1,"ok",1000000,2,1,3,"ok"]\n'), 'ok')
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

    async def test_two_requests_one_child(self):
        child = child_with(OK, '[1,"ok",4,0,0,5,"два\\nтри"]\n'.encode())
        provider = whisper.WhisperProvider(Path('model'))
        keys = ('TELEGRAM_BOT_TOKEN', 'LIFEOS_OWNER_TOKEN', 'OPENROUTER_API_KEY', 'POSTGRES_PASSWORD')
        with patch.dict('os.environ', dict.fromkeys(keys, 'synthetic')), \
                patch('asyncio.create_subprocess_exec', return_value=child) as spawn:
            with latency.capture(0) as cold:
                self.assertEqual(await provider(Path('a'), max_seconds=90), 'ok')
            with latency.capture(0) as warm:
                self.assertEqual(await provider(Path('b'), max_seconds=30), 'два\nтри')
            await provider.aclose()
            await provider.aclose()
        spawn.assert_awaited_once()
        self.assertTrue(set(keys).isdisjoint(spawn.await_args.kwargs['env']))
        self.assertEqual(spawn.await_args.args[3:], ('model',))
        self.assertEqual([json.loads(c.args[0]) for c in child.stdin.write.call_args_list],
                         [[1, 'a', 90], [1, 'b', 30]])
        self.assertEqual((cold.counts['load'], warm.counts['load']), (1, 0))
        self.assertEqual(warm.totals['load'], 0)
        self.assertEqual((cold.counts['decode'], warm.counts['infer']), (1, 1))
        child.kill.assert_called_once()
        child.wait.assert_awaited_once()

    async def test_bad_frame_resets_worker(self):
        for index, frame in enumerate((
            b'', OK[:-1], OK.replace(b'1,2', b'\xff'), b'[2,"ok",1,2,1,3,"ok"]\n',
            b'[1,"ok",1,2,1,3,"ok",0]\n', b'[1,"ok",1,2,true,3,"ok"]\n',
            b'[1,"ok",1,2,0,3,"ok"]\n', b'[1,"ok",1,2,1,-1,"ok"]\n',
            b'[1,"ok",1,2,1,1000000000000000000,"ok"]\n', b' ' * 65536 + OK,
            OK.replace(b'"ok"]', b'"' + b'x' * 4001 + b'"]'), b'[1,"unavailable"]\n',
        )):
            with self.subTest(index=index):
                bad = child_with(frame, b'')
                provider = whisper.WhisperProvider(Path('.'))
                with patch('asyncio.create_subprocess_exec', side_effect=[bad, child_with(OK)]) as spawn:
                    with latency.capture(0) as timing, self.assertRaisesRegex(VoiceError, '^unavailable$'):
                        await provider(Path('a'), max_seconds=90)
                    self.assertEqual(timing.counts, {})
                    bad.wait.assert_awaited_once()
                    self.assertEqual(spawn.await_count, 1)
                    self.assertEqual(await provider(Path('b'), max_seconds=90), 'ok')
                    await provider.aclose()

    async def test_cancel_during_spawn_or_read(self):
        for stage in ('spawn', 'drain', 'read'):
            child = child_with()
            entered, release = asyncio.Event(), asyncio.Event()

            async def block(*args, **kwargs):
                entered.set()
                await release.wait()
                return child

            if stage == 'drain':
                child.stdin.drain.side_effect = block
            elif stage == 'read':
                child.stdin.drain.side_effect = entered.set
            provider = whisper.WhisperProvider(Path('.'))
            with self.subTest(stage=stage), patch('asyncio.create_subprocess_exec', return_value=child,
                                                 side_effect=block if stage == 'spawn' else None):
                task = asyncio.create_task(provider(Path('a'), max_seconds=90))
                try:
                    await asyncio.wait_for(entered.wait(), 1)
                    with self.assertRaisesRegex(VoiceError, '^busy$'):
                        await asyncio.wait_for(provider(Path('b'), max_seconds=90), timeout=1)
                finally:
                    task.cancel()
                    release.set()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                child.stdin.close.assert_called_once()
                child.kill.assert_called_once()
                child.wait.assert_awaited_once()

    async def test_broken_pipe_during_cleanup_preserves_failure_and_recovers(self):
        for cancel in (False, True):
            child = child_with()
            started = asyncio.Event()
            child.stdin.drain.side_effect = started.set
            provider = whisper.WhisperProvider(Path('.'))
            with self.subTest(cancel=cancel), patch('asyncio.create_subprocess_exec',
                                                   side_effect=[child, child_with(OK)]):
                task = asyncio.create_task(provider(Path('a'), max_seconds=90))
                await asyncio.wait_for(started.wait(), 1)
                if cancel:
                    task.cancel()
                child.stdout.set_exception(BrokenPipeError())
                if cancel:
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                else:
                    with self.assertRaisesRegex(VoiceError, '^unavailable$'):
                        await task
                child.kill.assert_called_once()
                child.wait.assert_awaited_once()
                self.assertEqual(await provider(Path('b'), max_seconds=90), 'ok')
                await provider.aclose()

    async def test_shutdown_during_timeout_still_waits(self):
        entered, release = asyncio.Event(), asyncio.Event()

        async def reap():
            entered.set()
            await release.wait()

        child = child_with()
        child.wait.side_effect = reap
        provider = whisper.WhisperProvider(Path('.'))
        with patch('asyncio.create_subprocess_exec', return_value=child):
            started = asyncio.Event()
            child.stdin.drain.side_effect = started.set
            task = asyncio.create_task(provider(Path('a'), max_seconds=90))
            await asyncio.wait_for(started.wait(), 1)
            task.cancel()
            await asyncio.wait_for(entered.wait(), 1)
            task.cancel()
            await asyncio.sleep(0)
            self.assertFalse(task.done())
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
            child.kill.assert_called_once()
            child.wait.assert_awaited_once()

    async def test_request_limit_and_idle_exit(self):
        provider = whisper.WhisperProvider(Path('.'))
        first = child_with(OK)
        with patch('asyncio.create_subprocess_exec', side_effect=[first, child_with(OK)]) as spawn:
            with self.assertRaisesRegex(VoiceError, '^unavailable$'):
                await provider(Path('x' * 4096), max_seconds=90)
            spawn.assert_not_called()
            self.assertEqual(await provider(Path('a'), max_seconds=90), 'ok')
            first.returncode = 1
            first.stdout.feed_eof()
            self.assertEqual(await provider(Path('b'), max_seconds=90), 'ok')
            first.kill.assert_not_called()
            first.wait.assert_awaited_once()
            await provider.aclose()

    def test_bad_request_stops_worker(self):
        for frame in (b' ' * 4096 + b'[1,"a",90]\n', b'[true,"a",90]\n', b'[1,"a",true]\n', b'[1,"a",90]'):
            output = BytesIO()
            with patch('sys.argv', ['worker', '.']), patch('sys.stdout', buffer=output), \
                    patch('sys.stdin', buffer=BytesIO(frame)), patch.object(whisper, '_decode') as decode:
                self.assertEqual(whisper.main(), 1)
                decode.assert_not_called()
                self.assertEqual(json.loads(output.getvalue()), [1, 'unavailable'])

    async def test_timeout_then_new_clip(self):
        async def download(target):
            target.write(b'clip')

        child = child_with()
        provider = whisper.WhisperProvider(Path('.'))
        processor = VoiceProcessor(provider, transcribe_timeout=0.05)
        with patch('asyncio.create_subprocess_exec', side_effect=[child, child_with(OK)]):
            with self.assertRaisesRegex(VoiceError, '^timeout$'):
                await processor.process(VoiceInput(1, 4), download)
            self.assertFalse(Path(json.loads(child.stdin.write.call_args.args[0])[1]).exists())
            child.kill.assert_called_once()
            child.wait.assert_awaited_once()
            self.assertEqual(await processor.process(VoiceInput(1, 4), download), 'ok')
            await provider.aclose()

    async def test_oversized_real_pipe_does_not_block_wait(self):
        child = await asyncio.create_subprocess_exec(
            sys.executable, '-c', 'import sys; sys.stdout.buffer.write(b"x"*2000000)',
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        with patch('asyncio.create_subprocess_exec', return_value=child):
            async with asyncio.timeout(3):
                with self.assertRaisesRegex(VoiceError, '^unavailable$'):
                    await whisper.WhisperProvider(Path('.'))(Path('a'), max_seconds=90)
        self.assertIsNotNone(child.returncode)

    def test_worker_limits_and_recovery(self):
        source = Mock()
        av = Mock()
        av.open.return_value.__enter__ = Mock(return_value=source)
        av.open.return_value.__exit__ = Mock(return_value=False)
        av.AudioResampler.return_value.resample.side_effect = lambda frame: [frame] if frame else []
        model = Mock()
        numpy = Mock()
        numpy.concatenate.return_value.astype.return_value = 1.0
        modules = dict(av=av, numpy=numpy, faster_whisper=SimpleNamespace(WhisperModel=model))
        for codec, samples, length, expected in (
            ('aac', 1, 1, 'unavailable'), ('opus', 0, 1, 'unavailable'),
            ('opus', 1440001, 1, 'limit'), ('opus', 1, 4001, 'limit'),
            ('opus', 1, None, 'unavailable'), ('opus', 1440000, 4000, 'ok'),
        ):
            source.streams.audio = [SimpleNamespace(codec_context=SimpleNamespace(name=codec))]
            source.decode.return_value = [Mock(samples=samples)] if samples else []
            infer = model.return_value.transcribe
            infer.side_effect = RuntimeError() if length is None else None
            infer.return_value = ([SimpleNamespace(text='x' * (length or 0))], None)
            output = BytesIO()
            with self.subTest(codec=codec, samples=samples, length=length), \
                    patch.dict('sys.modules', modules), patch('sys.argv', ['worker', '.']), \
                    patch('sys.stdin', buffer=BytesIO(b'[1,"a",90]\n[1,"b",90]\n')), patch('sys.stdout', buffer=output):
                whisper.main()
                frames = [json.loads(line) for line in output.getvalue().splitlines()]
                if expected == 'ok':
                    self.assertEqual([frame[4] for frame in frames], [1, 0])
                    self.assertEqual([len(frame[-1]) for frame in frames], [4000, 4000])
                else:
                    self.assertEqual(frames, [[1, expected]])


class DeepgramVoiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.telegram.voice import DeepgramVoiceProcessor
        from app.voice_settings import VoiceConfig

        self.config = VoiceConfig(enabled=True, model='nova-3', language='ru', timeout_seconds=30, max_seconds=1)
        self.client = AsyncMock()
        self.client.transcribe.return_value = 'ok'
        self.processor = DeepgramVoiceProcessor(self.client)
        self.claim = Mock(return_value=True)

    async def process(self, data, duration=1):
        async def download(target):
            target.write(data)

        return await self.processor.process(VoiceInput(duration, None), download, config=self.config, claim=self.claim)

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
            from app.telegram.voice import DeepgramVoiceProcessor
            from app.voice_settings import VoiceConfig

            config = VoiceConfig(enabled=True, model='nova-3', language='ru', timeout_seconds=30, max_seconds=1)
            client = AsyncMock()
            client.transcribe.return_value = 'ok'
            processor = DeepgramVoiceProcessor(client)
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

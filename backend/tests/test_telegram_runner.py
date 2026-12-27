import asyncio
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, call, patch

import httpx

from app.telegram.client import BackendUnavailable
from app.telegram.ingress import Ingress, OwnerIdentity
from app.telegram.runner import TelegramRunner, TelegramTransient, update_envelope
from app.telegram.state import Store
from app.telegram.voice import VoiceError, VoiceProcessor


def message(*, sender=7, chat=7, kind='private', message_id=3):
    return SimpleNamespace(from_user=SimpleNamespace(id=sender), chat=SimpleNamespace(id=chat, type=kind),
                           message_id=message_id, date=1, text='Привет', voice=None)


def voice_settings(**overrides):
    data = dict(enabled=True, model='nova-3', language='ru', timeout_seconds=30, max_seconds=90, version=2)
    return httpx.Response(200, json={**data, **overrides}, headers={'etag': '"' + 'a' * 64 + '"'})


def transcript(text):
    return httpx.Response(200, json={'results': {'channels': [{'alternatives': [{'transcript': text}]}]}})


class RunnerTests(unittest.IsolatedAsyncioTestCase):
    def make_runner(self, backend, *, voice=None):
        work = self.enterContext(TemporaryDirectory())
        state = Store(Path(work) / 'adapter.sqlite3')
        bot = SimpleNamespace(id=33, send_chat_action=AsyncMock(), answer_callback_query=AsyncMock())
        runner = TelegramRunner(bot, Ingress(OwnerIdentity(7, 7), state, backend), voice=voice)
        runner.send = AsyncMock(return_value=3)
        return runner, state

    async def test_fast_unauthorized_duplicate_and_callback_skip_typing(self):
        backend = SimpleNamespace(assistant=AsyncMock(return_value=httpx.Response(200, json={'status': 'answer'})))
        runner, _ = self.make_runner(backend)
        raw = SimpleNamespace(update_id=1, message=message(), callback_query=None)
        await runner.handle(raw)
        with patch.object(runner, '_typing') as typing:
            await runner.handle(raw)
            await runner.handle(SimpleNamespace(update_id=2, message=message(chat=8), callback_query=None))
            await runner.handle(SimpleNamespace(update_id=3, message=None, callback_query=SimpleNamespace(
                data='expired', from_user=SimpleNamespace(id=7), message=message(sender=33), id='cb')))
            typing.assert_not_called()
        runner.bot.send_chat_action.assert_not_awaited()
        runner.send.assert_awaited_once()
        backend.assistant.assert_awaited_once()

    async def test_slow_voice_stops_before_reply(self):
        for scenario in ('success', 'timeout', 'status_error'):
            with self.subTest(scenario=scenario):
                started = asyncio.Event()
                order = []

                async def action(**kwargs):
                    order.append('typing')
                    started.set()
                    try:
                        if scenario == 'status_error':
                            raise OSError()
                        await asyncio.Event().wait()
                    finally:
                        order.append('stopped')

                async def recognize(meta, download, *, config, claim):
                    await asyncio.wait_for(started.wait(), 1)
                    if scenario == 'timeout':
                        raise VoiceError('timeout')
                    return 'Привет'

                backend = SimpleNamespace(assistant=AsyncMock(return_value=httpx.Response(
                    200, json={'status': 'answer', 'answer': 'Ответ'})))
                backend.read = AsyncMock(return_value=voice_settings())
                runner, _ = self.make_runner(backend, voice=SimpleNamespace(client=object(), process=recognize))
                bot = runner.bot
                bot.send_chat_action.side_effect = action
                runner.send.side_effect = lambda *args, **kwargs: order.append('send')
                incoming = message()
                incoming.text = None
                incoming.voice = SimpleNamespace(duration=1, file_size=8)
                with patch('app.telegram.runner.asyncio.sleep', side_effect=[None]) as sleep:
                    await runner.handle(SimpleNamespace(update_id=1, message=incoming, callback_query=None))
                sleep.assert_awaited_once_with(0.7)
                bot.send_chat_action.assert_awaited_once_with(chat_id=7, action='typing', request_timeout=2)
                self.assertEqual(order, ['typing', 'stopped', 'send'])
                runner.send.assert_awaited_once()
                self.assertIn('истекло' if scenario == 'timeout' else 'Ответ', runner.send.await_args.args[1])

    async def test_slow_export_renews_until_first_file(self):
        renewed = asyncio.Event()
        order = []

        async def action(**kwargs):
            order.append('typing')
            if len(order) == 2:
                renewed.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    order.append('stopped')

        async def read(path, *, params):
            await asyncio.wait_for(renewed.wait(), 1)
            return httpx.Response(200, content=b'[]', headers={'x-next-offset': '10'})

        runner, _ = self.make_runner(SimpleNamespace(read=read))
        runner.bot.send_chat_action.side_effect = action
        runner.send_file = AsyncMock(side_effect=lambda *args: order.append('file'))
        raw = SimpleNamespace(update_id=1, message=message(), callback_query=None)
        raw.message.text = '/export tasks'
        with patch('app.telegram.runner.asyncio.sleep', side_effect=[None, None]) as sleep:
            await runner.handle(raw)
        self.assertEqual(sleep.await_args_list, [call(0.7), call(4)])
        self.assertEqual(order, ['typing', 'typing', 'stopped', 'file'])
        runner.send.assert_awaited_once()

    async def test_cancel_then_replay_after_restart(self):
        started = asyncio.Event()
        typing_task = None

        async def action(**kwargs):
            nonlocal typing_task
            typing_task = asyncio.current_task()
            started.set()
            await asyncio.Event().wait()

        async def pending(text, *, mode):
            await asyncio.Event().wait()

        backend = SimpleNamespace(assistant=pending, apply=AsyncMock(return_value=httpx.Response(200, json={})))
        runner, state = self.make_runner(backend)
        bot = runner.bot
        bot.send_chat_action.side_effect = action
        raw = SimpleNamespace(update_id=1, message=message(), callback_query=None)
        with patch('app.telegram.runner.asyncio.sleep', new_callable=AsyncMock):
            task = asyncio.create_task(runner.handle(raw))
            try:
                await asyncio.wait_for(started.wait(), 1)
            finally:
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
        self.assertTrue(typing_task.done())
        runner.send.assert_not_awaited()
        backend.apply.assert_not_awaited()

        backend.assistant = AsyncMock(return_value=httpx.Response(200, json={'status': 'preview', 'preview': {
            'actions': [{'operation': 'create_task', 'data': {'title': 'SQL'}}]}}))
        restarted = TelegramRunner(bot, Ingress(OwnerIdentity(7, 7), state, backend), voice=None)
        restarted.send = runner.send
        await restarted.handle(raw)
        token = restarted.send.await_args.kwargs['buttons'][0][1]
        callback = SimpleNamespace(update_id=2, message=None, callback_query=SimpleNamespace(
            data=token, from_user=SimpleNamespace(id=7), message=message(sender=33), id='cb'))
        await restarted.handle(callback)
        await TelegramRunner(bot, Ingress(OwnerIdentity(7, 7), state, backend), voice=None).handle(callback)
        backend.apply.assert_awaited_once()
        bot.send_chat_action.assert_awaited_once()

    def test_callback_identity_uses_callback_actor_and_accessible_bot_message(self):
        raw = SimpleNamespace(update_id=22, message=None, callback_query=SimpleNamespace(
            data='opaque', from_user=SimpleNamespace(id=7), message=message(sender=33), id='cb',
        ))
        envelope = update_envelope(raw, bot_id=33)
        self.assertEqual((envelope.user_id, envelope.chat_id, envelope.message_id), (7, 7, 3))
        self.assertTrue(envelope.callback_query and envelope.callback_bot_message)
        raw.callback_query.message = SimpleNamespace(message_id=3, chat=message().chat, date=0)
        self.assertFalse(update_envelope(raw, bot_id=33).callback_bot_message)
        raw.callback_query.message = message(sender=7)
        self.assertFalse(update_envelope(raw, bot_id=33).callback_bot_message)

    async def test_untrusted_message_or_callback_never_gets_remote_reply(self):
        bot = SimpleNamespace(id=33, send_message=AsyncMock(), answer_callback_query=AsyncMock())
        ingress = SimpleNamespace(handle=AsyncMock(return_value=SimpleNamespace(status='unauthorized')))
        runner = TelegramRunner(bot, ingress, voice=None)
        raw = SimpleNamespace(update_id=1, message=message(sender=8), callback_query=None)
        await runner.handle(raw)
        raw.message = None
        raw.callback_query = SimpleNamespace(data='fake', from_user=SimpleNamespace(id=8), message=message(sender=33))
        await runner.handle(raw)
        bot.send_message.assert_not_awaited()
        bot.answer_callback_query.assert_not_awaited()

    async def test_uncertain_update_instructs_owner_to_check_result(self):
        runner = TelegramRunner(SimpleNamespace(id=33), SimpleNamespace(
            handle=AsyncMock(return_value=SimpleNamespace(status='uncertain', value=None)),
        ), voice=None)
        runner.send = AsyncMock(return_value=4)
        raw = SimpleNamespace(update_id=1, message=message(), callback_query=None)
        await runner.handle(raw)
        self.assertIn('Проверьте', runner.send.await_args.args[1])

    async def test_empty_successful_poll_clears_acknowledged_offset(self):
        bot = SimpleNamespace(id=33, get_updates=AsyncMock(side_effect=[
            [SimpleNamespace(update_id=8)], [], asyncio.CancelledError,
        ]))
        runner = TelegramRunner(bot, None, voice=None)
        runner.handle = AsyncMock()
        with self.assertRaises(asyncio.CancelledError):
            await runner.poll()
        self.assertEqual([call.kwargs['offset'] for call in bot.get_updates.await_args_list], [None, 9, None])

    async def test_transient_update_does_not_advance_the_poll_offset(self):
        update = SimpleNamespace(update_id=8)
        bot = SimpleNamespace(id=33, get_updates=AsyncMock(side_effect=[[update], [update], asyncio.CancelledError]))
        runner = TelegramRunner(bot, None, voice=None)
        runner.handle = AsyncMock(side_effect=[BackendUnavailable(), None])
        with patch('app.telegram.runner.asyncio.sleep', new_callable=AsyncMock) as sleep:
            with self.assertRaises(asyncio.CancelledError):
                await runner.poll()
        sleep.assert_awaited_once_with(1)
        self.assertEqual([call.kwargs['offset'] for call in bot.get_updates.await_args_list], [None, None, 9])

    async def test_repeated_telegram_failure_does_not_block_the_next_update(self):
        failing, later = SimpleNamespace(update_id=8), SimpleNamespace(update_id=9)
        batch = [failing, later]
        bot = SimpleNamespace(id=33, get_updates=AsyncMock(side_effect=[batch, batch, batch, asyncio.CancelledError]))
        runner = TelegramRunner(bot, None, voice=None)
        runner.handle = AsyncMock(side_effect=[TelegramTransient(), TelegramTransient(), TelegramTransient(), None])
        with patch('app.telegram.runner.asyncio.sleep', new_callable=AsyncMock):
            with self.assertRaises(asyncio.CancelledError):
                await runner.poll()
        self.assertEqual(runner.handle.await_args.args, (later,))
        self.assertEqual(bot.get_updates.await_args.kwargs['offset'], 10)

    async def test_backend_outage_still_allows_later_local_delivery_toggle(self):
        failing, later = message(), message(message_id=4)
        failing.text, later.text = '/add SQL', '/notify off'
        batch = [SimpleNamespace(update_id=index, message=msg, callback_query=None)
                 for index, msg in enumerate((failing, later), 8)]
        bot = SimpleNamespace(id=33, get_updates=AsyncMock(side_effect=[batch, batch, batch, asyncio.CancelledError]))
        backend = SimpleNamespace(apply=AsyncMock(side_effect=BackendUnavailable()))
        with TemporaryDirectory() as work:
            state = Store(Path(work) / 'adapter.sqlite3')
            state.set_enabled(True)
            runner = TelegramRunner(bot, Ingress(OwnerIdentity(7, 7), state, backend), voice=None, delivery=state)
            runner.send = AsyncMock(return_value=6)
            with patch('app.telegram.runner.asyncio.sleep', new_callable=AsyncMock):
                with self.assertRaises(asyncio.CancelledError):
                    await runner.poll()
            self.assertFalse(state.enabled())
        self.assertEqual(backend.apply.await_count, 3)
        self.assertIn('Проверьте', runner.send.await_args_list[0].args[1])
        self.assertEqual(bot.get_updates.await_args.kwargs['offset'], 10)

    async def test_delivery_waits_for_a_successful_poll(self):
        runner = TelegramRunner(SimpleNamespace(id=33), None, voice=None)
        checked = asyncio.Event()

        async def deliver_one():
            checked.set()
            return False

        task = asyncio.create_task(runner.deliver(SimpleNamespace(deliver_one=deliver_one)))
        try:
            await asyncio.sleep(0)
            self.assertFalse(checked.is_set())
            runner._poll_ready.set()
            await asyncio.wait_for(checked.wait(), timeout=1)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

    def voice_update(self, uid=1, **options):
        incoming = message(**options)
        incoming.text = None
        incoming.voice = SimpleNamespace(duration=1, file_size=8, file_id='fixture')
        return SimpleNamespace(update_id=uid, message=incoming, callback_query=None)

    def with_voice(self, post):
        from app.telegram.deepgram import DeepgramClient

        client = DeepgramClient('synthetic', transport=httpx.MockTransport(post))
        self.addAsyncCleanup(client.aclose)
        backend = SimpleNamespace(read=AsyncMock(return_value=voice_settings()), assistant=AsyncMock(
            return_value=httpx.Response(200, json={'status': 'answer', 'answer': 'Ответ'})))
        runner, state = self.make_runner(backend, voice=VoiceProcessor(client))
        runner.bot.get_file = AsyncMock(return_value=SimpleNamespace(file_path='file.ogg'))
        runner.bot.download_file = AsyncMock(side_effect=lambda path, **kw: kw['destination'].write(b'fake-ogg'))
        self.enterContext(patch('app.telegram.voice._validate_ogg', return_value=500))
        return runner, state, backend

    async def test_voice_disabled_without_key_or_settings(self):
        post = AsyncMock()
        runner, _, backend = self.with_voice(post)
        backend.read.side_effect = [BackendUnavailable(), httpx.Response(403), httpx.Response(200, json={}),
                                    voice_settings(enabled='yes'), voice_settings(enabled=False)]
        for uid in range(5):
            await runner.handle(self.voice_update(uid))
        self.assertIn('/voice', runner.send.await_args.args[1])
        runner.voice = VoiceProcessor(None)
        await runner.handle(self.voice_update(6))
        self.assertIn('DEEPGRAM_API_KEY', runner.send.await_args.args[1])
        self.assertEqual(backend.read.await_count, 5)
        runner.bot.get_file.assert_not_awaited()
        post.assert_not_awaited()
        await runner.handle(SimpleNamespace(update_id=7, message=message(), callback_query=None))
        backend.assistant.assert_awaited_once()

    async def test_unauthorized_voice_never_leaves_bot(self):
        post = AsyncMock()
        runner, _, backend = self.with_voice(post)
        for args in ({'sender': 8}, {'kind': 'group'}, {'chat': 8}):
            await runner.handle(self.voice_update(**args))
        backend.read.assert_not_awaited()
        runner.bot.get_file.assert_not_awaited()
        post.assert_not_awaited()

    async def test_pending_update_after_stt_restart(self):
        post = AsyncMock(side_effect=httpx.ReadTimeout('lost'))
        runner, state, backend = self.with_voice(post)
        runner.send.side_effect = TelegramTransient()
        with self.assertRaises(TelegramTransient):
            await runner.handle(self.voice_update())
        restarted = TelegramRunner(runner.bot, Ingress(OwnerIdentity(7, 7), Store(state._path), backend),
                                   voice=runner.voice)
        restarted.send = AsyncMock(return_value=3)
        await restarted.handle(self.voice_update())
        await restarted.handle(self.voice_update())
        self.assertEqual(post.await_count, 1)
        restarted.send.assert_awaited_once()
        self.assertIn('текст', restarted.send.await_args.args[1])
        runner.bot.get_file.assert_awaited_once()
        backend.assistant.assert_not_awaited()

    async def test_forwarded_voice_command_never_reaches_model_or_settings(self):
        backend = SimpleNamespace(assistant=AsyncMock(return_value=httpx.Response(200, json={'status': 'answer'})),
                                  read=AsyncMock())
        runner, _ = self.make_runner(backend)
        incoming = message()
        incoming.text = '/voice api_key fake'
        incoming.forward_origin = object()
        await runner.handle(SimpleNamespace(update_id=1, message=incoming, callback_query=None))
        backend.assistant.assert_not_awaited()
        backend.read.assert_not_awaited()
        self.assertNotIn('fake', runner.send.await_args.args[1])

    async def test_restart_then_cancel_revokes_saved_voice_confirmation(self):
        for command in ('Отмена', '/start', '/menu', '/help'):
            with self.subTest(command=command):
                backend = SimpleNamespace(read=AsyncMock(return_value=voice_settings(enabled=False)),
                                          apply=AsyncMock(return_value=voice_settings()))
                runner, state = self.make_runner(backend)
                incoming = message()
                incoming.text = '/voice enabled on'
                await runner.handle(SimpleNamespace(update_id=1, message=incoming, callback_query=None))
                confirm = dict(runner.send.await_args.kwargs['buttons'])['Подтвердить']
                ingress = Ingress(OwnerIdentity(7, 7), Store(state._path), backend)
                restarted = TelegramRunner(runner.bot, ingress, voice=None)
                restarted.send = AsyncMock(return_value=4)
                incoming.text = command
                await restarted.handle(SimpleNamespace(update_id=2, message=incoming, callback_query=None))
                await restarted.handle(SimpleNamespace(update_id=3, message=None, callback_query=SimpleNamespace(
                    data=confirm, from_user=SimpleNamespace(id=7), message=message(sender=33), id='cb')))
                backend.apply.assert_not_awaited()
                self.assertIn('устарела', runner.bot.answer_callback_query.await_args.kwargs['text'])

    async def test_voice_setting_success_has_a_receipt(self):
        backend = SimpleNamespace(read=AsyncMock(return_value=voice_settings(enabled=False)),
                                  apply=AsyncMock(return_value=voice_settings()))
        runner, _ = self.make_runner(backend)
        incoming = message()
        incoming.text = '/voice enabled on'
        await runner.handle(SimpleNamespace(update_id=1, message=incoming, callback_query=None))
        confirm = dict(runner.send.await_args.kwargs['buttons'])['Подтвердить']
        await runner.handle(SimpleNamespace(update_id=2, message=None, callback_query=SimpleNamespace(
            data=confirm, from_user=SimpleNamespace(id=7), message=message(sender=33), id='cb')))
        self.assertIn('включён', runner.send.await_args.args[1])
        self.assertFalse(runner.interaction.active())

    async def test_stt_failure_retains_pending_card(self):
        post = AsyncMock(side_effect=[httpx.Response(402), httpx.Response(429), httpx.ReadTimeout('lost'),
                                      transcript('')])
        runner, _, backend = self.with_voice(post)
        for uid, kind in enumerate(('preview', 'clarification', 'due', 'preview_edit')):
            runner.interaction.set(kind, {'title': 'SQL'}, group='card')
            await runner.handle(self.voice_update(uid))
            self.assertEqual((runner.interaction.kind, runner.interaction.group), (kind, 'card'))
            self.assertEqual(runner.interaction.data, {'title': 'SQL'})
        self.assertEqual(len({c.args[1] for c in runner.send.await_args_list}), 4)
        backend.assistant.assert_not_awaited()

    async def test_voice_uses_mock_telegram_download_and_text_assistant(self):
        post = AsyncMock(return_value=transcript('Запиши, что я учил SQL'))
        runner, _, backend = self.with_voice(post)
        await runner.handle(self.voice_update())
        await runner.handle(self.voice_update())
        self.assertEqual(post.await_count, 1)
        self.assertEqual(post.await_args.args[0].content, b'fake-ogg')
        backend.assistant.assert_awaited_once_with('Запиши, что я учил SQL', mode='auto')
        runner.send.assert_awaited_once_with(7, 'Распознано: «Запиши, что я учил SQL»\n\nОтвет')

    async def test_runner_closes_deepgram(self):
        from app.telegram.runner import _run

        for mode, failure in (('', False), ('bad key', False), ('synthetic', False), ('synthetic', True)):
            started = asyncio.Event()

            async def poll():
                started.set()
                await asyncio.Event().wait()

            with self.subTest(mode=mode, failure=failure), TemporaryDirectory() as work, \
                    patch.dict('os.environ', TELEGRAM_OWNER_ID='7', TELEGRAM_CHAT_ID='7',
                               DEEPGRAM_API_KEY=mode, TELEGRAM_STATE_DIR=work), \
                    patch.dict('sys.modules', aiogram=SimpleNamespace(Bot=lambda token: bot)), \
                    patch('app.telegram.runner.BackendClient') as backend, \
                    patch('app.telegram.runner.DeepgramClient') as provider, \
                    patch.object(asyncio.get_running_loop(), 'add_signal_handler'), \
                    patch.object(TelegramRunner, 'poll', side_effect=poll):
                bot = SimpleNamespace(id=1, session=SimpleNamespace(close=AsyncMock()))
                backend.return_value.close = AsyncMock()
                if mode == 'bad key':
                    provider.side_effect = ValueError()
                provider.return_value.aclose = AsyncMock(side_effect=RuntimeError if failure else None)
                task = asyncio.create_task(_run())
                await asyncio.wait_for(started.wait(), 2)
                task.cancel()
                with self.assertRaises(RuntimeError if failure else asyncio.CancelledError):
                    await task
                if not mode:
                    provider.assert_not_called()
                elif mode == 'synthetic':
                    provider.return_value.aclose.assert_awaited_once()
                backend.return_value.close.assert_awaited_once()
                bot.session.close.assert_awaited_once()

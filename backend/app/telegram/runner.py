"""One aiogram polling process. Telegram is never a backend trust boundary."""

import asyncio
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
import logging
import os
from pathlib import Path
import signal
from time import time

from app import latency
from app.telegram.client import BackendClient, BackendUnavailable
from app.telegram.conversation import Interaction
from app.telegram.ingress import Ingress, OwnerIdentity, READ_COMMANDS, Update
from app.telegram.menu import MENU_LABELS, Menu, MenuInputError, _MENU_ACTIONS, _MENU_COMMANDS, limit_text
from app.telegram.state import Store, StoreFull
from app.telegram.voice import VoiceError, VoiceInput, VoiceProcessor
from app.telegram.deepgram import DeepgramClient
from app.voice_settings import VoiceSettingsView


_LOG = logging.getLogger(__name__)
_UNCERTAIN = 'Не удалось подтвердить результат. Проверьте текущие данные в меню перед повтором.'
_VOICE_ERRORS = {
    'disabled': 'Голосовой ввод выключен. Проверьте /voice или напишите текстом.',
    'auth': 'Проверьте DEEPGRAM_API_KEY в приватном env бота. Пока напишите текстом.',
    'credit': 'Deepgram не принял запрос из-за баланса. Напишите текстом.',
    'rate_limit': 'Лимит запросов Deepgram. Попробуйте позже или напишите текстом.',
    'uncertain': 'Результат распознавания неизвестен. Пришлите новую запись или напишите текстом.',
    'limit': 'Превышен лимит. Проверьте /voice, сократите запись до 2 МиБ или напишите текстом.',
    'busy': 'Предыдущее аудио ещё обрабатывается.',
    'timeout': 'Время распознавания истекло. Попробуйте короткое сообщение или текст.',
    'empty': 'В аудио не удалось распознать речь. Повторите запись или напишите текстом.',
    'unavailable': 'Распознавание сейчас недоступно. Напишите сообщение текстом.',
}


class TelegramTransient(Exception):
    def __init__(self, delay=0):
        self.delay = delay


class TelegramUnavailable(Exception):
    pass


async def telegram_call(operation, *, allow_missing=False):
    try:
        return await operation()
    except (TimeoutError, OSError) as error:
        if isinstance(error, TimeoutError):
            latency.mark('timeout')
        raise TelegramTransient() from None
    except Exception as error:
        from aiogram.exceptions import (
            TelegramBadRequest, TelegramConflictError, TelegramForbiddenError, TelegramNetworkError,
            TelegramRetryAfter, TelegramServerError, TelegramUnauthorizedError,
        )

        if isinstance(error, TelegramRetryAfter) and error.retry_after <= 120:
            raise TelegramTransient(error.retry_after) from None
        if isinstance(error, (TelegramNetworkError, TelegramServerError)):
            raise TelegramTransient() from None
        if isinstance(error, (TelegramBadRequest, TelegramForbiddenError)) and allow_missing:
            return None
        if isinstance(error, (TelegramUnauthorizedError, TelegramConflictError, TelegramBadRequest,
                              TelegramForbiddenError, TelegramRetryAfter)):
            raise TelegramUnavailable() from None
        raise


def update_envelope(raw, *, bot_id: int) -> Update:
    callback = raw.callback_query
    message = raw.message if callback is None else callback.message
    return Update(
        update_id=raw.update_id,
        user_id=getattr(getattr(message if callback is None else callback, 'from_user', None), 'id', None),
        chat_id=getattr(getattr(message, 'chat', None), 'id', None),
        chat_type=getattr(getattr(message, 'chat', None), 'type', None),
        message_id=getattr(message, 'message_id', None),
        callback_data=getattr(callback, 'data', None),
        callback_query=callback is not None,
        callback_bot_message=callback is not None and getattr(message, 'date', None) not in (0, None)
        and getattr(getattr(message, 'from_user', None), 'id', None) == bot_id,
    )


def independent_read(raw) -> bool:
    message = getattr(raw, 'message', None)
    return (
        getattr(raw, 'callback_query', None) is None
        and getattr(message, 'text', None) in READ_COMMANDS
        and all(getattr(message, field, None) is None for field in (
            'voice', 'forward_origin', 'forward_date', 'forward_from', 'forward_from_chat', 'forward_sender_name',
        ))
    )


def _assistant_turn(raw) -> bool:
    message = getattr(raw, 'message', None)
    if message is None or getattr(raw, 'callback_query', None) is not None:
        return False
    if getattr(message, 'voice', None) is not None:
        return True
    text = (getattr(message, 'text', None) or '').strip()
    if not text or text in _MENU_ACTIONS or text in _MENU_COMMANDS:
        return False
    return not text.startswith('/') or text.startswith('/ai ')


@dataclass
class _Pending:
    raw: object
    received_ns: int
    received_at: float
    failures: int = 0
    done: bool = False


class TelegramRunner:
    def __init__(self, bot, ingress, *, voice, delivery=None):
        self.bot = bot
        self.ingress = ingress
        self.voice = voice
        self.delivery = delivery
        self.interaction = Interaction()
        self._poll_ready = asyncio.Event()

    async def send(self, chat_id, text, *, buttons=(), menu=False):
        from aiogram.types import (
            InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, LinkPreviewOptions, ReplyKeyboardMarkup,
        )

        with latency.span('render'):
            markup = None
            if buttons:
                markup = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text=label, callback_data=token) for label, token in buttons[index:index + 2]]
                    for index in range(0, len(buttons), 2)
                ])
            elif menu:
                markup = ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=word) for word in row] for row in MENU_LABELS],
                                             resize_keyboard=True, is_persistent=True)
            text = limit_text(text)
            options = LinkPreviewOptions(is_disabled=True)
        with latency.span('send'):
            message = await telegram_call(lambda: self.bot.send_message(
                chat_id=chat_id, text=text, parse_mode=None, link_preview_options=options,
                reply_markup=markup, request_timeout=12,
            ), allow_missing=True)
        if message is None:
            latency.mark('error')
        return message.message_id if message is not None else None

    async def send_file(self, chat_id, filename, content):
        from aiogram.types import BufferedInputFile

        with latency.span('send'):
            delivered = await telegram_call(lambda: self.bot.send_document(
                chat_id=chat_id, document=BufferedInputFile(content, filename=filename), request_timeout=20,
            ), allow_missing=True)

        if delivered is None:
            latency.mark('error')

    async def _voice(self, message, session, menu):
        voice = message.voice
        meta = VoiceInput(duration=voice.duration, size=voice.file_size)

        async def download(target):
            file = await telegram_call(lambda: self.bot.get_file(voice.file_id, request_timeout=8))
            if not file.file_path:
                raise VoiceError('unavailable')
            await telegram_call(lambda: self.bot.download_file(file.file_path, destination=target, seek=False,
                                                                timeout=20))

        try:
            if self.voice is None or self.voice.client is None:
                latency.voice_failure('auth')
                raise VoiceError('auth')
            response = await session.read('/api/voice/settings')
            if response.status_code != 200:
                raise BackendUnavailable()
            config = VoiceSettingsView.model_validate_json(response.content)
            text = await self.voice.process(meta, download, config=config, claim=session.claim_stt)
        except (BackendUnavailable, ValueError):
            latency.voice_failure('unavailable')
            return await menu.send(_VOICE_ERRORS['unavailable'], menu=True)
        except VoiceError as error:
            return await menu.send(_VOICE_ERRORS.get(str(error), _VOICE_ERRORS['unavailable']), menu=True)
        await menu.converse(text, session, voice=True)

    async def _handler(self, raw, session, menu):
        try:
            if raw.message.voice is not None:
                return await self._voice(raw.message, session, menu)
            if raw.message.text is not None:
                if getattr(raw.message, 'forward_origin', None) is not None:
                    return await menu.assistant(raw.message.text[:4000], session)
                return await menu.text(raw.message.text, session)
            return await menu.send('Отправьте текст или голосовое сообщение либо выберите раздел в меню.', menu=True)
        except MenuInputError as error:
            latency.mark('error')
            return await menu.send(str(error))

    async def handle(self, raw, *, received_ns=None, received_at=None):
        with latency.capture(received_ns if received_ns is not None else latency.monotonic_ns()) as timing:
            try:
                await self._process(raw)
            except asyncio.CancelledError:
                latency.mark('cancelled')
                raise
            except Exception:
                latency.mark('error')
                raise
            finally:
                # Telegram dates have second precision. Never add this wall-clock estimate to local spans.
                sent = getattr(raw.message, 'date', None)
                if received_at is not None and isinstance(sent, datetime) and sent.tzinfo is not None:
                    age = received_at - sent.timestamp()
                    if age >= 0:
                        timing.pre_poll_age_ms = round(age * 1000)
                kind = 'callback' if raw.callback_query else 'voice' if getattr(raw.message, 'voice', None) else (
                    'text' if getattr(raw.message, 'text', None) is not None else 'other')
                timing.emit(kind)

    async def _typing(self, chat_id: int) -> None:
        await asyncio.sleep(0.7)
        while True:
            try:
                await self.bot.send_chat_action(chat_id=chat_id, action='typing', request_timeout=2)
            except Exception:
                # Feedback is optional and must never trigger an update retry.
                return
            await asyncio.sleep(4)

    async def _process(self, raw):
        event = update_envelope(raw, bot_id=self.bot.id)
        typing_task = None

        async def stop_typing() -> None:
            nonlocal typing_task
            if typing_task is not None:
                typing_task.cancel()
                # Collect child cancellation while allowing cancellation of handle to propagate.
                await asyncio.gather(typing_task, return_exceptions=True)
                typing_task = None

        async def send(text, **options):
            await stop_typing()
            return await self.send(event.chat_id, text, **options)

        async def send_file(filename, content):
            await stop_typing()
            await self.send_file(event.chat_id, filename, content)

        menu = Menu(send, send_file, delivery=self.delivery, interaction=self.interaction)

        async def handle_message(session):
            nonlocal typing_task
            if raw.message.text is not None or raw.message.voice is not None:
                typing_task = asyncio.create_task(self._typing(event.chat_id))
            try:
                return await self._handler(raw, session, menu)
            finally:
                await stop_typing()

        async def handle_button(session, action):
            try:
                await menu.callback(session, action)
            except MenuInputError as error:
                latency.mark('error')
                await send(str(error), menu=True)

        if event.callback_query:
            outcome = await self.ingress.handle(event, ui_handler=handle_button)
        elif independent_read(raw):
            outcome = await self.ingress.handle_read(event, raw.message.text, send)
        else:
            outcome = await self.ingress.handle(event, handle_message)
        if outcome.status == 'uncertain':
            latency.mark('uncertain')
        if outcome.status == 'unauthorized':
            return
        if outcome.status == 'uncertain' and not event.callback_query:
            await send(_VOICE_ERRORS['uncertain'] if raw.message.voice is not None else _UNCERTAIN)
            return
        result = outcome.value if outcome.status == 'handled' else None
        if event.callback_query:
            reply = None
            if outcome.status == 'stale':
                reply = 'Кнопка устарела. Откройте нужный раздел или повторите запрос.'
            elif outcome.status == 'duplicate':
                reply = 'Уже обработано.'
            elif outcome.status == 'uncertain':
                reply = _UNCERTAIN
            elif getattr(result, 'status_code', 200) >= 400:
                reply = 'Действие устарело или недоступно. Обновите карточку и проверьте данные.'
            with latency.span('send'):
                delivered = await telegram_call(lambda: self.bot.answer_callback_query(
                    raw.callback_query.id, text=reply, request_timeout=8), allow_missing=True)
            if delivered is None:
                latency.mark('error')
        if getattr(result, 'status_code', None) is not None:
            if not result.is_success:
                latency.mark('error')
            if result.is_success:
                body = result.json()
                if 'results' in body:
                    review = None
                    if body.get('request_id') and body['request_id'] == self.interaction.data.get('request_id'):
                        review = self.interaction.data
                        self.interaction.clear()
                    await menu.receipt(None, result, actions=outcome.command_actions, review=review)
                elif body.keys() == VoiceSettingsView.model_fields.keys():
                    if self.interaction.kind == 'voice_settings':
                        self.interaction.clear()
                    state = 'включён' if body['enabled'] else 'выключен'
                    await send(f'Настройки сохранены. Голосовой ввод {state}.')
                elif body.get('status') in {'approved', 'rejected'}:
                    await send('Предложение подтверждено.' if body['status'] == 'approved' else 'Предложение отклонено.')
                elif not event.callback_query:
                    await send('Готово.')
            elif not event.callback_query:
                await send('Действие не выполнено. Обновите данные и повторите запрос.')

    async def poll(self):
        offset, delay = None, 1
        pending: dict[int, _Pending] = {}
        running: dict[int, asyncio.Task] = {}
        fetch = True

        def start(item):
            uid = item.raw.update_id
            if uid not in running:
                running[uid] = asyncio.create_task(self.handle(
                    item.raw, received_ns=item.received_ns, received_at=item.received_at,
                ))

        try:
            while True:
                if fetch or not pending:
                    try:
                        updates = await telegram_call(lambda: self.bot.get_updates(
                            offset=offset, timeout=0 if pending else 25, limit=100,
                            allowed_updates=['message', 'callback_query'], request_timeout=35,
                        ))
                    except TelegramTransient as error:
                        await asyncio.sleep(max(delay, error.delay))
                        delay = min(delay * 2, 30)
                        continue
                    received_ns, received_at = latency.monotonic_ns(), time()
                    self._poll_ready.set()
                    if not updates and not pending:
                        offset, delay = None, 1
                        continue
                    for raw in updates:
                        if len(pending) == 100:
                            break
                        if offset is None or raw.update_id >= offset:
                            pending.setdefault(raw.update_id, _Pending(raw, received_ns, received_at))
                    if not pending:
                        await asyncio.sleep(0.4)
                        continue
                    fetch = False

                # Only reads may pass an earlier turn. Stop scanning at any
                # potential write, even if it hasn't started yet.
                start(next(iter(pending.values())))
                timeout = None
                for item in pending.values():
                    if item.done:
                        continue
                    if independent_read(item.raw):
                        start(item)
                        break
                    if not _assistant_turn(item.raw):
                        break
                else:
                    # Telegram repeats the unacknowledged prefix. Only ask
                    # for new arrivals when there is space beyond that prefix.
                    if len(pending) < 100:
                        timeout = 0.4

                finished, _ = await asyncio.wait(
                    running.values(), timeout=timeout, return_when=asyncio.FIRST_COMPLETED,
                )
                fetch = not finished
                retry = None
                for uid, task in list(running.items()):
                    if task not in finished:
                        continue
                    del running[uid]
                    item = pending[uid]
                    try:
                        task.result()
                    except (BackendUnavailable, TelegramTransient, StoreFull) as error:
                        if isinstance(error, TelegramTransient):
                            item.failures += 1
                        if item.failures < 3:
                            retry = max(retry or delay, getattr(error, 'delay', 0))
                            continue
                        _LOG.warning('An update exhausted Telegram delivery retries.')
                    item.done = True

                while pending:
                    uid = next(iter(pending))
                    if not pending[uid].done:
                        break
                    del pending[uid]
                    offset = uid + 1
                if retry is not None:
                    await asyncio.sleep(retry)
                    delay = min(delay * 2, 30)
                    fetch = True
                elif finished:
                    delay = 1
        finally:
            for task in running.values():
                task.cancel()
            await asyncio.gather(*running.values(), return_exceptions=True)

    async def deliver(self, notifications):
        await self._poll_ready.wait()
        delay = 1
        while True:
            try:
                delivered = await notifications.deliver_one()
                delay = 1
                await asyncio.sleep(1 if delivered else 5)
            except (BackendUnavailable, TelegramTransient, TelegramUnavailable) as error:
                await asyncio.sleep(max(delay, getattr(error, 'delay', 0)))
                delay = min(delay * 2, 30)


async def _run():
    from aiogram import Bot
    from app.telegram.notification_transport import DeliveryRejected, NotificationTransport

    identity = OwnerIdentity.from_config(os.getenv('TELEGRAM_OWNER_ID', ''), os.getenv('TELEGRAM_CHAT_ID', ''))
    token = os.getenv('TELEGRAM_BOT_TOKEN', '')
    state_dir = Path(os.getenv('TELEGRAM_STATE_DIR', '/state'))
    bot = Bot(token)
    backend = BackendClient(os.getenv('LIFEOS_API_URL', 'http://api:8000'), os.getenv('LIFEOS_OWNER_TOKEN', ''))
    root = asyncio.current_task()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGINT, signal.SIGTERM):
        with suppress(NotImplementedError):
            loop.add_signal_handler(signum, root.cancel)
    client = None
    try:
        if key := os.getenv('DEEPGRAM_API_KEY'):
            with suppress(ValueError):
                client = DeepgramClient(key)
        voice = VoiceProcessor(client)
        state_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
        db = state_dir / f'{bot.id}-{identity.user_id}-{identity.chat_id}.sqlite3'
        preferences = Store(db)
        ingress = Ingress(identity, preferences, backend)
        runner = TelegramRunner(bot, ingress, voice=voice, delivery=preferences)

        async def send_notification(text):
            if await runner.send(identity.chat_id, text) is None:
                raise DeliveryRejected()

        outbox = NotificationTransport(backend, preferences, send_notification)
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(runner.poll())
            tasks.create_task(runner.deliver(outbox))
    finally:
        try:
            if client is not None:
                await client.aclose()
        finally:
            try:
                await backend.close()
            finally:
                await bot.session.close()


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    try:
        asyncio.run(_run())
    except (KeyboardInterrupt, asyncio.CancelledError):
        return 0
    except Exception:
        _LOG.error('Telegram bot stopped. Check the bot token, owner configuration and polling status.')
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

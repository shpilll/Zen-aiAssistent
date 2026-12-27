from datetime import UTC, datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from app.activity.models import Activity
from app.agent.limits import AgentLimits
from app.db.database import Base, make_engine
from app.db.models import Task, TaskStatusHistory
from app.main import app
from app.rag.wiring import open_providers
from app.telegram.client import BackendClient
from app.telegram.ingress import Ingress, OwnerIdentity, Update
from app.telegram.menu import Menu
from app.telegram.state import Store


class BotNoKeyTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        schema = 'telegram_bot_test_' + uuid4().hex
        engine = make_engine().execution_options(schema_translate_map={None: schema})
        self.addCleanup(engine.dispose)
        with engine.begin() as conn:
            conn.execute(CreateSchema(schema))
            Base.metadata.create_all(conn)

        def drop():
            with engine.begin() as conn:
                conn.execute(DropSchema(schema, cascade=True))

        self.addCleanup(drop)
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        token = 'synthetic-telegram-bot-owner-test'
        self.enterContext(patch.dict('os.environ', {'LIFEOS_OWNER_TOKEN': token, 'OPENROUTER_API_KEY': ''}))
        ai = self.enterContext(open_providers())
        self.enterContext(patch.object(app.state, 'engine', engine, create=True))
        self.enterContext(patch.object(app.state, 'ai', ai, create=True))
        self.enterContext(patch.object(app.state, 'agent_limits', AgentLimits(), create=True))
        self.backend = BackendClient('http://lifeos.test', token, transport=httpx.ASGITransport(app=app))
        self.addAsyncCleanup(self.backend.close)
        self.store_path = Path(temporary.name) / 'state.sqlite3'
        self.engine = engine

    async def test_voice_settings_confirmation_and_stale_etag(self):
        now = 100
        ingress = Ingress(OwnerIdentity(7, 7), Store(self.store_path, clock=lambda: now), self.backend)
        send = AsyncMock(return_value=100)
        menu = Menu(send, AsyncMock(), clock=lambda: datetime(2026, 12, 27, 21, tzinfo=UTC))
        path = '/api/voice/settings'

        async def handle(uid, text, *, voice=False):
            return await ingress.handle(Update(uid, 7, 7, 'private', message_id=uid),
                                        lambda s: menu.converse(text, s, voice=True) if voice else menu.text(text, s))

        async def click(uid, token):
            button = Update(uid, 7, 7, 'private', callback_data=token, message_id=100, callback_bot_message=True)
            return await ingress.handle(button, ui_handler=menu.callback)

        def buttons():
            return dict(send.await_args.kwargs['buttons'])

        await handle(1, '/voice enabled on')
        self.assertIn('Deepgram', send.await_args.args[0])
        self.assertFalse((await self.backend.read(path)).json()['enabled'])
        card = buttons()
        await click(2, card['Отменить'])
        self.assertEqual((await click(3, card['Подтвердить'])).status, 'stale')
        await handle(4, '/voice enabled on')
        now += 601
        self.assertEqual((await click(5, buttons()['Подтвердить'])).status, 'stale')
        await handle(6, '/voice enabled on')
        current = await self.backend.read(path)
        config = current.json()
        del config['version']
        await self.backend.apply(method='PUT', path=path, body=dict(config, language='uk'),
                                 if_match=current.headers['etag'])
        self.assertEqual((await click(7, buttons()['Подтвердить'])).value.status_code, 412)
        self.assertFalse((await self.backend.read(path)).json()['enabled'])
        await handle(70, '/voice enabled on')
        superseded = buttons()['Подтвердить']
        menu.interaction.clear()  # A restart loses the in-memory group.
        await handle(71, '/voice enabled off')
        self.assertEqual((await click(72, superseded)).status, 'stale')
        await handle(8, '/voice enabled on')
        confirm = buttons()['Подтвердить']
        self.assertTrue((await click(9, confirm)).value.json()['enabled'])
        self.assertEqual((await click(10, confirm)).status, 'stale')

        schedule = '/api/schedule/settings'
        current = await self.backend.read(schedule)
        response = await self.backend.apply(method='PATCH', path=schedule, body={'timezone': 'UTC'},
                                            if_match=current.headers['etag'])
        self.assertEqual(response.status_code, 200)
        await handle(11, 'Создай задачу Макет завтра в 7.', voice=True)
        self.assertNotIn('buttons', send.await_args.kwargs)
        await handle(12, 'Послезавтра в семь вечера.', voice=True)
        old = buttons()['Создать']
        await click(13, buttons()['Изменить'])
        await handle(14, 'завтра в 20:00')
        self.assertEqual((await click(15, old)).status, 'stale')
        confirm = buttons()['Создать']
        self.assertEqual((await click(16, confirm)).value.status_code, 200)
        self.assertEqual((await click(17, confirm)).status, 'stale')
        task, = (await self.backend.read('/api/tasks')).json()
        self.assertEqual(task['title'], 'Макет')
        self.assertEqual(datetime.fromisoformat(task['due_at']), datetime(2026, 12, 28, 20, tzinfo=UTC))

    async def test_real_owner_api_manual_workflow_remains_usable_after_no_key(self):
        backend, engine, store_path = self.backend, self.engine, self.store_path
        ingress = Ingress(OwnerIdentity(7, 7), Store(store_path), backend)
        send, upload = AsyncMock(return_value=100), AsyncMock()
        menu = Menu(send, upload)

        async def handle(update_id, text):
            return await ingress.handle(Update(update_id, 7, 7, 'private', message_id=update_id),
                                        lambda session: menu.text(text, session))

        await handle(1, '/ai query Что сегодня?')
        self.assertIn('«Задачи»', send.await_args.args[0])
        await handle(2, '/add Подготовиться к собеседованию')
        self.assertIn('Задача создана «Подготовиться к собеседованию»', send.await_args.args[0])
        ingress = Ingress(OwnerIdentity(7, 7), Store(store_path), backend)
        duplicate = await handle(2, '/add Подготовиться к собеседованию')
        self.assertEqual(duplicate.status, 'duplicate')
        await handle(3, '/timer start 1')
        await handle(4, '/timer stop')
        await handle(5, '/status 1 done')
        await handle(6, '/export tasks')
        path, raw = upload.await_args.args
        self.assertEqual(path, 'lifeos-tasks.json')
        task, = json.loads(raw)['rows']
        self.assertEqual((task['title'], task['status']), ('Подготовиться к собеседованию', 'done'))

        async def click(update_id, token):
            button = Update(update_id, 7, 7, 'private', callback_data=token, message_id=100,
                            callback_bot_message=True)
            return await ingress.handle(button, ui_handler=menu.callback)

        await handle(7, 'Добавить задачу')
        await handle(8, 'Проверить мастер задач')
        token = dict(send.await_args.kwargs['buttons'])['Без срока']
        self.assertEqual((await click(9, token)).status, 'handled')
        token = dict(send.await_args.kwargs['buttons'])['Создать']
        created = await click(10, token)
        self.assertEqual(created.value.status_code, 200)
        self.assertEqual((await click(10, token)).status, 'duplicate')
        self.assertEqual((await click(11, token)).status, 'stale')

        await handle(12, 'Задачи')
        token = dict(send.await_args.kwargs['buttons'])['Проверить мастер задач']
        await click(13, token)
        token = dict(send.await_args.kwargs['buttons'])['Завершить']
        await click(14, token)
        token = dict(send.await_args.kwargs['buttons'])['Завершить']
        self.assertEqual((await click(15, token)).value.status_code, 200)
        await handle(16, '/tasks')
        self.assertIn('Проверить мастер задач', send.await_args.args[0])
        rows = (await backend.read('/api/tasks')).json()
        task, = [row for row in rows if row['title'] == 'Проверить мастер задач']
        self.assertEqual(task['status'], 'done')
        with Session(engine) as db:
            self.assertCountEqual(db.execute(select(Task.title, Task.status)).all(),
                                  [('Подготовиться к собеседованию', 'done'), ('Проверить мастер задач', 'done')])
            transitions = db.execute(select(TaskStatusHistory.task_id, TaskStatusHistory.to_status)).all()
            self.assertCountEqual(transitions, [(1, 'done'), (task['id'], 'done')])
            self.assertEqual(db.scalar(select(func.count()).select_from(Activity)), 1)

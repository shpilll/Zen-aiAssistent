import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from app.telegram.runner import TelegramRunner, TelegramTransient
from app.telegram.state import StoreFull


def update(uid, text):
    return SimpleNamespace(update_id=uid, callback_query=None, message=SimpleNamespace(text=text, voice=None))


class PollingTests(unittest.IsolatedAsyncioTestCase):
    async def test_later_read_passes_slow_turn_once_but_never_passes_write(self):
        slow = update(4, 'hello')
        batch = [slow, update(9, '/tasks'), update(15, '/add SQL'), update(28, '/stats')]
        offsets, started = [], []
        release, repeated = asyncio.Event(), asyncio.Event()

        async def fetch(*, offset, **kwargs):
            offsets.append(offset)
            if offset == 29:
                raise asyncio.CancelledError
            if len(offsets) == 3:
                repeated.set()
            return batch[:len(offsets)] if len(offsets) < 3 else batch

        async def handle(raw, **kwargs):
            started.append(raw.update_id)
            if raw is slow:
                await release.wait()

        runner = TelegramRunner(SimpleNamespace(get_updates=fetch), None, voice=None)
        runner.handle = handle
        task = asyncio.create_task(runner.poll())
        try:
            await asyncio.wait_for(repeated.wait(), 2)
            self.assertEqual(started, [4, 9])
            self.assertEqual(offsets, [None, None, None])
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
            self.assertEqual(started, [4, 9, 15, 28])
            self.assertEqual(offsets[-1], 29)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_full_store_never_acknowledges_unclaimed_update(self):
        batch = [update(5, '/add SQL'), update(8, '/tasks')]
        fetch = AsyncMock(side_effect=[batch, batch, batch, asyncio.CancelledError])
        runner = TelegramRunner(SimpleNamespace(get_updates=fetch), None, voice=None)
        runner.handle = AsyncMock(side_effect=StoreFull())
        with patch('asyncio.sleep', new_callable=AsyncMock), self.assertRaises(asyncio.CancelledError):
            await runner.poll()
        self.assertEqual([call.kwargs['offset'] for call in fetch.await_args_list], [None] * 4)
        self.assertEqual([call.args[0].update_id for call in runner.handle.await_args_list], [5] * 3)

    async def test_full_batch_starts_only_one_read_and_cancels_both_workers(self):
        batch = [update(4, '/ai auto hello')] + [update(i, '/tasks') for i in range(5, 104)]
        fetch = AsyncMock(side_effect=[batch, AssertionError('full window polled again')])
        runner = TelegramRunner(SimpleNamespace(get_updates=fetch), None, voice=None)
        active = set()
        ready = asyncio.Event()

        async def handle(raw, **kwargs):
            active.add(raw.update_id)
            if len(active) == 2:
                ready.set()
            try:
                await asyncio.Event().wait()
            finally:
                active.remove(raw.update_id)

        runner.handle = handle
        task = asyncio.create_task(runner.poll())
        try:
            await asyncio.wait_for(ready.wait(), 1)
            await asyncio.sleep(0)
            self.assertEqual(active, {4, 5})
            self.assertEqual(fetch.await_count, 1)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.assertFalse(active)

    async def test_stale_redelivery_does_not_restart_or_advance_past_read(self):
        batch = [update(3, '/tasks'), update(7, '/status SQL')]
        fetch = AsyncMock(side_effect=[batch, batch, asyncio.CancelledError])
        runner = TelegramRunner(SimpleNamespace(get_updates=fetch), None, voice=None)
        release, started = asyncio.Event(), asyncio.Event()
        ids = []

        async def handle(raw, **kwargs):
            ids.append(raw.update_id)
            if raw.update_id == 3:
                started.set()
                await release.wait()

        runner.handle = handle
        task = asyncio.create_task(runner.poll())
        try:
            await asyncio.wait_for(started.wait(), 1)
            await asyncio.sleep(0)
            self.assertEqual(ids, [3])
            release.set()
            with self.assertRaises(asyncio.CancelledError):
                await asyncio.wait_for(task, 1)
            self.assertEqual(ids, [3, 7])
            self.assertEqual([call.kwargs['offset'] for call in fetch.await_args_list], [None, 8, 8])
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def test_transient_read_retry_keeps_completed_turn_acknowledged(self):
        batch = [update(3, 'hello'), update(7, '/tasks'), update(12, '/add SQL')]
        offsets, ids = [], []
        turn_done = asyncio.Event()

        async def fetch(*, offset, **kwargs):
            offsets.append(offset)
            if len(offsets) == 3:
                raise asyncio.CancelledError
            return batch

        async def handle(raw, **kwargs):
            ids.append(raw.update_id)
            if raw.update_id == 3:
                turn_done.set()
            if raw.update_id == 7 and ids.count(7) == 1:
                await turn_done.wait()
                raise TelegramTransient()

        runner = TelegramRunner(SimpleNamespace(get_updates=fetch), None, voice=None)
        runner.handle = handle
        with patch('asyncio.sleep', new_callable=AsyncMock), self.assertRaises(asyncio.CancelledError):
            await runner.poll()
        self.assertEqual(ids, [3, 7, 7, 12])
        self.assertEqual(offsets, [None, 4, 13])

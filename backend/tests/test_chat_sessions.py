import asyncio
import json
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from _imports import BACKEND_ROOT as ROOT
from app.accounts.models import User

FIRST_USER = User(1, 'First', 'admin')
SECOND_USER = User(2, 'Second', 'admin')


def parse_sse_frames(raw_text: str) -> list[tuple[str, dict]]:
    frames = []
    for block in raw_text.split('\n\n'):
        block = block.strip()
        if not block:
            continue
        event_name = 'message'
        data_lines = []
        for line in block.splitlines():
            if line.startswith('event:'):
                event_name = line[6:].strip()
            elif line.startswith('data:'):
                data_lines.append(line[5:].strip())
        frames.append((event_name, json.loads('\n'.join(data_lines))))
    return frames


class ChatSessionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        from app.chat.scheduler import ChatSessions
        self.sessions = ChatSessions(None, max_running=2, max_waiting=2, wait_timeout=0.2)
        self.release = threading.Event()
        self.addCleanup(self.release.set)

    async def wait_until_entered(self, entered):
        self.assertTrue(await asyncio.to_thread(entered.wait, 3))

    async def test_different_accounts_can_run_while_first_is_blocked(self):
        entered = threading.Event()

        def run(self_, entry, user, text):
            if user.id == FIRST_USER.id:
                entered.set()
                self.release.wait(3)
            return text

        with patch.object(type(self.sessions), '_run', run):
            first = asyncio.create_task(self.sessions.send(FIRST_USER, 'first'))
            try:
                await self.wait_until_entered(entered)
                self.assertEqual(await asyncio.wait_for(self.sessions.send(SECOND_USER, 'other'), 1), 'other')
                self.assertFalse(first.done())
            finally:
                self.release.set()
                await first

    async def test_cancellation_keeps_account_busy_until_worker_finishes(self):
        from app.chat.errors import ChatNotStarted
        entered = threading.Event()
        calls = []

        def run(self_, entry, user, text):
            calls.append(text)
            if text == 'first':
                entered.set()
                self.release.wait(3)
            return text

        with patch.object(type(self.sessions), '_run', run):
            first = asyncio.create_task(self.sessions.send(FIRST_USER, 'first'))
            try:
                await self.wait_until_entered(entered)
                first.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await first
                with self.assertRaises(ChatNotStarted) as busy:
                    async with self.sessions.maintenance(FIRST_USER.id):
                        self.fail('cannot clear while a detached chat is running')
                self.assertEqual(busy.exception.status_code, 409)
                with self.assertRaises(ChatNotStarted) as timed_out:
                    await self.sessions.send(FIRST_USER, 'must not run')
                self.assertEqual(timed_out.exception.status_code, 503)
                self.assertEqual(calls, ['first'])
            finally:
                self.release.set()
            self.assertEqual(await self.sessions.send(FIRST_USER, 'next'), 'next')
            self.assertEqual(calls, ['first', 'next'])

    async def test_maintenance_discards_cached_memories_and_blocks_new_turns_for_the_account(self):
        from app.chat.errors import ChatNotStarted

        seen_counts = []

        def run(self_, entry, user, text):
            seen_counts.append(len(entry.memories))
            entry.memories[99] = SimpleNamespace(conversation_id=99)
            return text

        with patch.object(type(self.sessions), '_run', run):
            await self.sessions.send(FIRST_USER, 'before')
            async with self.sessions.maintenance(FIRST_USER.id):
                with self.assertRaises(ChatNotStarted):
                    await self.sessions.send(FIRST_USER, 'blocked')
                self.assertEqual(await self.sessions.send(SECOND_USER, 'other'), 'other')
            await self.sessions.send(FIRST_USER, 'after')
        self.assertEqual(seen_counts, [0, 0, 0])

    async def test_global_and_account_queue_limits(self):
        from app.chat.errors import ChatNotStarted
        from app.chat.scheduler import ChatSessions
        self.sessions = ChatSessions(None, max_running=1, max_waiting=1, wait_timeout=1)
        entered = threading.Event()

        def run(self_, entry, user, text):
            if text == 'first':
                entered.set()
                self.release.wait(3)
            return text

        with patch.object(type(self.sessions), '_run', run):
            first = asyncio.create_task(self.sessions.send(FIRST_USER, 'first'))
            waiting = None
            try:
                await self.wait_until_entered(entered)
                waiting = asyncio.create_task(self.sessions.send(FIRST_USER, 'second'))
                await asyncio.sleep(0)
                with self.assertRaises(ChatNotStarted) as duplicate:
                    await self.sessions.send(FIRST_USER, 'third')
                self.assertEqual(duplicate.exception.status_code, 429)
                with self.assertRaises(ChatNotStarted) as full:
                    await self.sessions.send(SECOND_USER, 'busy')
                self.assertEqual(full.exception.status_code, 503)
            finally:
                self.release.set()
                await first
                if waiting is not None:
                    self.assertEqual(await waiting, 'second')

    async def test_waiting_turn_is_rejected_if_it_gets_a_slot_after_deadline(self):
        from app.chat.errors import ChatNotStarted
        from app.chat.scheduler import ChatSessions
        self.sessions = ChatSessions(None, max_running=1, wait_timeout=1)
        self.addAsyncCleanup(self.sessions.drain)
        entered = threading.Event()
        calls = []
        now = 10.0

        def run(self_, entry, user, text):
            calls.append(text)
            if text == 'first':
                entered.set()
                self.release.wait(3)
            return text

        with (
            patch.object(ChatSessions, '_run', run),
            patch('app.chat.scheduler.perf_counter', side_effect=lambda: now),
        ):
            first = asyncio.create_task(self.sessions.send(FIRST_USER, 'first'))
            try:
                await self.wait_until_entered(entered)
                queued = asyncio.create_task(self.sessions.send(SECOND_USER, 'too late'))
                await asyncio.sleep(0)
                now = 11.1
            finally:
                self.release.set()
                await first
            with self.assertRaises(ChatNotStarted) as late:
                await queued
            self.assertEqual(late.exception.status_code, 503)
            self.assertEqual(await self.sessions.send(SECOND_USER, 'next'), 'next')
            self.assertEqual(calls, ['first', 'next'])

    async def test_shutdown_finishes_an_admitted_turn_and_rejects_new_turns(self):
        from app.chat.errors import ChatNotStarted
        entered = threading.Event()

        def run(self_, entry, user, text):
            entered.set()
            self.release.wait(3)
            return text

        with patch.object(type(self.sessions), '_run', run):
            first = asyncio.create_task(self.sessions.send(FIRST_USER, 'first'))
            shutdown = None
            try:
                await self.wait_until_entered(entered)
                first.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await first
                shutdown = asyncio.create_task(self.sessions.drain())
                await asyncio.sleep(0)
                self.assertFalse(shutdown.done())
                with self.assertRaises(ChatNotStarted):
                    await self.sessions.send(SECOND_USER, 'must not run')
            finally:
                self.release.set()
                if shutdown is not None:
                    await shutdown

    async def test_failed_memory_load_can_be_retried(self):
        calls = 0

        def runner(text, memory, agents, **kwargs):
            return {'saved': True, 'conversation': {'id': 7, 'title': 'T', 'created_at': 1, 'updated_at': 1},
                    'turn': {'turn_index': 0, 'user': text, 'answer': 'ok', 'parts': [], 'created_at': 1},
                    'memory': memory}

        self.sessions._runner = runner
        fake_mem = SimpleNamespace(conversation_id=7, refresh_if_needed=lambda: None)

        def load_mem(entry, uid, cid):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise OSError('DB down')
            return fake_mem

        with (
            patch.object(type(self.sessions), '_snapshot_agents', return_value=(object(), object())),
            patch.object(type(self.sessions), '_get_or_load_memory', side_effect=load_mem),
        ):
            with self.assertRaises(OSError):
                await self.sessions.send(FIRST_USER, 'first attempt', conversation_id=7)
            result = await self.sessions.send(FIRST_USER, 'retry', conversation_id=7)
            self.assertEqual(result['turn']['user'], 'retry')
            self.assertEqual(calls, 2)


class ChatStreamRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_rejects_blank_oversized_and_missing_conversation_with_json_before_sse(self):
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from app.api.chat import router as chat_router
        from app.chat.errors import ChatNotStarted
        from app.chat.scheduler import ChatSessions
        from app.config.system_config import ChatConfig, SystemConfig

        sessions = ChatSessions(None)
        self.addAsyncCleanup(sessions.drain)
        app = FastAPI()
        app.state.system_config = SystemConfig(chat=ChatConfig(max_message_chars=4))
        app.state.chat = sessions
        app.include_router(chat_router)

        @app.middleware('http')
        async def authenticate(request, call_next):
            request.state.user = FIRST_USER
            return await call_next(request)

        with patch.object(ChatSessions, '_snapshot_agents', return_value=(object(), object())):
            async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
                for text in ('', '   \n\t ', '12345', '😀' * 5):
                    with self.subTest(text=repr(text)):
                        response = await client.post('/chat/stream', json={'user_input': text, 'turn_id': 't1'})
                        self.assertEqual(response.status_code, 422)
                        self.assertEqual(response.json()['detail']['code'], 'CHAT_NOT_STARTED')

                invalid_conv = await client.post(
                    '/chat/stream', json={'user_input': '你好', 'conversation_id': 0, 'turn_id': 't2'},
                )
                self.assertEqual(invalid_conv.status_code, 404)
                self.assertEqual(invalid_conv.json()['detail']['code'], 'CHAT_NOT_STARTED')

        with patch.object(ChatSessions, '_snapshot_agents', side_effect=ChatNotStarted(503, '模型未就绪')):
            async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
                unready = await client.post('/chat/stream', json={'user_input': '你好', 'turn_id': 't3'})
                self.assertEqual(unready.status_code, 503)
                self.assertEqual(unready.json()['detail']['code'], 'CHAT_NOT_STARTED')

    async def test_sse_stream_emits_ordered_events_and_cancel_discards_turn_without_saving(self):
        from fastapi import FastAPI
        from httpx import ASGITransport, AsyncClient
        from app.api.chat import router as chat_router
        from app.chat.progress import check_cancelled
        from app.chat.scheduler import ChatSessions
        from app.config.system_config import SystemConfig

        tool_entered = threading.Event()
        release_tool = threading.Event()
        self.addCleanup(release_tool.set)
        saved_inputs = []

        def fake_runner(text, memory, agents, *, emit=None, before_commit=None, **kwargs):
            check_cancelled()
            if emit is not None:
                emit('token', {'text': '正在查询'})
                emit('tool_start', {'id': 'c1', 'name': 'get_weather', 'args': {'city': '杭州'}})
            if text == 'cancel-me':
                tool_entered.set()
                release_tool.wait(3)
            if text == 'late-cancel':
                if before_commit is not None:
                    before_commit()
                tool_entered.set()
                release_tool.wait(3)
            elif before_commit is not None:
                before_commit()
            else:
                check_cancelled()
            if emit is not None:
                emit('tool_end', {'id': 'c1', 'name': 'get_weather', 'status': 'ok', 'output': '晴 20°C'})
                emit('token', {'text': '\n杭州今天晴。'})
            saved_inputs.append(text)
            parts = [
                {'type': 'text', 'text': '正在查询'},
                {'type': 'tool', 'id': 'c1', 'name': 'get_weather', 'args': {'city': '杭州'}, 'status': 'ok', 'output': '晴 20°C'},
                {'type': 'text', 'text': '\n杭州今天晴。'},
            ]
            return {
                'saved': True,
                'conversation': {'id': 12, 'title': '查杭州天气', 'created_at': 1000, 'updated_at': 1000},
                'turn': {
                    'turn_index': 0,
                    'user': text,
                    'answer': '正在查询\n杭州今天晴。',
                    'parts': parts,
                    'created_at': 1000,
                },
                'memory': None,
            }

        sessions = ChatSessions(None, runner=fake_runner, max_running=2, max_waiting=2, wait_timeout=1.0)
        self.addAsyncCleanup(sessions.drain)
        app = FastAPI()
        app.state.system_config = SystemConfig()
        app.state.chat = sessions
        app.include_router(chat_router)

        @app.middleware('http')
        async def authenticate(request, call_next):
            request.state.user = FIRST_USER
            return await call_next(request)

        with patch.object(ChatSessions, '_snapshot_agents', return_value=(object(), object())):
            async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
                completed = await client.post(
                    '/chat/stream', json={'user_input': '查杭州天气', 'conversation_id': None, 'turn_id': 'turn_ok'},
                )
                self.assertEqual(completed.status_code, 200)
                self.assertIn('text/event-stream', completed.headers['content-type'])
                self.assertEqual(completed.headers.get('x-accel-buffering'), 'no')
                frames = parse_sse_frames(completed.text)
                self.assertEqual([name for name, _ in frames], [
                    'start', 'token', 'tool_start', 'tool_end', 'token', 'done',
                ])
                self.assertEqual(frames[0][1], {'conversation_id': None, 'turn_id': 'turn_ok'})
                self.assertEqual(frames[-1][1]['conversation']['id'], 12)
                self.assertTrue(frames[-1][1]['saved'])

                in_flight = asyncio.create_task(
                    client.post('/chat/stream', json={'user_input': 'cancel-me', 'turn_id': 'turn_cancel'}),
                )
                self.assertTrue(await asyncio.to_thread(tool_entered.wait, 3))
                cancel_res = await client.post('/chat/cancel', json={'turn_id': 'turn_cancel'})
                self.assertEqual(cancel_res.json(), {'ok': True, 'cancelled': True})
                release_tool.set()
                cancelled_res = await in_flight
                self.assertEqual(cancelled_res.status_code, 200)
                cancelled_frames = parse_sse_frames(cancelled_res.text)
                self.assertEqual(cancelled_frames[-1], ('cancelled', {}))
                self.assertEqual(saved_inputs, ['查杭州天气'])

                # 一旦进入落库阶段（before_commit 已获取），迟到的取消请求返回 cancelled=False 且正常返回 done。
                tool_entered.clear()
                release_tool.clear()
                committing_req = asyncio.create_task(
                    client.post('/chat/stream', json={'user_input': 'late-cancel', 'turn_id': 'turn_committed'}),
                )
                self.assertTrue(await asyncio.to_thread(tool_entered.wait, 3))
                late_cancel = await client.post('/chat/cancel', json={'turn_id': 'turn_committed'})
                self.assertEqual(late_cancel.json(), {'ok': True, 'cancelled': False})
                release_tool.set()
                committed_res = await committing_req
                self.assertEqual(parse_sse_frames(committed_res.text)[-1][0], 'done')
                self.assertEqual(saved_inputs, ['查杭州天气', 'late-cancel'])

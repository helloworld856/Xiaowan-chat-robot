import asyncio
import tempfile
import threading
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx

import _imports
from app.llm.personal_models import ActivePersonalModel, PersonalModel, PersonalModelStore


def model(name):
    return PersonalModel(model_merchant='deepseek', model_name=name, api_key=f'{name}-test-key')


def agents():
    def client():
        transport = httpx.MockTransport(lambda request: httpx.Response(200))
        return SimpleNamespace(
            http_client=httpx.Client(transport=transport),
            http_async_client=httpx.AsyncClient(transport=transport),
        )

    return client(), SimpleNamespace(bound=client())


class PersonalModelCacheTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.root = Path(root.name)

    def assert_closed(self, pair, closed=True):
        for client in (pair[0], pair[1].bound):
            self.assertEqual(client.http_client.is_closed, closed)
            self.assertEqual(client.http_async_client.is_closed, closed)

    def test_forget_and_replacement_close_both_models(self):
        store = PersonalModelStore(self.root)
        first, replacement = agents(), agents()
        self.assertTrue(store.update(1, model('first'), first))
        self.assertTrue(store.update(1, model('next'), replacement))
        self.assert_closed(first)
        self.assert_closed(replacement, False)
        store.forget(1)
        self.assert_closed(replacement)

    def test_unreadable_settings_discard_the_previous_clients(self):
        store = PersonalModelStore(self.root)
        previous = agents()
        store.update(1, model('first'), previous)
        store.path_for(1).write_text('{', encoding='utf-8')
        with self.assertRaises(ValueError):
            store.agents_for(1)
        self.assert_closed(previous)

    def test_lru_and_idle_timeout_rebuild_only_from_the_correct_account(self):
        store = PersonalModelStore(self.root, max_cached_agents=2, idle_timeout=10)
        first, second, third = agents(), agents(), agents()
        built = []

        def create(selected):
            built.append((selected.model_name, selected.api_key.get_secret_value()))
            return agents()

        with (patch('app.llm.personal_models.monotonic', return_value=1) as now,
              patch.object(ActivePersonalModel, 'create_agents', create)):
            store.update(1, model('first'), first)
            store.update(2, model('second'), second)
            self.assertIs(store.agents_for(1), first)
            store.update(3, model('third'), third)
            self.assert_closed(second)
            self.assertIs(store.agents_for(1), first)
            reloaded = store.agents_for(2)
            self.assert_closed(third)
            now.return_value = 11
            new_first = store.agents_for(1)
            self.assert_closed(first)
            self.assert_closed(reloaded)
            self.assertEqual(built, [('second', 'second-test-key'), ('first', 'first-test-key')])
            store.close()
            self.assert_closed(new_first)

    def test_eviction_and_model_switch_keep_the_in_flight_snapshot_open(self):
        store = PersonalModelStore(self.root, max_cached_agents=1)
        old, replacement, other = agents(), agents(), agents()
        store.update(1, model('first'), old)
        with ExitStack() as turn:
            self.assertIs(store.agents_for(1, scope=turn), old)
            store.update(2, model('other'), other)
            store.update(1, model('next'), replacement)
            self.assertIs(store.agents_for(1), replacement)
            self.assert_closed(old, False)
        self.assert_closed(old)
        self.assert_closed(other)
        self.assert_closed(replacement, False)
        store.close()
        self.assert_closed(replacement)


class PersonalModelLifetimeTests(unittest.IsolatedAsyncioTestCase):
    async def test_stream_keeps_the_original_clients_until_the_turn_ends(self):
        from app.accounts.models import User
        from app.chat.scheduler import ChatSessions
        from app.llm.runtime import AdminModelRuntime, ModelConfigurationService

        entered, resume = threading.Event(), threading.Event()

        def run(text, memory, pair, **kwargs):
            entered.set()
            resume.wait(3)
            return {'saved': True, 'conversation': {}, 'turn': {'open': not pair[0].http_client.is_closed}}

        with tempfile.TemporaryDirectory() as root:
            store = PersonalModelStore(Path(root))
            service = ModelConfigurationService(None, store, AdminModelRuntime())
            sessions = ChatSessions(None, personal_models=store, runner=run)
            old, new = agents(), agents()
            try:
                await asyncio.to_thread(store.update, 1, model('old'), old)
                stream = await sessions.begin_stream(User(1, 'First', 'user'), 'hello')
                self.assertTrue(await asyncio.to_thread(entered.wait, 3))
                await asyncio.to_thread(store.update, 1, model('new'), new)
                resume.set()
                frames = [frame async for frame in stream]
                self.assertTrue(frames[-1][1]['turn']['open'])
                self.assertTrue(old[0].http_client.is_closed)
                self.assertFalse(new[0].http_client.is_closed)
            finally:
                resume.set()
                await sessions.drain()
                await asyncio.to_thread(service.close)
            self.assertTrue(new[0].http_client.is_closed)
            self.assertTrue(new[1].bound.http_async_client.is_closed)

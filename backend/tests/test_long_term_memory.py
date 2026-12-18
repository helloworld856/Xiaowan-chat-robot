import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import _imports
import httpx
from fastapi import FastAPI
from langchain_core.messages import AIMessage

from app.accounts.auth_service import COOKIE_NAME
from app.accounts.models import User
from app.accounts.paths import UserDataPaths
from app.api.auth_middleware import AuthenticationMiddleware
from app.api.settings import router
from app.chat.memory import ConversationMemory
from app.chat.scheduler import ChatSessions
from app.logger.account_logging import close_account_logs


class LongTermMemoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = UserDataPaths(Path(tmp.name) / 'users')
        self.addCleanup(close_account_logs, self.paths)
        self.alice = User(1, 'Alice', 'user', True)
        self.bob = User(2, 'Bob', 'admin')
        users = {'a': self.alice, 'b': self.bob}
        app = FastAPI()
        app.state.user_data_paths = self.paths
        app.add_middleware(AuthenticationMiddleware, service=SimpleNamespace(get_user=users.get),
                           user_data_paths=self.paths)
        app.include_router(router)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver')
        self.addAsyncCleanup(self.client.aclose)
        self.a = {'cookie': f'{COOKIE_NAME}=a'}
        self.b = {'cookie': f'{COOKIE_NAME}=b'}

    async def save(self, text):
        response = await self.client.put('/settings/memory', headers=self.a, json={'text': text})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {'text': text.strip()})

    async def test_only_authenticated_owner_can_read_or_replace_the_note(self):
        self.assertEqual((await self.client.get('/settings/memory')).status_code, 401)
        self.assertEqual((await self.client.put('/settings/memory', json={'text': 'x'})).status_code, 401)
        self.assertEqual((await self.client.get('/settings/memory', headers=self.a)).json(), {'text': ''})
        await self.save('  我不吃辣。\n我喜欢面食。  ')
        saved = {'text': '我不吃辣。\n我喜欢面食。'}
        path = self.paths.root / 'Alice' / 'memory.json'
        self.assertEqual(json.loads(path.read_text(encoding='utf-8')), saved)
        for data in ({}, {'text': 'x' * 501}, {'text': 123}, {'user_id': 2, 'text': 'x'}):
            with self.subTest(data=data):
                rejected = await self.client.put('/settings/memory', headers=self.a, json=data)
                self.assertEqual(rejected.status_code, 422)
        self.assertEqual((await self.client.get('/settings/memory', headers=self.a)).json(), saved)
        self.assertEqual((await self.client.get('/settings/memory', headers=self.b)).json(), {'text': ''})

    async def test_memory_follows_the_account_across_chats_and_never_changes_the_saved_question(self):
        prompts = []

        def respond(messages):
            prompts.append(messages)
            return AIMessage(content='好呀')

        agents = (None, SimpleNamespace(invoke=respond))
        sessions = ChatSessions(None, user_data_paths=self.paths,
                                admin_model=SimpleNamespace(snapshot=lambda: (1, agents)),
                                personal_models=SimpleNamespace(agents_for=lambda user_id, scope: agents))
        self.addAsyncCleanup(sessions.drain)
        await self.save('我喜欢面食')
        first = await sessions.send(self.alice, '吃什么？')
        self.assertEqual(first['turn']['user'], '吃什么？')
        self.assertIn('我喜欢面食', prompts[-1][-1].content)
        self.assertEqual(prompts[-1][-1].type, 'human')
        self.assertNotIn('我喜欢面食', prompts[-1][0].content)
        await sessions.send(self.bob, '吃什么？')
        self.assertEqual(prompts[-1][-1].content, '吃什么？')

        other = ConversationMemory._from_created(
            self.alice.id, {'id': 7, 'title': '旅行', 'created_at': 1, 'updated_at': 1},
            {'turn_index': 0, 'user': '去哪里？', 'answer': '成都'}, None,
        )
        with (patch.object(sessions, '_get_or_load_memory', return_value=other),
              patch.object(other, 'record_turn', return_value=(True, {'id': 7})) as record):
            await sessions.send(self.alice, '当地有什么？', conversation_id=7)
            self.assertIn('我喜欢面食', prompts[-1][-1].content)
            self.assertEqual(record.call_args.args[0]['user'], '当地有什么？')
            await self.save('想吃米饭')
            await sessions.send(self.alice, '再推荐一下', conversation_id=7)
            self.assertIn('想吃米饭', prompts[-1][-1].content)
            self.assertNotIn('我喜欢面食', prompts[-1][-1].content)
            await self.save('  ')
            await sessions.send(self.alice, '再推荐一下', conversation_id=7)
            self.assertEqual(prompts[-1][-1].content, '再推荐一下')

        path = self.paths.file(self.alice.id, 'memory.json')
        path.write_text('broken', encoding='utf-8')
        await sessions.send(self.alice, '你好')
        self.assertEqual(prompts[-1][-1].content, '你好')
        self.assertEqual(path.read_text(encoding='utf-8'), 'broken')
        self.assertEqual((await self.client.get('/settings/memory', headers=self.a)).status_code, 500)

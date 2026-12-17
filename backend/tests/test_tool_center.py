import asyncio
import json
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import _imports
import httpx
from fastapi import FastAPI
from langchain_core.messages import AIMessageChunk

from app.accounts.auth_service import COOKIE_NAME
from app.accounts.models import User
from app.accounts.paths import UserDataPaths
from app.api.auth_middleware import AuthenticationMiddleware
from app.api.chat import router as chat_router
from app.api.tools import router as tools_router
from app.chat.scheduler import ChatSessions
from app.config.system_config import SystemConfig
from app.logger.account_logging import close_account_logs
from app.tools.registry import BUILTIN_TOOLS, CHAT_TOOLS, CONFIGURABLE_TOOLS


class SharedModel:
    """模拟缓存的已绑定模型，即便没有收到工具规格也发起调用。"""

    def bind_tools(self, tools):
        names = [tool.name for tool in tools]
        return SimpleNamespace(bound=self, stream=lambda messages: self.stream(messages, names))

    def stream(self, messages, names=()):
        if messages[-1].type == 'tool':
            yield AIMessageChunk(content=','.join(names) or 'none')
            return
        name = messages[-1].content
        args = {
            'calculate': {'expression': '0.1 + 0.2'},
            'play_music': {'query': '下一首'},
            'control_player': {'action': 'next'},
        }
        yield AIMessageChunk(content='', tool_calls=[{'id': 'call', 'name': name, 'args': args[name]}])


class ToolCenterTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.paths = UserDataPaths(Path(tmp.name) / 'users')
        self.addCleanup(close_account_logs, self.paths)
        users = {'a': User(1, 'alice', 'admin', True), 'b': User(2, 'bob', 'user')}
        app = FastAPI()
        app.state.system_config = SystemConfig()
        app.state.user_data_paths = self.paths
        agents = (None, SharedModel().bind_tools(CHAT_TOOLS))
        app.state.chat = ChatSessions(
            None, admin_model=SimpleNamespace(snapshot=lambda: (1, agents)),
            personal_models=SimpleNamespace(agents_for=lambda user_id, scope: agents),
        )
        self.addAsyncCleanup(app.state.chat.drain)
        app.add_middleware(AuthenticationMiddleware, service=SimpleNamespace(get_user=users.get),
                           user_data_paths=self.paths)
        app.include_router(chat_router)
        app.include_router(tools_router)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver')
        self.addAsyncCleanup(self.client.aclose)
        self.a = {'cookie': f'{COOKIE_NAME}=a'}
        self.b = {'cookie': f'{COOKIE_NAME}=b'}

    async def get_settings(self, headers):
        response = await self.client.get('/tools', headers=headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    async def save(self, headers, names):
        response = await self.client.put('/tools', headers=headers, json={'enabled': names})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([t['name'] for t in response.json()['tools'] if t['enabled']], names)

    async def turn(self, headers, tool='calculate', **options):
        response = await self.client.post('/chat/stream', headers=headers, json={'user_input': tool, **options})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.text.split('event: done\ndata: ')
        self.assertEqual(len(data), 2, response.text)
        return json.loads(data[-1])['turn']

    async def test_settings_default_to_enabled_and_are_saved_per_authenticated_account(self):
        self.assertEqual((await self.client.get('/tools')).status_code, 401)
        self.assertEqual((await self.client.put('/tools', json={'enabled': []})).status_code, 401)
        initial = await self.get_settings(self.a)
        self.assertEqual({t['name'] for t in initial['tools']}, {t.name for t in CONFIGURABLE_TOOLS})
        self.assertTrue({t['name'] for t in initial['tools']}.isdisjoint({t.name for t in BUILTIN_TOOLS}))
        self.assertTrue(all(t['enabled'] and t['title'] and t['description'] for t in initial['tools']))
        await self.save(self.a, ['calculate'])
        self.assertTrue((self.paths.root / 'alice' / 'tools.json').is_file())
        self.assertEqual(await self.get_settings(self.b), initial)
        await self.save(self.b, [])
        self.assertTrue((self.paths.root / '2' / 'tools.json').is_file())
        self.assertEqual([t['name'] for t in (await self.get_settings(self.a))['tools'] if t['enabled']],
                         ['calculate'])

    async def test_invalid_or_cross_account_writes_do_not_change_permissions(self):
        await self.save(self.a, [])
        for body in ({'user_id': 2, 'enabled': ['calculate']}, {'enabled': ['missing']},
                     {'enabled': ['play_music']}, {'enabled': ['control_player']},
                     {'enabled': ['calculate', 'calculate']}, {'enabled': [123]}, {}, {'enabled': None}):
            with self.subTest(body=body):
                response = await self.client.put('/tools', headers=self.a, json=body)
                self.assertEqual(response.status_code, 422)
        self.assertFalse(any(t['enabled'] for t in (await self.get_settings(self.a))['tools']))

    async def test_shared_cached_model_is_scoped_per_turn_and_cannot_call_hidden_tools(self):
        builtin_csv = ','.join(t.name for t in BUILTIN_TOOLS)
        await self.save(self.a, ['get_weather'])
        await self.save(self.b, ['calculate'])
        denied, allowed = await asyncio.gather(self.turn(self.a), self.turn(self.b))
        self.assertEqual(denied['answer'], f'get_weather,{builtin_csv}')
        self.assertEqual(denied['parts'][0]['status'], 'error')
        self.assertIn('停用', denied['parts'][0]['output'])
        self.assertEqual(allowed['answer'], f'calculate,{builtin_csv}')
        self.assertEqual(allowed['parts'][0]['output'], '0.3')
        await self.save(self.b, [])
        disabled = await self.turn(self.b)
        self.assertEqual(disabled['answer'], builtin_csv)
        self.assertEqual(disabled['parts'][0]['status'], 'error')
        await self.save(self.b, ['calculate'])
        self.assertEqual((await self.turn(self.b))['parts'][0]['output'], '0.3')

    async def test_corrupt_settings_disable_tools_until_replaced(self):
        await self.save(self.a, ['calculate'])
        self.paths.file(1, 'tools.json').write_text('{bad', encoding='utf-8')
        settings = await self.get_settings(self.a)
        self.assertTrue(settings['warning'])
        self.assertFalse(any(t['enabled'] for t in settings['tools']))
        self.assertEqual((await self.turn(self.a))['parts'][0]['status'], 'error')
        await self.save(self.a, ['calculate'])
        self.assertEqual((await self.turn(self.a))['parts'][0]['output'], '0.3')

    async def test_revoking_while_generating_blocks_execution_and_the_next_model_binding(self):
        builtin_csv = ','.join(t.name for t in BUILTIN_TOOLS)
        await self.save(self.a, ['calculate'])
        entered, release = Event(), Event()
        stream = SharedModel.stream

        def delayed(model, messages, names=()):
            if messages[-1].type == 'human':
                entered.set()
                if not release.wait(5):
                    raise TimeoutError('模型未及时恢复')
            yield from stream(model, messages, names)

        with patch.object(SharedModel, 'stream', delayed):
            pending = asyncio.create_task(self.turn(self.a))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 5))
                await self.save(self.a, [])
            finally:
                release.set()
            result = await pending
        self.assertEqual(result['parts'][0]['status'], 'error')
        self.assertIn('停用', result['parts'][0]['output'])
        self.assertEqual(result['answer'], builtin_csv)

    async def test_builtin_music_tools_remain_available_when_all_configurable_tools_are_disabled(self):
        await self.save(self.a, [])
        with patch('app.tools.music_tool.client.paths.MUSIC_DIR', self.paths.root):
            for name, queue_size in (('play_music', 2), ('control_player', 1)):
                with self.subTest(name=name):
                    turn = await self.turn(self.a, name, music_state={
                        'queue_size': queue_size, 'current_track_id': '0' * 16,
                    })
                    self.assertEqual(turn['parts'][0]['status'], 'ok')

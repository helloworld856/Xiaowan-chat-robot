import asyncio
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import httpx
from fastapi import FastAPI

import _imports  # noqa: F401
from app.accounts.auth_service import COOKIE_NAME
from app.accounts.models import User
from app.accounts.paths import UserDataPaths
from app.api.auth_middleware import AuthenticationMiddleware
from app.api.music import router
from app.logger.account_logging import close_account_logs
from app.tools.music_tool.client import scan_local_tracks


class MusicPlaylistTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        library = root / 'library'
        library.mkdir()
        for name in ['A', 'B', 'C']:
            (library / f'{name} - 歌手.mp3').write_bytes(b'local audio')
        music_dir = patch('app.tools.music_tool.client.paths.MUSIC_DIR', library)
        music_dir.start()
        self.addCleanup(music_dir.stop)
        self.first, self.second, self.third = scan_local_tracks()
        self.paths = UserDataPaths(root / 'accounts')
        self.addCleanup(close_account_logs, self.paths)
        self.path = self.paths.root / 'alice' / 'playlists.json'
        users = {'a': User(1, 'alice', 'user', True), 'b': User(2, 'bob', 'user')}
        app = FastAPI()
        app.state.user_data_paths = self.paths
        app.add_middleware(AuthenticationMiddleware, service=SimpleNamespace(get_user=users.get),
                           user_data_paths=self.paths)
        app.include_router(router)
        self.client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url='http://testserver',
        )
        self.addAsyncCleanup(self.client.aclose)
        self.client.cookies.set(COOKIE_NAME, 'a')
        self.url = '/music/playlists'

    async def create(self, *ids):
        response = await self.client.post(self.url, json={'title': '  通勤  ', 'track_ids': ids})
        self.assertEqual(response.status_code, 201, response.text)
        return response.json()['playlist']

    async def test_ordered_ids_are_private_and_survive_reload(self):
        a, b = self.first.id, self.second.id
        item = await self.create(b, a, b)
        self.assertEqual(item['title'], '通勤')
        self.assertEqual(item['track_ids'], [b, a])
        self.assertEqual([t['title'] for t in item['tracks']], ['B', 'A'])
        self.assertNotIn('file_path', item['tracks'][0])
        stored = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(stored[0]['track_ids'], [b, a])
        self.assertNotIn('tracks', stored[0])
        self.assertEqual((await self.client.get(self.url)).json()['playlists'], [item])
        url = f"{self.url}/{item['id']}"
        changed = {'title': '夜晚', 'track_ids': [a, b], 'revision': item['revision']}
        self.client.cookies.set(COOKIE_NAME, 'b')
        self.assertEqual((await self.client.get(self.url)).json()['playlists'], [])
        self.assertEqual((await self.client.put(url, json=changed)).status_code, 404)
        self.assertEqual((await self.client.delete(url, params={'revision': item['revision']})).status_code, 404)
        await self.create()
        self.assertTrue((self.paths.root / '2' / 'playlists.json').exists())
        self.client.cookies.set(COOKIE_NAME, 'a')
        edited = (await self.client.put(url, json=changed)).json()['playlist']
        self.assertEqual((edited['title'], edited['track_ids']), ('夜晚', [a, b]))
        self.assertEqual((await self.client.put(url, json=changed)).status_code, 409)
        self.assertEqual((await self.client.delete(url, params={'revision': item['revision']})).status_code, 409)
        self.assertEqual((await self.client.delete(url, params={'revision': edited['revision']})).status_code, 200)
        self.assertEqual((await self.client.get(self.url)).json()['playlists'], [])

    async def test_track_search_and_missing_file_are_safe_and_reversible(self):
        a, b, c = self.first.id, self.second.id, self.third.id
        item = await self.create(a, b)
        response = await self.client.get('/music/tracks', params={'query': '歌手', 'offset': 1, 'limit': 1})
        self.assertEqual(response.json(), {'tracks': [self.second.public_dict()], 'total': 3})
        self.first.file_path.unlink()
        loaded, = (await self.client.get(self.url)).json()['playlists']
        self.assertEqual(loaded['track_ids'], [a, b])
        self.assertEqual([t['id'] for t in loaded['tracks']], [b])
        edited = await self.client.put(f"{self.url}/{item['id']}", json={
            'title': '夜晚', 'track_ids': [c, a], 'revision': item['revision'],
        })
        self.assertEqual(edited.json()['playlist']['track_ids'], [c, a])
        self.assertEqual((await self.client.post(self.url, json={'title': '新歌单', 'track_ids': [a]})).status_code, 400)
        self.first.file_path.write_bytes(b'restored')
        restored, = (await self.client.get(self.url)).json()['playlists']
        self.assertEqual([t['id'] for t in restored['tracks']], [c, a])

    async def test_validation_auth_and_concurrent_creates(self):
        for payload in [{'title': '   '}, {'title': 'x' * 61}, {'title': 'x', 'user_id': 2},
                        {'title': 'x', 'track_ids': ['../private']}, {'title': 'x', 'track_ids': [self.first.id] * 501}]:
            self.assertEqual((await self.client.post(self.url, json=payload)).status_code, 422)
        self.assertEqual((await self.client.get(self.url, headers={'X-Xiaowan-User': '2'})).status_code, 401)
        self.assertFalse(self.path.exists())
        created = await asyncio.gather(*(self.create() for _ in range(4)))
        saved = (await self.client.get(self.url)).json()['playlists']
        self.assertCountEqual(created, saved)
        self.client.cookies.clear()
        self.assertEqual((await self.client.get(self.url)).status_code, 401)
        self.assertEqual((await self.client.get('/music/tracks')).status_code, 401)
        self.assertEqual((await self.client.post(self.url, json={'title': 'x'})).status_code, 401)

    async def test_corrupt_file_is_not_overwritten(self):
        await self.create()
        self.path.write_text('{broken', encoding='utf-8')
        self.assertEqual((await self.client.get(self.url)).status_code, 500)
        self.assertEqual((await self.client.post(self.url, json={'title': 'x'})).status_code, 500)
        self.assertEqual(self.path.read_text(encoding='utf-8'), '{broken')

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import _imports  # noqa: F401
from langchain_core.messages import AIMessageChunk

from app.api.auth_middleware import PAGE_CONTENT_SECURITY_POLICY
from app.api.music import router as music_router
from app.application import create_app
from app.chat import workflow
from app.tools.music_tool import (
    control_player,
    create_playlist,
    play_music,
    search_music,
)
from app.tools.music_tool.client import (
    is_valid_track_id,
    lookup_track,
    scan_local_tracks,
)
from app.tools.registry import CHAT_TOOLS


class MusicToolTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.music_dir = Path(self._tmp.name)
        (self.music_dir / '晴天 - 周杰伦.mp3').write_bytes(b'ID3-qingtian-audio')
        (self.music_dir / '稻香 - 周杰伦.flac').write_bytes(b'fLaC-daoxiang-audio')
        sub = self.music_dir / '久石让'
        sub.mkdir()
        (sub / 'Summer.wav').write_bytes(b'RIFF-summer-wave')
        # 非音频文件与空文件应被忽略
        (self.music_dir / 'readme.txt').write_text('ignore me', encoding='utf-8')
        (self.music_dir / 'empty.mp3').write_bytes(b'')
        self._patcher = patch('app.tools.music_tool.client.paths.MUSIC_DIR', self.music_dir)
        self._patcher.start()

    def tearDown(self):
        self._patcher.stop()
        self._tmp.cleanup()

    def test_music_tools_are_registered_and_csp_allows_self_media(self):
        tool_names = {tool.name for tool in CHAT_TOOLS}
        self.assertTrue({'search_music', 'play_music', 'create_playlist', 'control_player'}.issubset(tool_names))
        directives = dict(
            part.strip().split(None, 1)
            for part in PAGE_CONTENT_SECURITY_POLICY.split(';')
            if part.strip()
        )
        self.assertEqual(directives.get('media-src'), "'self'")

    def test_track_id_validation_and_local_scan_metadata(self):
        self.assertTrue(is_valid_track_id('0123456789abcdef'))
        self.assertFalse(is_valid_track_id('not-hex'))
        self.assertFalse(is_valid_track_id('../secret'))

        tracks = scan_local_tracks()
        self.assertEqual(len(tracks), 3)
        by_title = {t.title: t for t in tracks}
        self.assertEqual(by_title['晴天'].artist, '周杰伦')
        self.assertEqual(by_title['晴天'].fmt, 'MP3')
        self.assertEqual(by_title['Summer'].artist, '久石让')
        self.assertEqual(by_title['Summer'].album, '久石让')
        self.assertEqual(by_title['Summer'].fmt, 'WAV')

    def test_search_music_supports_keyword_and_list_all(self):
        all_resp = json.loads(search_music(''))
        self.assertTrue(all_resp['_xiaowan_music'])
        self.assertEqual(all_resp['kind'], 'search')
        self.assertEqual(len(all_resp['tracks']), 3)
        self.assertEqual(all_resp['total'], 3)

        paged = json.loads(search_music('', limit=2, offset=1))
        self.assertEqual(len(paged['tracks']), 2)
        self.assertEqual(paged['total'], 3)

        jay_resp = json.loads(search_music('周杰伦 晴天'))
        self.assertEqual(jay_resp['tracks'][0]['title'], '晴天')
        self.assertEqual(jay_resp['tracks'][0]['artist'], '周杰伦')
        self.assertNotIn('stream_url', jay_resp['tracks'][0])
        self.assertNotIn('artwork_url', jay_resp['tracks'][0])

    def test_play_music_by_query_track_id_and_random_fallback(self):
        played = json.loads(play_music(query='稻香'))
        self.assertEqual(played['kind'], 'play')
        self.assertEqual(played['player_command']['action'], 'play_track')
        track_id = played['player_command']['track']['id']
        self.assertEqual(played['player_command']['track']['title'], '稻香')

        by_id = json.loads(play_music(track_id=track_id, append=True))
        self.assertEqual(by_id['player_command']['action'], 'enqueue')
        self.assertEqual(by_id['player_command']['track']['id'], track_id)

        random_pick = json.loads(play_music(query='随机播放'))
        self.assertEqual(random_pick['player_command']['action'], 'play_track')
        self.assertIn(random_pick['player_command']['track']['title'], {'晴天', '稻香', 'Summer'})

    def test_empty_music_folder_returns_actionable_hint(self):
        with tempfile.TemporaryDirectory() as empty_dir, patch(
            'app.tools.music_tool.client.paths.MUSIC_DIR', Path(empty_dir),
        ):
            msg = play_music(query='晴天')
        self.assertIn('暂无可播放音频', msg)
        self.assertIn(empty_dir, msg)

    def test_create_playlist_and_control_player(self):
        pl = json.loads(create_playlist('本地精选', ['晴天', 'Summer'], autoplay=True))
        self.assertEqual(pl['kind'], 'playlist')
        self.assertEqual(pl['playlist_title'], '本地精选')
        self.assertEqual([t['title'] for t in pl['tracks']], ['晴天', 'Summer'])
        self.assertEqual(pl['player_command']['action'], 'load_playlist')

        # queries 留空时默认收录本地曲库
        pl_all = json.loads(create_playlist('全部本地'))
        self.assertEqual(len(pl_all['tracks']), 3)

        ctrl = json.loads(control_player('next'))
        self.assertEqual(ctrl['kind'], 'control')
        self.assertEqual(ctrl['player_command'], {'action': 'next'})

    def test_workflow_emits_music_action_event_when_music_tool_succeeds(self):
        events = []

        class StubModel:
            def __init__(self, turns):
                self._turns = list(turns)

            def stream(self, _messages):
                for chunk in self._turns.pop(0):
                    yield chunk

        agent_model = StubModel([
            [AIMessageChunk(
                content='',
                tool_calls=[{'id': 'call_ctrl', 'name': 'control_player', 'args': {'action': 'pause'}, 'type': 'tool_call'}],
            )],
            [AIMessageChunk(content='已为你暂停播放。')],
        ])
        summary_model = StubModel([])
        control_tool = next(t for t in CHAT_TOOLS if t.name == 'control_player')

        result = workflow.run_agent_turn(
            '暂停音乐',
            None,
            (summary_model, agent_model),
            emit=lambda event, payload: events.append((event, payload)),
            tools=[control_tool],
        )
        self.assertEqual(result['turn']['answer'], '已为你暂停播放。')
        music_events = [payload for event, payload in events if event == 'music_action']
        self.assertEqual(music_events, [{'action': 'pause'}])

        # 点播带曲目卡片时直接结束本轮，不再触发二次模型生成多余文字
        play_events = []
        play_model = StubModel([
            [AIMessageChunk(
                content='',
                tool_calls=[{'id': 'call_play', 'name': 'play_music', 'args': {'query': '晴天'}, 'type': 'tool_call'}],
            )],
        ])
        play_tool = next(t for t in CHAT_TOOLS if t.name == 'play_music')
        play_result = workflow.run_agent_turn(
            '放一首晴天',
            None,
            (summary_model, play_model),
            emit=lambda event, payload: play_events.append((event, payload)),
            tools=[play_tool],
        )
        self.assertEqual(play_result['turn']['answer'], '')
        self.assertEqual(len(play_result['turn']['parts']), 1)
        self.assertEqual(play_result['turn']['parts'][0]['name'], 'play_music')
        self.assertTrue(any(ev == 'music_action' and p.get('action') == 'play_track' for ev, p in play_events))


class LocalMusicStreamApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.music_dir = Path(self._tmp.name)
        (self.music_dir / 'demo.mp3').write_bytes(b'0123456789abcdef')
        # 同名封面图测试 /music/artwork/{track_id}
        (self.music_dir / 'demo.jpg').write_bytes(b'\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00')
        self._patcher = patch('app.tools.music_tool.client.paths.MUSIC_DIR', self.music_dir)
        self._patcher.start()
        self.track = scan_local_tracks()[0]

    def tearDown(self):
        self._patcher.stop()
        self._tmp.cleanup()

    async def test_local_stream_enforces_auth_range_and_validation(self):
        import httpx

        app = create_app('test')
        app.include_router(music_router)

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url='http://testserver') as client:
            # 未登录拒绝
            unauth = await client.get(f'/music/stream/{self.track.id}')
            self.assertEqual(unauth.status_code, 401)

            reg = await client.post('/auth/register', json={
                'username': 'musicuser',
                'password': 'Password!1',
                'confirm_password': 'Password!1',
            })
            self.assertEqual(reg.status_code, 201)
            login = await client.post('/auth/login', json={
                'username': 'musicuser',
                'password': 'Password!1',
            })
            self.assertEqual(login.status_code, 200)

            # 非法 track_id 返回 400
            bad = await client.get('/music/stream/not-valid-hex')
            self.assertEqual(bad.status_code, 400)

            # 不存在的 track_id 返回 404
            missing = await client.get('/music/stream/0000000000000000')
            self.assertEqual(missing.status_code, 404)

            # 完整读取返回 200
            full = await client.get(f'/music/stream/{self.track.id}')
            self.assertEqual(full.status_code, 200)
            self.assertEqual(full.content, b'0123456789abcdef')
            self.assertEqual(full.headers.get('accept-ranges'), 'bytes')

            # Range 读取返回 206
            partial = await client.get(f'/music/stream/{self.track.id}', headers={'Range': 'bytes=2-5'})
            self.assertEqual(partial.status_code, 206)
            self.assertEqual(partial.content, b'2345')
            self.assertEqual(partial.headers.get('content-range'), 'bytes 2-5/16')

            # 本地专辑封面返回 200
            art = await client.get(f'/music/artwork/{self.track.id}')
            self.assertEqual(art.status_code, 200)
            self.assertEqual(art.headers.get('content-type'), 'image/jpeg')

            # lookup_track 命中本地文件
            self.assertIsNotNone(lookup_track(self.track.id))

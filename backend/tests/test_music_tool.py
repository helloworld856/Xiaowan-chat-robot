from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import _imports  # noqa: F401
from langchain_core.messages import AIMessageChunk
from pydantic import ValidationError

from app.accounts.models import User
from app.api.auth_middleware import PAGE_CONTENT_SECURITY_POLICY
from app.api.chat import ChatStreamRequest, chat_stream
from app.api.music import router as music_router
from app.application import create_app
from app.chat import workflow
from app.chat.scheduler import ChatSessions
from app.tools.music_tool import (
    bind_music_turn_context,
    control_player,
    create_playlist,
    extract_music_turn_context,
    play_music,
    search_music,
)
from app.tools.music_tool.client import (
    get_music_index,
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

    def test_concurrent_search_playlist_and_id_lookups_share_one_directory_walk(self):
        with patch.object(Path, 'rglob', autospec=True, side_effect=Path.rglob) as walk:
            with ThreadPoolExecutor(max_workers=4) as workers:
                results = list(workers.map(search_music, ['周杰伦'] * 4))
            self.assertEqual([json.loads(raw)['total'] for raw in results], [2] * 4)
            playlist = json.loads(create_playlist('精选', ['晴天', '稻香', 'Summer']))
            for track in playlist['tracks']:
                self.assertEqual(lookup_track(track['id']).title, track['title'])
            self.assertEqual(walk.call_count, 1)

    def test_index_refreshes_nested_edits_and_rechecks_cached_paths(self):
        with (
            patch('app.tools.music_tool.client.monotonic', return_value=0) as clock,
            patch.object(Path, 'rglob', autospec=True, side_effect=Path.rglob) as walk,
        ):
            old = json.loads(search_music('Summer'))['tracks'][0]
            album = self.music_dir / '久石让'
            (album / 'Winter.mp3').write_bytes(b'new')
            (album / 'Summer.wav').write_bytes(b'new')
            self.assertEqual(lookup_track(old['id']).size_bytes, 3)
            (album / 'Summer.wav').write_bytes(b'')
            self.assertIsNone(lookup_track(old['id']))
            self.assertEqual(walk.call_count, 1)
            clock.return_value = 120
            self.assertEqual(json.loads(search_music('Winter'))['tracks'][0]['title'], 'Winter')
            (album / 'Spring.mp3').write_bytes(b'new')
            get_music_index(refresh=True)
            self.assertEqual(json.loads(search_music('Spring'))['tracks'][0]['title'], 'Spring')

    def test_play_rejects_missing_or_stale_ids_without_playing_a_different_song(self):
        old = json.loads(search_music('Summer'))['tracks'][0]
        (self.music_dir / '久石让' / 'Summer.wav').write_bytes(b'')
        for args in (
            {'track_id': old['id']},
            {'query': 'Summer'},
            {'track_id': '0000000000000000', 'query': '晴天'},
        ):
            with self.subTest(args=args):
                result = play_music(**args)
                self.assertIn('未找到', result)
                self.assertIn('重新选曲', result)
                self.assertNotIn('player_command', result)

    def test_index_rejects_cached_path_redirected_outside_library(self):
        track = json.loads(search_music('Summer'))['tracks'][0]
        real_resolve = Path.resolve

        def redirected(path, *args, **kwargs):
            if path.name == 'Summer.wav':
                return self.music_dir.parent / 'outside.wav'
            return real_resolve(path, *args, **kwargs)

        with patch.object(Path, 'resolve', redirected), patch.object(Path, 'rglob', side_effect=AssertionError):
            self.assertIsNone(lookup_track(track['id']))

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

    def test_legacy_enqueue_preserves_queue_navigation_and_deduplicates(self):
        first = play_music('晴天')
        duplicate = play_music('晴天', append=True)
        queued = play_music('稻香', append=True)
        self.assertFalse(extract_music_turn_context([first, duplicate]).has_active_playlist)
        ctx = extract_music_turn_context([first, queued, control_player('stop')])
        with bind_music_turn_context(ctx):
            for action in ('next', 'prev'):
                self.assertEqual(json.loads(control_player(action))['player_command'], {'action': action})
            for query in ('下一首', '换一首', '再换一首'):
                self.assertEqual(json.loads(play_music(query))['player_command'], {'action': 'next'})
            self.assertEqual(json.loads(play_music('上一首'))['player_command'], {'action': 'prev'})

    def test_chat_rejects_invalid_music_state(self):
        for state in (
            {'queue_size': -1, 'current_track_id': None},
            {'queue_size': 1, 'current_track_id': '../file'},
            {'queue_size': 0, 'current_track_id': '1234567890abcdef'},
            {'queue_size': True, 'current_track_id': '1234567890abcdef'},
        ):
            with self.subTest(state=state), self.assertRaises(ValidationError):
                ChatStreamRequest(user_input='下一首', music_state=state)

    def test_long_playlist_preserves_full_card_and_valid_compact_model_history(self):
        queries = [f'曲目{idx:02d}' for idx in range(20)]
        album = self.music_dir / ('Album' * 14)
        album.mkdir()
        for name in queries:
            (album / f'{name}.mp3').write_bytes(b'audio')
        events = []
        args = {'title': '长歌单', 'queries': queries}
        model_inputs = []

        class PlaylistModel:
            def stream(self, messages):
                model_inputs.append(list(messages))
                if len(model_inputs) == 1:
                    yield AIMessageChunk(content='', tool_calls=[
                        {'id': 'list', 'name': 'create_playlist', 'args': args},
                        {'id': 'pause', 'name': 'control_player', 'args': {'action': 'pause'}},
                    ])
                else:
                    yield AIMessageChunk(content='')

        result = workflow.run_agent_turn(
            '建歌单然后暂停', None, (None, PlaylistModel()),
            emit=lambda ev, data: events.append((ev, data)),
        )
        output = result['turn']['parts'][0]['output']
        self.assertGreater(len(output), workflow.MAX_TOOL_DISPLAY_CHARS)
        self.assertEqual(next(data['output'] for ev, data in events if ev == 'tool_end'), output)
        card = json.loads(output)
        self.assertEqual(len(card['tracks']), 20)
        self.assertEqual(next(data for ev, data in events if ev == 'music_action')['tracks'], card['tracks'])
        self.assertTrue(extract_music_turn_context([output]).has_active_playlist)
        history = []
        workflow._append_history_turn_messages(history, result['turn'])
        for messages in (model_inputs[1], history):
            content = next(m.content for m in messages if m.type == 'tool')
            self.assertLessEqual(len(content), workflow.MAX_TOOL_CONTEXT_CHARS)
            compact = json.loads(content)
            self.assertNotIn('player_command', compact)
            self.assertEqual([t['id'] for t in compact['tracks']], [t['id'] for t in card['tracks']])
            self.assertTrue(compact['tracks'][-1]['title'].startswith('曲目19'))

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

    def test_multi_turn_switch_avoids_repeats_and_preserves_music_history_for_model(self):
        seen_messages = []

        class RecordingStubModel:
            def __init__(self, turns):
                self._turns = list(turns)

            def stream(self, messages):
                seen_messages.append(list(messages))
                for chunk in self._turns.pop(0):
                    yield chunk

        fake_memory = SimpleNamespace(
            conversation_id=1,
            token_counts={},
            abstract_cache='',
            history_cache=[],
            has_older_history=False,
            next_turn_index=0,
            refresh_if_needed=lambda: None,
            compress_history=lambda _m: None,
        )

        def record_turn(turn):
            fake_memory.history_cache.append(turn)
            fake_memory.next_turn_index = turn['turn_index'] + 1
            return True, {'id': 1, 'title': '音乐测试', 'created_at': 1, 'updated_at': 2}

        fake_memory.record_turn = record_turn
        music_tools = [t for t in CHAT_TOOLS if t.name in {'play_music', 'control_player'}]
        summary_model = RecordingStubModel([])

        played_ids = []
        for idx, prompt in enumerate(('放首歌', '换一首', '再换一首', '继续换一首')):
            model = RecordingStubModel([
                [AIMessageChunk(
                    content='',
                    tool_calls=[{'id': f'play_{idx}', 'name': 'play_music', 'args': {'query': ''}, 'type': 'tool_call'}],
                )],
            ])
            events = []
            res = workflow.run_agent_turn(
                prompt,
                fake_memory,
                (summary_model, model),
                emit=lambda ev, data: events.append((ev, data)),
                tools=music_tools,
            )
            self.assertEqual(res['turn']['answer'], '')
            actions = [p for ev, p in events if ev == 'music_action']
            self.assertEqual(len(actions), 1)
            played_ids.append(actions[0]['track']['id'])

        # 前三轮必走遍曲库全部 3 首不同歌曲，第四轮也绝不与第三轮重复
        self.assertEqual(len(set(played_ids[:3])), 3)
        self.assertNotEqual(played_ids[3], played_ids[2])

        # 第二轮请求模型时，历史消息中已包含首轮纯卡片点播的 ToolMessage 上下文而非空白回复
        second_turn_msgs = seen_messages[1]
        self.assertTrue(any(getattr(m, 'type', '') == 'tool' and '"_xiaowan_music"' in m.content for m in second_turn_msgs))

    def test_parallel_control_player_and_play_music_deduplicates_and_single_track_library_reports_honestly(self):
        class StubModel:
            def __init__(self, turns):
                self._turns = list(turns)

            def stream(self, _messages):
                for chunk in self._turns.pop(0):
                    yield chunk

        # 复现模型同时并行调用 control_player(next) + play_music()：应自动剔除冗余 control_player 并纯卡片早退
        parallel_model = StubModel([
            [AIMessageChunk(
                content='',
                tool_calls=[
                    {'id': 'c_next', 'name': 'control_player', 'args': {'action': 'next'}, 'type': 'tool_call'},
                    {'id': 'c_play', 'name': 'play_music', 'args': {'query': '换一首'}, 'type': 'tool_call'},
                ],
            )],
        ])
        summary_model = StubModel([])
        music_tools = [t for t in CHAT_TOOLS if t.name in {'play_music', 'control_player'}]
        events = []
        result = workflow.run_agent_turn(
            '换一首',
            None,
            (summary_model, parallel_model),
            emit=lambda ev, data: events.append((ev, data)),
            tools=music_tools,
        )
        self.assertEqual(result['turn']['answer'], '')
        self.assertEqual([p['name'] for p in result['turn']['parts']], ['play_music'])
        music_actions = [p for ev, p in events if ev == 'music_action']
        self.assertEqual(len(music_actions), 1)
        self.assertEqual(music_actions[0]['action'], 'play_track')

        # 无活跃多曲目歌单时，单独调用 control_player(next) 也应自动从本地曲库切换另一首新歌
        first_id = music_actions[0]['track']['id']
        fake_memory = SimpleNamespace(
            conversation_id=2,
            token_counts={},
            abstract_cache='',
            history_cache=[result['turn']],
            has_older_history=False,
            next_turn_index=1,
            refresh_if_needed=lambda: None,
            compress_history=lambda _m: None,
            record_turn=lambda _t: (True, {'id': 2, 'title': '切歌', 'created_at': 1, 'updated_at': 2}),
        )
        ctrl_only_model = StubModel([
            [AIMessageChunk(
                content='',
                tool_calls=[{'id': 'c_only', 'name': 'control_player', 'args': {'action': 'next'}, 'type': 'tool_call'}],
            )],
        ])
        ctrl_events = []
        ctrl_res = workflow.run_agent_turn(
            '下一首',
            fake_memory,
            (summary_model, ctrl_only_model),
            emit=lambda ev, data: ctrl_events.append((ev, data)),
            tools=music_tools,
        )
        self.assertEqual(ctrl_res['turn']['answer'], '')
        ctrl_actions = [p for ev, p in ctrl_events if ev == 'music_action']
        self.assertEqual(len(ctrl_actions), 1)
        self.assertEqual(ctrl_actions[0]['action'], 'play_track')
        self.assertNotEqual(ctrl_actions[0]['track']['id'], first_id)

        # 曲库仅有 1 首歌且已播放过时，请求“换一首”应诚实告知无其他歌曲可切换，不重复渲染卡片
        with tempfile.TemporaryDirectory() as one_dir, patch(
            'app.tools.music_tool.client.paths.MUSIC_DIR', Path(one_dir),
        ):
            (Path(one_dir) / '忽然之间 - 洛依er.flac').write_bytes(b'fLaC-only-one')
            first_play = play_music('')
            first_payload = json.loads(first_play)
            self.assertEqual(first_payload['kind'], 'play')
            ctx = extract_music_turn_context([first_play])
            with bind_music_turn_context(ctx):
                second_switch = play_music('换一首')
            self.assertIn('只有 1 首歌曲', second_switch)
            self.assertNotIn('"_xiaowan_music"', second_switch)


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

    async def test_browser_queue_reaches_chat_worker_and_is_updated_by_this_turn_only(self):
        (self.music_dir / 'second.mp3').write_bytes(b'audio')
        pending = []

        class Model:
            def stream(self, _messages):
                yield AIMessageChunk(content='', tool_calls=pending[:])
                pending.clear()

        sessions = ChatSessions(None, admin_model=SimpleNamespace(snapshot=lambda: (1, (None, Model()))))
        self.addAsyncCleanup(sessions.drain)
        state = SimpleNamespace(
            chat=sessions,
            system_config=SimpleNamespace(chat=SimpleNamespace(max_message_chars=8000)),
        )
        request = SimpleNamespace(
            app=SimpleNamespace(state=state),
            state=SimpleNamespace(user=User(1, 'test', 'admin')),
        )

        async def actions(queue_size, *, append=False, random_play=False):
            if append:
                pending.append({'id': 'append', 'name': 'play_music', 'args': {'query': 'second', 'append': True}})
            pending.append({'id': 'next', 'name': 'control_player', 'args': {'action': 'next'}})
            if random_play:
                pending.append({'id': 'play', 'name': 'play_music', 'args': {}})
            req = ChatStreamRequest(user_input='下一首', music_state={
                'queue_size': queue_size, 'current_track_id': self.track.id,
            })
            response = await chat_stream(req, request)
            return [
                json.loads(event.split('data: ', 1)[1])
                async for event in response.body_iterator if event.startswith('event: music_action')
            ]

        self.assertEqual(await actions(2), [{'action': 'next'}])
        self.assertEqual(await actions(2, random_play=True), [{'action': 'next'}])
        single, = await actions(1)
        self.assertEqual(single['action'], 'play_track')
        self.assertEqual(single['track']['title'], 'second')
        self.assertEqual([c['action'] for c in await actions(1, append=True)], ['enqueue', 'next'])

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

            with patch.object(Path, 'rglob', autospec=True, side_effect=Path.rglob) as walk:
                await self._assert_stream_and_artwork(client)
                self.assertEqual(walk.call_count, 1)

    async def _assert_stream_and_artwork(self, client):
        missing = await client.get('/music/stream/0000000000000000')
        self.assertEqual(missing.status_code, 404)

        full = await client.get(f'/music/stream/{self.track.id}')
        self.assertEqual(full.status_code, 200)
        self.assertEqual(full.content, b'0123456789abcdef')
        self.assertEqual(full.headers.get('accept-ranges'), 'bytes')

        partial = await client.get(f'/music/stream/{self.track.id}', headers={'Range': 'bytes=2-5'})
        self.assertEqual(partial.status_code, 206)
        self.assertEqual(partial.content, b'2345')
        self.assertEqual(partial.headers.get('content-range'), 'bytes 2-5/16')

        art = await client.get(f'/music/artwork/{self.track.id}')
        self.assertEqual(art.status_code, 200)
        self.assertEqual(art.headers.get('content-type'), 'image/jpeg')
        self.assertIsNotNone(lookup_track(self.track.id))

"""Optional MySQL 8 integration test. Only a randomly named test database is changed."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from _imports import BACKEND_ROOT as ROOT


def _parse_last_sse(raw_text: str) -> tuple[str, dict]:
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
    return frames[-1]


@unittest.skipUnless(os.getenv('XIAOWAN_TEST_MYSQL_PORT'), 'requires an isolated MySQL instance')
class MultiUserMySQLTest(unittest.IsolatedAsyncioTestCase):
    def make_database(self):
        import pymysql

        from app.database.schema import open_pool

        database = f'xiaowan_test_{uuid4().hex}'
        db_options = {'host': '127.0.0.1', 'port': int(os.environ['XIAOWAN_TEST_MYSQL_PORT']),
                      'user': 'root', 'password': os.getenv('XIAOWAN_TEST_MYSQL_PASSWORD', '')}

        def drop_test_database():
            with pymysql.connect(**db_options) as connection, connection.cursor() as cursor:
                cursor.execute(f'DROP DATABASE IF EXISTS `{database}`')

        self.addCleanup(drop_test_database)
        pool = open_pool(database, **db_options)
        self.addCleanup(pool.close)
        return pool, database, db_options

    async def test_clear_conversations_and_delete_account_are_scoped(self):
        import httpx

        from app import application as main
        from app.accounts.auth_service import hash_password
        from app.accounts.profile import ProfileStore
        from app.accounts.repository import SQLAccountStore
        from app.chat.memory import create_conversation_with_turn, list_conversations
        from app.database.schema import initialize_schema
        from app.llm.legacy_settings import SettingsStore

        pool, _, _ = self.make_database()
        initialize_schema(pool)
        password = 'Private!12'
        admin = SQLAccountStore(pool).initialize_admin(hash_password(password))
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as directory:
            folder = Path(directory)
            profiles = ProfileStore(folder / 'users')
            with patch.object(main, 'settings_store', SettingsStore(folder / 'settings.json')):
                app = main.build_application(pool, profiles, folder, config_root=folder)
                transport = httpx.ASGITransport(app=app)
                async with (app.router.lifespan_context(app),
                            httpx.AsyncClient(transport=transport, base_url='http://testserver') as client,
                            httpx.AsyncClient(transport=transport, base_url='http://testserver') as other):
                    credentials = {'username': 'DeleteMe', 'password': password}
                    registration = {**credentials, 'confirm_password': password}
                    response = await client.post('/auth/register', json=registration)
                    self.assertEqual(response.status_code, 201, response.text)
                    user = response.json()['user']
                    user_id = user['id']
                    for session in (client, other):
                        self.assertEqual((await session.post('/auth/login', json=credentials)).status_code, 200)
                    user_folder = profiles.root / 'DeleteMe'
                    self.assertTrue((user_folder / 'profile.json').exists())

                    turn = {
                        'turn_index': 0,
                        'user': 'test message',
                        'answer': 'test reply',
                        'parts': [{'type': 'text', 'text': 'test reply'}],
                        'created_at': 1000,
                    }
                    for account_id in (user_id, admin.id):
                        saved, _, _ = create_conversation_with_turn(pool.connection, account_id, '测试会话', turn)
                        self.assertTrue(saved)

                    self.assertEqual((await client.delete('/conversations')).status_code, 200)
                    self.assertEqual((await client.get('/conversations')).json()['conversations'], [])
                    create_conversation_with_turn(pool.connection, user_id, '新会话', turn)
                    self.assertEqual((await client.request('DELETE', '/auth/account', json={'current_password': 'wrong'})).status_code, 400)
                    self.assertTrue(user_folder.exists())
                    self.assertEqual((await client.request('DELETE', '/auth/account', json={'current_password': password})).status_code, 200)
                    self.assertEqual((await other.get('/profile')).status_code, 401)
                    self.assertFalse(user_folder.exists())
                    self.assertEqual(list_conversations(pool.connection, user_id), [])
                    self.assertEqual(len(list_conversations(pool.connection, admin.id)), 1)
                    response = await client.post('/auth/register', json=registration)
                    self.assertEqual(response.status_code, 201, response.text)
                    replacement = response.json()['user']
                    self.assertNotEqual(replacement['id'], user_id)
                    self.assertEqual((await other.post('/auth/login', json={'username': 'admin', 'password': password})).status_code, 200)
                    self.assertEqual((await other.request('DELETE', '/auth/account', json={'current_password': password})).status_code, 403)

    def test_compression_summarizes_oldest_rows_outside_the_cache(self):
        from app.chat.memory import ConversationMemory, create_conversation_with_turn, get_conversation_detail
        from app.database.schema import initialize_schema

        pool, _, _ = self.make_database()
        initialize_schema(pool)
        prompts = []

        def summarize(messages):
            prompts.append(messages[-1]['content'])
            return SimpleNamespace(content='最早两轮的摘要')

        with (
            patch('app.chat.memory.HISTORY_CACHE_LIMIT', 4),
            patch('app.chat.memory.HISTORY_COMPRESSION_BATCH_SIZE', 2),
        ):
            _, conv_a, mem_a = create_conversation_with_turn(pool.connection, 1, 'A', {
                'turn_index': 0, 'user': 'private-0', 'answer': '回复', 'parts': [], 'created_at': 1000,
            })
            for round_id in range(1, 6):
                self.assertTrue(mem_a.record_turn({
                    'turn_index': round_id, 'user': f'private-{round_id}', 'answer': '回复',
                    'parts': [], 'created_at': 1000 + round_id,
                })[0])
            create_conversation_with_turn(pool.connection, 2, 'B', {
                'turn_index': 0, 'user': 'another account', 'answer': '回复', 'parts': [], 'created_at': 1000,
            })

            account = ConversationMemory(1, conv_a['id'], pool.connection)
            self.assertTrue(account.has_older_history)
            self.assertEqual([row['turn_index'] for row in account.history_cache], [2, 3, 4, 5])
            account.compress_history(SimpleNamespace(invoke=summarize))

            self.assertIn('private-0', prompts[0])
            self.assertIn('private-1', prompts[0])
            self.assertNotIn('private-2', prompts[0])
            self.assertNotIn('another account', prompts[0])
            self.assertFalse(account.has_older_history)
            self.assertEqual(account.next_turn_index, 6)
            self.assertEqual(ConversationMemory(1, conv_a['id'], pool.connection).abstract_cache, '最早两轮的摘要')
            self.assertEqual(len(get_conversation_detail(pool.connection, 1, conv_a['id'])['turns']), 6)

    async def test_corrupt_legacy_profile_does_not_prevent_startup(self):
        import httpx

        from app import application as main
        from app.accounts.auth_service import hash_password
        from app.accounts.profile import ProfileStore
        from app.accounts.repository import SQLAccountStore
        from app.config.system_config import DefaultsConfig, SystemConfig
        from app.database.schema import initialize_schema
        from app.llm.legacy_settings import SettingsStore

        pool, _, _ = self.make_database()
        initialize_schema(pool)
        password = 'Admin!2026'
        SQLAccountStore(pool).initialize_admin(hash_password(password))
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as directory:
            folder = Path(directory)
            (folder / 'profile.json').write_text('{broken', encoding='utf-8')
            profiles = ProfileStore(folder / 'users', defaults=DefaultsConfig(avatar_id='bear'))
            config = SystemConfig(defaults=DefaultsConfig(avatar_id='bear'))
            with patch.object(main, 'settings_store', SettingsStore(folder / 'settings.json')):
                app = main.build_application(pool, profiles, folder, config_root=folder, system_config=config)
                async with (app.router.lifespan_context(app),
                            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as client):
                    self.assertEqual((await client.post('/auth/login', json={'username': 'admin', 'password': password})).status_code, 200)
                    profile = (await client.get('/profile')).json()
                    self.assertEqual(profile['nickname'], 'admin')
                    self.assertEqual(profile['avatar_id'], 'bear')

    def test_existing_account_preferences_migrate_on_first_read(self):
        from app.accounts.repository import SQLAccountStore
        from app.accounts.auth_service import hash_password
        from app.database.schema import initialize_schema
        from app.accounts.profile import Profile, ProfileStore
        from app.accounts.preferences import Preferences, UserPreferencesStore
        from app.accounts.directory import UserDirectoryStore

        pool, _, _ = self.make_database()
        initialize_schema(pool)
        accounts = SQLAccountStore(pool)
        user = accounts.register('Legacy_User', hash_password('test only'))
        legacy = UserPreferencesStore(pool)
        legacy.import_legacy(user.id, Preferences(send_shortcut='ctrl_enter'))
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as directory:
            profiles = ProfileStore(Path(directory) / 'profiles')
            data = UserDirectoryStore(profiles, legacy)
            profiles.update(user.id, Profile(nickname='旧资料', avatar_id='fox'))
            before = profiles.path_for(user.id).read_bytes()
            self.assertFalse(data.preferences.path_for(user.id).exists())

            self.assertEqual(data.preferences.get(user.id).send_shortcut, 'ctrl_enter')
            self.assertTrue(data.preferences.path_for(user.id).exists())
            self.assertEqual(profiles.path_for(user.id).read_bytes(), before)
            data.preferences.update(user.id, Preferences())
            self.assertEqual(data.preferences.get(user.id).send_shortcut, 'enter')
            self.assertEqual(legacy.find(user.id).send_shortcut, 'ctrl_enter')

    async def test_migration_account_isolation_concurrent_streams_and_restart(self):
        import httpx
        from langchain_core.messages import AIMessageChunk

        from app.llm import factory as model_factory
        from app.llm.catalog import default_model_catalog
        from app import application as main
        from app.accounts.auth_service import hash_password
        from app.accounts.repository import SQLAccountStore
        from app.database.schema import initialize_schema, open_pool
        from app.accounts.profile import ProfileStore
        from app.llm.legacy_settings import SettingsStore

        pool, database, db_options = self.make_database()
        with pool.connection() as connection, connection.cursor() as cursor:
            cursor.execute('''CREATE TABLE users (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                username VARCHAR(32) NOT NULL,
                username_key VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL,
                role VARCHAR(16) NOT NULL
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4''')
            legacy_password = 'Legacy!2026'
            cursor.execute('INSERT INTO users (username, username_key, password_hash, role) VALUES (%s, %s, %s, %s)',
                           ('LegacyUser', 'legacyuser', hash_password(legacy_password), 'user'))
            legacy_id = cursor.lastrowid
            cursor.execute('CREATE TABLE history_messages (conversation_round INT PRIMARY KEY, user MEDIUMTEXT, assistant MEDIUMTEXT) ENGINE=MyISAM')
            cursor.execute('CREATE TABLE abstract_messages (abstract MEDIUMTEXT) ENGINE=MyISAM')
            # 模拟已有会话表的升级路径，不预先创建情绪列。
            cursor.execute('''CREATE TABLE conversation_turns (
                conversation_id BIGINT UNSIGNED NOT NULL, user_id BIGINT UNSIGNED NOT NULL,
                turn_index INT NOT NULL, user MEDIUMTEXT NOT NULL, answer MEDIUMTEXT NOT NULL,
                parts MEDIUMTEXT NOT NULL, created_at BIGINT NOT NULL,
                PRIMARY KEY (conversation_id, turn_index)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4''')
            connection.commit()

        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as directory:
            folder = Path(directory)
            credential = 'test admin password'
            initialize_schema(pool)
            SQLAccountStore(pool).initialize_admin(hash_password(credential))
            (folder / 'profile.json').write_text('{"nickname":"旧昵称","avatar_id":"frog"}', encoding='utf-8')
            profiles = ProfileStore(folder / 'profiles')
            legacy_folder = profiles.root / str(legacy_id)
            legacy_folder.mkdir(parents=True)
            (legacy_folder / 'profile.json').write_text('{"nickname":"已有账号","avatar_id":"fox"}', encoding='utf-8')
            logs = legacy_folder / 'logs'
            logs.mkdir()
            (logs / 'app.log.1').write_text('legacy archive', encoding='utf-8')
            model_settings = SettingsStore(folder / 'settings.json')
            catalog = default_model_catalog()
            catalog.providers['deepseek'].models.extend(['test-model', 'my-model'])
            model_settings.path.write_text(json.dumps({
                'model': {'model_merchant': 'deepseek', 'model_name': 'test-model'},
                'preferences': {'send_shortcut': 'ctrl_enter'},
            }), encoding='utf-8')
            started = Event()
            release = Event()

            admin_key = 'admin-only-placeholder'
            personal_key = 'personal-placeholder'

            def make_stream_model(label):
                class FakeStreamModel:
                    def stream(self_, messages):
                        user_msg = messages[-1].content
                        if 'wait for B' in user_msg:
                            self.assertNotIn('[emotion:', messages[0].content)
                            started.set()
                            if not release.wait(10):
                                raise TimeoutError('B did not finish independently')
                        if 'message B' in user_msg:
                            joined = '\n'.join(m.content for m in messages)
                            self.assertNotIn('wait for B', joined)
                            self.assertIn('[emotion:', messages[0].content)
                            yield AIMessageChunk(content='[emotion:happy]\n')
                        yield AIMessageChunk(content=f'{label}::回复', usage_metadata={
                            'input_tokens': 10, 'output_tokens': 4, 'total_tokens': 14,
                        })

                    def invoke(self_, _):
                        return SimpleNamespace(content='summary')

                return FakeStreamModel()

            def create_agents(merchant, key, name, *, base_url, adapter, public_only=False):
                self.assertEqual(base_url, 'https://api.deepseek.com')
                self.assertIn(key, (admin_key, personal_key))
                self.assertEqual(adapter, 'openai')
                stub = make_stream_model(name)
                return (stub, stub)

            with patch.object(main, 'settings_store', model_settings), \
                    patch.dict(os.environ, {'DEEPSEEK_API_KEY': admin_key}), \
                    patch.object(model_factory, 'create_agents', side_effect=create_agents) as factory, \
                    patch.object(model_factory, 'create_model', return_value=SimpleNamespace(invoke=lambda _: None)) as validator:
                app = main.build_application(pool, profiles, folder, config_root=folder, model_catalog=catalog)
                async with app.router.lifespan_context(app):
                    self.assertFalse(legacy_folder.exists())
                    self.assertEqual((profiles.root / 'LegacyUser' / 'logs' / 'app.log.1').read_text(encoding='utf-8'),
                                     'legacy archive')
                    with pool.connection() as connection, connection.cursor() as cursor:
                        cursor.execute('''
                            SELECT table_name, engine FROM information_schema.tables
                            WHERE table_schema = DATABASE()
                              AND table_name IN ('conversations', 'conversation_turns', 'history_messages', 'abstract_messages')
                        ''')
                        self.assertEqual(dict(cursor.fetchall()), {
                            'conversations': 'InnoDB', 'conversation_turns': 'InnoDB',
                        })
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as a, \
                            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://testserver') as b:
                        admin_info = (await a.post('/auth/login', json={'username': 'admin', 'password': credential})).json()['user']
                        self.assertEqual(admin_info['role'], 'admin')
                        self.assertEqual((await a.get('/profile')).json()['nickname'], '旧昵称')
                        self.assertEqual((await a.get('/settings')).json()['preferences']['send_shortcut'], 'ctrl_enter')
                        user_credential = 'UserTest!2026'
                        registration = {'username': 'Second_User', 'password': user_credential, 'confirm_password': user_credential}
                        first, second = await asyncio.gather(
                            b.post('/auth/register', json=registration),
                            b.post('/auth/register', json={**registration, 'username': 'second_user'}),
                        )
                        self.assertEqual(sorted([first.status_code, second.status_code]), [201, 409])
                        winner = first if first.status_code == 201 else second
                        registered_user = winner.json()['user']
                        personal_folder = profiles.root / registered_user['username']
                        login_b = await b.post('/auth/login', json={'username': 'second_user', 'password': user_credential})
                        self.assertEqual(login_b.status_code, 200, login_b.text)
                        personal_file = personal_folder / 'model.json'
                        self.assertFalse((await b.get('/settings')).json()['model_ready'])
                        rejected = await b.post('/chat/stream', json={'user_input': 'must not use admin', 'turn_id': 't0'})
                        self.assertEqual(rejected.status_code, 403, rejected.text)
                        self.assertEqual(rejected.json()['detail']['code'], 'CHAT_NOT_STARTED')

                        options = {'model_merchant': 'deepseek', 'model_name': 'blocked'}
                        for path in ('/model', '/model/test'):
                            denied = await b.post(path, json=options)
                            self.assertEqual(denied.status_code, 403, denied.text)
                        personal = {**options, 'model_name': 'my-model', 'api_key': personal_key}
                        self.assertEqual((await a.post('/model/personal', json=personal)).status_code, 403)
                        invalid = await b.post('/model/personal', json={**personal, 'base_url': 'https://127.0.0.1/v1'})
                        self.assertEqual(invalid.status_code, 200)
                        self.assertFalse(invalid.json()['status'])
                        self.assertNotIn(personal_key, invalid.text)
                        test = await b.post('/model/personal/test', json=personal)
                        self.assertTrue(test.json()['status'], test.text)
                        self.assertTrue((await a.post('/model/test', json={**options, 'model_name': 'test-model'})).json()['status'])
                        self.assertIsNone(json.loads(personal_file.read_text(encoding='utf-8'))['active_provider'])
                        self.assertTrue((await b.post('/model/personal', json=personal)).json()['status'])
                        self.assertEqual(validator.call_args.args[1], personal_key)
                        self.assertEqual(factory.call_args.args[1], personal_key)

                        updated_b = await b.post('/profile', json={'nickname': '第二个账号', 'avatar_id': 'fox'})
                        self.assertEqual(updated_b.status_code, 200, updated_b.text)
                        prefs = {'send_shortcut': 'ctrl_enter', 'emotion_mode': 'full'}
                        self.assertEqual((await b.post('/settings', json=prefs)).status_code, 200)
                        self.assertEqual((await a.post('/settings', json={'send_shortcut': 'enter'})).status_code, 200)
                        self.assertEqual((await a.get('/conversations')).json()['conversations'], [])

                        waiting_a = asyncio.create_task(a.post('/chat/stream', json={'user_input': 'wait for B', 'turn_id': 'ta'}))
                        try:
                            if not await asyncio.to_thread(started.wait, 8):
                                outcome = waiting_a.result().text if waiting_a.done() else 'request still running'
                                self.fail(f'first account did not reach its model: {outcome}')
                            reply_b = await asyncio.wait_for(
                                b.post('/chat/stream', json={'user_input': 'message B', 'turn_id': 'tb'}), 7,
                            )
                            self.assertEqual(reply_b.status_code, 200, reply_b.text)
                            self.assertFalse(waiting_a.done())
                        finally:
                            release.set()
                            reply_a = await waiting_a
                        self.assertEqual(reply_a.status_code, 200, reply_a.text)

                        for client, http_reply, message in ((a, reply_a, 'wait for B'), (b, reply_b, 'message B')):
                            ev, payload = _parse_last_sse(http_reply.text)
                            self.assertEqual(ev, 'done')
                            self.assertTrue(payload['saved'])
                            label = 'test-model' if client is a else 'my-model'
                            expected = f'{label}::回复'
                            self.assertEqual(payload['turn']['answer'], expected)
                            convs = (await client.get('/conversations')).json()['conversations']
                            self.assertEqual(len(convs), 1)
                            detail = (await client.get(f"/conversations/{convs[0]['id']}")).json()
                            self.assertEqual([(t['user'], t['answer']) for t in detail['turns']], [(message, expected)])
                            expected_emotion = 'happy' if client is b else None
                            self.assertEqual(payload['turn'].get('emotion'), expected_emotion)
                            self.assertEqual(detail['turns'][0].get('emotion'), expected_emotion)
                            self.assertEqual('event: emotion\n' in http_reply.text, client is b)
                            self.assertNotIn('[emotion:', http_reply.text)

                        await self.check_admin_controls(a, b, registered_user['id'], user_credential)
                        new_admin_password = 'NewAdmin!2026'
                        changed = await a.post('/auth/password', json={
                            'current_password': credential, 'new_password': new_admin_password,
                            'confirm_password': new_admin_password,
                        })
                        self.assertEqual(changed.status_code, 200, changed.text)

                admin_log = (profiles.root / 'admin' / 'logs' / 'app.log').read_text(encoding='utf-8')
                personal_log = (personal_folder / 'logs' / 'app.log').read_text(encoding='utf-8')
                for contents in (admin_log, personal_log):
                    self.assertIn('模型连接测试完成', contents)
                    self.assertIn('第 1 轮', contents)
                    for secret in (admin_key, personal_key, 'wait for B', 'message B'):
                        self.assertNotIn(secret, contents)

                resumed_pool = open_pool(database, **db_options)
                self.addCleanup(resumed_pool.close)
                resumed = main.build_application(resumed_pool, ProfileStore(profiles.root), folder, config_root=folder,
                                                 model_catalog=catalog)
                async with resumed.router.lifespan_context(resumed):
                    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=resumed), base_url='http://testserver') as b:
                        self.assertEqual((await b.post('/auth/login', json={'username': 'Second_User', 'password': user_credential})).status_code, 200)
                        self.assertEqual((await b.get('/conversations')).json()['conversations'], [])
                        usage = (await b.get('/usage')).json()
                        self.assertEqual(usage['used_today'], 28)
                        self.assertEqual(usage['rows'][0]['requests'], 2)

    async def check_admin_controls(self, admin, user, user_id, password):
        from datetime import date, timedelta

        account = f'/admin/accounts/{user_id}'
        price = dict(provider='deepseek', model='my-model', input_price=2, output_price=8)
        self.assertEqual((await user.get('/music/playlists')).json()['playlists'], [])
        selection = (await user.put('/tools', json={'enabled': ['calculate']})).json()
        self.assertEqual([tool['name'] for tool in selection['tools'] if tool['enabled']], ['calculate'])
        self.assertTrue(all(tool['enabled'] for tool in (await admin.get('/tools')).json()['tools']))
        for resp in (await user.get('/admin/overview'), await user.get('/usage?account_id=0'),
                     await user.patch(account, json={'daily_limit': 1}), await user.put('/admin/prices', json=price)):
            self.assertEqual(resp.status_code, 403, resp.text)
        report = (await user.get('/usage?days=1')).json()
        self.assertEqual(report['used_today'], 14)
        self.assertEqual(report['rows'][0]['model'], 'my-model')
        self.assertIsNone(report['rows'][0]['cost'])
        with patch('app.database.usage.today', return_value=date.fromisoformat(report['today']) + timedelta(days=1)):
            self.assertEqual((await user.get('/usage?days=1')).json()['rows'], [])
            tomorrow = (await user.get('/usage?days=2')).json()
            self.assertEqual(tomorrow['used_today'], 0)
            self.assertEqual(tomorrow['rows'], report['rows'])
        self.assertEqual((await admin.get('/usage?account_id=0')).json()['used_today'], 28)
        for invalid in ({'model': 'unknown'}, {'input_price': -1}, {'input_price': 0.0000001}, {'output_price': None}):
            self.assertEqual((await admin.put('/admin/prices', json={**price, **invalid})).status_code, 422)
        for invalid in ({}, {'enabled': None}, {'daily_limit': False}, {'daily_limit': 0}, {'role': 'admin'}):
            self.assertEqual((await admin.patch(account, json=invalid)).status_code, 422)
        self.assertEqual((await admin.put('/admin/prices', json=price)).json(), price)
        report = (await admin.get(f'/usage?account_id={user_id}')).json()
        self.assertAlmostEqual(report['rows'][0]['cost'], 0.000052)
        overview = (await admin.get('/admin/overview')).json()
        self.assertIn(price, overview['prices'])
        cleared = {**price, 'input_price': None, 'output_price': None}
        self.assertEqual((await admin.put('/admin/prices', json=cleared)).json(), cleared)
        self.assertIsNone((await user.get('/usage')).json()['rows'][0]['cost'])
        self.assertEqual(overview['running'], 0)
        owner = next(row for row in overview['accounts'] if row['role'] == 'admin')
        forbidden = await admin.patch(f"/admin/accounts/{owner['id']}", json={'enabled': False})
        self.assertEqual(forbidden.status_code, 403)
        self.assertEqual((await admin.patch(account, json={'daily_limit': 14})).json()['used_today'], 14)
        turn = {'user_input': 'new message'}
        denied = await user.post('/chat/stream', json=turn)
        self.assertEqual(denied.status_code, 429, denied.text)
        self.assertIn('额度', denied.json()['detail']['message'])
        self.assertFalse((await admin.patch(account, json={'enabled': False})).json()['enabled'])
        self.assertEqual((await user.get('/usage')).status_code, 401)
        credentials = {'username': 'Second_User', 'password': password}
        self.assertEqual((await user.post('/auth/login', json=credentials)).status_code, 403)
        self.assertEqual((await admin.patch(account, json={'enabled': True})).json()['daily_limit'], 14)
        self.assertEqual((await user.post('/auth/login', json=credentials)).status_code, 200)
        self.assertIsNone((await admin.patch(account, json={'daily_limit': None})).json()['daily_limit'])
        self.assertEqual((await user.post('/chat/stream', json=turn)).status_code, 200)

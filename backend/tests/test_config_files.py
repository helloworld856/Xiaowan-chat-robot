import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import _imports


class ConfigFileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_backend_requires_env_password_on_an_empty_database(self):
        from fastapi.testclient import TestClient
        from app.accounts.profile import ProfileStore
        from app.application import build_application

        with (patch('app.application.SQLAccountStore') as accounts,
              patch('app.application.initialize_schema'),
              patch('app.application.reset_chat_history') as reset):
            accounts.return_value.get_admin.return_value = None
            app = build_application(MagicMock(), ProfileStore(self.root / 'user_data'), self.root / 'auth_config')
            with self.assertRaisesRegex(RuntimeError, 'ADMIN_INITIAL_PASSWORD'), TestClient(app):
                self.fail('没有管理员时不应启动服务')
            accounts.return_value.initialize_admin.assert_not_called()
            reset.assert_not_called()

    def test_startup_initializes_admin_from_dotenv_once(self):
        from fastapi.testclient import TestClient
        from app.accounts.auth_service import _verify_password
        from app.accounts.profile import ProfileStore
        from app.accounts.repository import User
        from app.application import build_application
        from app.llm.legacy_settings import SettingsStore
        from app.config.system_config import SystemConfig

        password = 'a ${UNEXPANDED}'
        env_file = self.root / '.env'
        env_file.write_text(f"ADMIN_INITIAL_PASSWORD='{password}'\nADMIN_PROVIDERS='{{}}'\n", encoding='utf-8')
        admin = User(12, 'admin', 'admin')
        config = SystemConfig(chat={'clear_history_on_startup': False})
        with (patch('app.application.SQLAccountStore') as accounts,
              patch('app.application.initialize_schema'),
              patch('app.application.settings_store', SettingsStore(self.root / 'settings.json')),
              patch('app.accounts.preferences.UserPreferencesStore.find', return_value=None)):
            store = accounts.return_value
            store.get_admin.side_effect = [None, admin]
            store.initialize_admin.return_value = admin
            for _ in range(2):
                profiles = ProfileStore(self.root / 'users')
                app = build_application(MagicMock(), profiles, self.root / 'auth_config', system_config=config)
                with TestClient(app):
                    self.assertTrue(profiles.path_for(admin.id).is_file())
                env_file.write_text("ADMIN_PROVIDERS='{}'\n", encoding='utf-8')
        store.initialize_admin.assert_called_once()
        self.assertTrue(_verify_password(password, store.initialize_admin.call_args.args[0]))

    def test_initial_admin_password_accepts_six_to_eighteen_characters(self):
        from fastapi.testclient import TestClient
        from app.accounts.profile import ProfileStore
        from app.accounts.repository import Account, User
        from app.application import build_application
        from app.llm.legacy_settings import SettingsStore
        from app.config.system_config import SystemConfig

        admin = User(12, 'admin', 'admin')
        config = SystemConfig(chat={'clear_history_on_startup': False})
        for length, allowed in ((5, False), (6, True), (18, True), (19, False)):
            with (self.subTest(length=length),
                  patch('app.application.SQLAccountStore') as accounts,
                  patch('app.application.initialize_schema'),
                  patch('app.application.settings_store', SettingsStore(self.root / 'settings.json')),
                  patch('app.accounts.preferences.UserPreferencesStore.find', return_value=None)):
                password = '密' * length
                (self.root / '.env').write_text(f"ADMIN_INITIAL_PASSWORD='{password}'\n", encoding='utf-8')
                store = accounts.return_value
                store.get_admin.return_value = None

                def initialize_admin(password_hash):
                    store.find.return_value = Account(admin, password_hash)
                    return admin

                store.initialize_admin.side_effect = initialize_admin
                app = build_application(MagicMock(), ProfileStore(self.root / 'users'),
                                        self.root / 'auth_config', system_config=config)
                if allowed:
                    with TestClient(app) as client:
                        response = client.post('/auth/login', json={'username': 'admin', 'password': password})
                        self.assertEqual(response.status_code, 200)
                        self.assertEqual(response.json()['user']['role'], 'admin')
                else:
                    with self.assertRaisesRegex(RuntimeError, '6–18.*ADMIN_INITIAL_PASSWORD'), TestClient(app):
                        self.fail('超出长度范围的初始密码不应启动服务')
                    store.initialize_admin.assert_not_called()

    def test_older_global_config_is_extended_with_comments_and_keeps_existing_values(self):
        from app.config.system_config import load_system_config

        path = self.root / 'app' / 'config' / 'system_config.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"database":{"password":"p//w"},"chat":{"queue_size":19}}', encoding='utf-8')
        loaded = load_system_config(self.root, migrate=True)
        self.assertEqual(loaded.database.password.get_secret_value(), 'p//w')
        self.assertEqual(loaded.chat.queue_size, 19)
        self.assertEqual(loaded.auth.session_ttl_seconds, 28800)
        self.assertTrue(loaded.defaults.quick_commands)
        self.assertEqual(loaded.defaults.scene, 'off')
        self.assertIn('//', path.read_text(encoding='utf-8'))
        self.assertIn('"session_ttl_seconds": 28800', path.read_text(encoding='utf-8'))
        self.assertEqual(load_system_config(self.root), loaded)
        self.assertNotIn('p//w', path.read_text(encoding='utf-8'))
        self.assertIn("MYSQL_PASSWORD='p//w'", (self.root / '.env').read_text(encoding='utf-8'))

    def test_new_account_defaults_cover_all_preferences(self):
        from app.accounts.preferences import Preferences
        from app.config.system_config import load_system_config, system_config_path
        from app.utils.files import strip_json_line_comments

        load_system_config(self.root, migrate=True)
        path = system_config_path(self.root)
        data = json.loads(strip_json_line_comments(path.read_text(encoding='utf-8')))
        for name, value in Preferences().model_dump().items():
            with self.subTest(preference=name):
                self.assertEqual(data['defaults'][name], value)

        data['defaults'].update(quick_commands=False, scene='rain')
        path.write_text(json.dumps(data), encoding='utf-8')
        defaults = load_system_config(self.root, migrate=True).defaults
        self.assertFalse(defaults.quick_commands)
        self.assertEqual(defaults.scene, 'rain')
        self.assertEqual(load_system_config(self.root).defaults, defaults)

    def test_system_catalog_migrates_to_lists_and_backs_up_old_address_overrides(self):
        from app.config.system_config import SystemConfig, load_system_config

        path = self.root / 'app' / 'config' / 'system_config.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        data = SystemConfig().model_dump(mode='json')
        data['models']['providers']['deepseek']['models'] = {
            'deepseek-v4-flash': {'base_url': 'https://old-model.example/v1'}, 'deepseek-v4-pro': {},
        }
        path.write_text(json.dumps(data), encoding='utf-8')
        catalog = load_system_config(self.root, migrate=True).models
        self.assertEqual(catalog.providers['deepseek'].default_model, 'deepseek-v4-flash')
        self.assertEqual(catalog.endpoint('deepseek').base_url, 'https://api.deepseek.com')
        self.assertEqual(catalog.providers['deepseek'].models, ['deepseek-v4-flash', 'deepseek-v4-pro'])
        self.assertTrue(path.with_name('system_config.json.before-provider.bak').exists())

    def test_commented_config_preserves_operator_notes_on_restarts(self):
        from app.config.system_config import load_system_config

        path = self.root / 'app' / 'config' / 'system_config.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        text = '{\n // 用户自己记的说明\n "chat": {"clear_history_on_startup": false}\n}\n'
        path.write_text(text, encoding='utf-8')
        self.assertFalse(load_system_config(self.root, migrate=True).chat.clear_history_on_startup)
        self.assertEqual(path.read_text(encoding='utf-8'), text)

    def test_password_migration_preserves_comments_and_special_characters(self):
        from app.config.system_config import load_system_config

        path = self.root / 'app' / 'config' / 'system_config.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        password = "p'\\#${LITERAL}//word"
        path.write_text(
            '{\n // operator note\n "database": {"host":"database.example","password":'
            + json.dumps(password) + '}\n}\n', encoding='utf-8',
        )
        env = self.root / '.env'
        existing = "# Keep my settings\nADMIN_PROVIDERS='{}'\n"
        env.write_text(existing, encoding='utf-8')
        loaded = load_system_config(self.root, migrate=True)
        self.assertEqual(loaded.database.password.get_secret_value(), password)
        self.assertEqual(load_system_config(self.root).database.password.get_secret_value(), password)
        self.assertTrue(env.read_text(encoding='utf-8').startswith(existing))
        self.assertIn('// operator note', path.read_text(encoding='utf-8'))
        self.assertIn('"host":"database.example"', path.read_text(encoding='utf-8'))
        self.assertNotIn('"password"', path.read_text(encoding='utf-8'))

    def test_env_password_overrides_a_legacy_json_password(self):
        from app.config.system_config import load_system_config

        path = self.root / 'app' / 'config' / 'system_config.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"database":{"password":"old-test-password"}}', encoding='utf-8')
        env = self.root / '.env'
        existing = "MYSQL_PASSWORD='test-configured-password'\n"
        env.write_text(existing, encoding='utf-8')
        self.assertEqual(load_system_config(self.root, migrate=True).database.password.get_secret_value(),
                         'test-configured-password')
        self.assertEqual(env.read_text(encoding='utf-8'), existing)
        self.assertNotIn('old-test-password', path.read_text(encoding='utf-8'))

    def test_failed_env_write_keeps_the_legacy_config_for_retry(self):
        from app.config.system_config import load_system_config

        path = self.root / 'app' / 'config' / 'system_config.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        original = '{"database":{"password":"test-password"}}'
        path.write_text(original, encoding='utf-8')
        with patch('app.config.system_config.atomic_write_text', side_effect=OSError('write failed')):
            with self.assertRaisesRegex(ValueError, r'backend/\.env'):
                load_system_config(self.root, migrate=True)
        self.assertEqual(path.read_text(encoding='utf-8'), original)
        self.assertFalse((self.root / '.env').exists())

    def test_personal_model_switch_reuses_the_provider_address_and_key(self):
        from app.llm.personal_models import PersonalModel, PersonalModelStore

        store = PersonalModelStore(self.root / 'user_data')
        first = PersonalModel(model_merchant='deepseek', model_name='first', api_key='first-key')
        second = PersonalModel(model_merchant='deepseek', model_name='second')
        store.update(12, first, (object(),) * 3)
        store.update(12, second, (object(),) * 3)
        path = store.path_for(12)
        data = json.loads(path.read_text(encoding='utf-8'))
        data['providers']['deepseek']['base_url'] = 'https://saved-provider.example/v1'
        path.write_text(json.dumps(data), encoding='utf-8')
        with patch('app.llm.factory.create_agents') as create_agents:
            store.agents_for(12)
        self.assertEqual(create_agents.call_args.kwargs['base_url'], 'https://saved-provider.example/v1')
        self.assertEqual(data['providers']['deepseek']['model_name'], 'second')
        self.assertEqual(data['providers']['deepseek']['api_key'], 'first-key')
        self.assertEqual(set(data['providers']['deepseek']), {'base_url', 'model_name', 'api_key'})

    def test_personal_model_requires_explicit_key_for_an_address_change(self):
        from app.llm.personal_models import PersonalModel, PersonalModelStore

        store = PersonalModelStore(self.root / 'users')
        model = PersonalModel(model_merchant='deepseek', model_name='first', api_key='original-test-key')
        self.assertTrue(store.update(12, model, ()))
        custom = PersonalModel(model_merchant='deepseek', model_name='second', base_url='https://models.example.test/v1')
        with self.assertRaisesRegex(ValueError, '重新填写'):
            store.selection(12, custom)
        self.assertTrue(store.update(12, PersonalModel(**custom.model_dump(exclude={'api_key'}),
                                                       api_key='replacement-test-key'), ()))
        same_address = store.selection(12, custom)
        self.assertEqual(same_address.base_url, custom.base_url)
        self.assertEqual(same_address.api_key.get_secret_value(), 'replacement-test-key')
        with self.assertRaisesRegex(ValueError, '重新填写'):
            store.selection(12, custom.model_copy(update={'base_url': ''}))

    def test_grouped_personal_config_keeps_the_active_record_and_backs_up_other_profiles(self):
        from app.llm.personal_models import PersonalModelStore

        store = PersonalModelStore(self.root / 'users')
        path = store.path_for(12)
        path.parent.mkdir(parents=True)
        old = {
            'active': {'model_merchant': 'deepseek', 'model_name': 'second'},
            'models': {'deepseek': {
                'first': {'base_url': 'https://first.example/v1', 'adapter': 'openai', 'api_key': 'old-first'},
                'second': {'base_url': 'https://second.example/v1', 'adapter': 'openai', 'api_key': 'old-second'},
            }},
        }
        path.write_text(json.dumps(old), encoding='utf-8')
        active = store.get(12)
        self.assertEqual(active.base_url, 'https://second.example/v1')
        self.assertEqual(active.api_key.get_secret_value(), 'old-second')
        backup = path.with_name(path.name + '.before-provider.bak')
        self.assertEqual(json.loads(backup.read_text(encoding='utf-8')), old)

    def test_system_config_migrates_legacy_values_once_and_uses_json_afterward(self):
        from app.utils.files import strip_json_line_comments
        from app.config.system_config import load_system_config

        legacy = self.root / '.env'
        legacy.write_text('PASSWORD=old-password\nXIAOWAN_CHAT_QUEUE_SIZE=15\n', encoding='utf-8')
        with patch.dict('os.environ', {}, clear=True):
            path = self.root / 'app' / 'config' / 'system_config.json'
            self.assertEqual(load_system_config(self.root).chat.queue_size, 15)
            self.assertFalse(path.exists())
            config = load_system_config(self.root, migrate=True)
            data = json.loads(strip_json_line_comments(path.read_text(encoding='utf-8')))
            self.assertEqual(config.database.password.get_secret_value(), 'old-password')
            self.assertNotIn('password', data['database'])
            self.assertIn("MYSQL_PASSWORD='old-password'", legacy.read_text(encoding='utf-8'))
            self.assertEqual(data['chat']['queue_size'], 15)
            path.write_text(json.dumps({**data, 'server': {'host': '127.0.0.1', 'port': 8123}}), encoding='utf-8')
            new_env = legacy.read_text(encoding='utf-8').replace('PASSWORD=old-password\n', 'PASSWORD=other-password\n')
            legacy.write_text(new_env, encoding='utf-8')
            reloaded = load_system_config(self.root, migrate=True)
        self.assertEqual(reloaded.database.password.get_secret_value(), 'old-password')
        self.assertEqual(reloaded.chat.queue_size, 15)
        self.assertEqual(reloaded.server.port, 8123)

    def test_invalid_system_config_reports_filename_without_credentials(self):
        from app.config.system_config import load_system_config

        path = self.root / 'app' / 'config' / 'system_config.json'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"database":{"password":"private-test-value"},"chat":{"queue_size":0}}', encoding='utf-8')
        with self.assertRaisesRegex(ValueError, r'system_config\.json') as error:
            load_system_config(self.root, migrate=True)
        self.assertNotIn('private-test-value', str(error.exception))

    def test_admin_import_preserves_other_env_entries_and_runs_once(self):
        from dotenv import dotenv_values
        from app.llm.admin_models import AdminModelStore, import_legacy_admin_model
        from app.llm.schemas import ModelSettings

        path = self.root / '.env'
        path.write_text('# keep this\nPASSWORD=old-db-password\nDEFAULT_MODEL_MERCHANT=tongyi\n'
                        'DEFAULT_MODEL_NAME=ignored-old-placeholder\n', encoding='utf-8')
        store = AdminModelStore(path)
        selection = ModelSettings(model_merchant='deepseek', model_name='legacy-model', base_url='https://example.test/v1')
        imported = store.initialize(lambda: import_legacy_admin_model(selection, {
            'DEEPSEEK_API_KEY': 'test-deepseek', 'TONGYI_API_KEY': 'test-tongyi',
        }))
        self.assertEqual(imported.model, selection)
        self.assertEqual(imported.key_for('tongyi').get_secret_value(), 'test-tongyi')
        values = dotenv_values(path)
        self.assertEqual(values['PASSWORD'], 'old-db-password')
        providers = json.loads(values['ADMIN_PROVIDERS'])
        self.assertEqual(providers['deepseek']['base_url'],
                         'https://example.test/v1')
        self.assertEqual(providers['deepseek']['model_name'], 'legacy-model')
        self.assertNotIn('DEEPSEEK_API_KEY', values)
        self.assertIn('# keep this', path.read_text(encoding='utf-8'))
        self.assertEqual(store.initialize(lambda: self.fail('Legacy config read again')), imported)

    def test_admin_json_migration_prefers_its_model_and_keeps_other_provider_keys(self):
        from app.llm.admin_models import AdminModelStore, import_legacy_admin_model
        from app.llm.schemas import ModelSettings

        previous = self.root / 'model.json'
        model = {'model_merchant': 'tongyi', 'model_name': 'saved-model', 'base_url': 'https://example.test/v1'}
        previous.write_text(json.dumps({'model': model, 'api_keys': {'tongyi': 'json-key'}}), encoding='utf-8')
        store = AdminModelStore(self.root / '.env')
        legacy = ModelSettings(model_merchant='deepseek', model_name='older-model')
        store.initialize(lambda: import_legacy_admin_model(legacy, {
            'DEEPSEEK_API_KEY': 'kept-key', 'TONGYI_API_KEY': 'older-key',
        }, previous=previous))
        state = store.get()
        self.assertEqual(state.model.model_dump(exclude={'temperature', 'max_tokens'}), model)
        self.assertEqual(state.model.temperature, 0.3)
        self.assertIsNone(state.model.max_tokens)
        self.assertEqual(state.key_for('tongyi').get_secret_value(), 'json-key')
        self.assertEqual(state.key_for('deepseek').get_secret_value(), 'kept-key')

    def test_grouped_admin_config_backs_up_old_entries_and_keeps_the_active_model(self):
        from dotenv import dotenv_values
        from app.llm.admin_models import AdminModelStore

        path = self.root / '.env'
        old = {'deepseek': {
            'first': {'base_url': 'https://first.example/v1', 'api_key': 'old-first'},
            'second': {'base_url': 'https://second.example/v1', 'api_key': 'old-second'},
        }}
        path.write_text('DEFAULT_MODEL_MERCHANT=deepseek\nDEFAULT_MODEL_NAME=second\n'
                        f"ADMIN_MODELS='{json.dumps(old)}'\n", encoding='utf-8')
        state = AdminModelStore(path).initialize(lambda: self.fail('Grouped config should be migrated directly'))
        self.assertEqual(state.model.model_name, 'second')
        self.assertEqual(state.model.base_url, 'https://second.example/v1')
        self.assertEqual(state.key_for('deepseek').get_secret_value(), 'old-second')
        backup = dotenv_values(self.root / '.env.before-provider.bak', interpolate=False)
        self.assertEqual(json.loads(backup['ADMIN_MODELS']), old)

    def test_personal_model_file_has_an_official_address_before_model_setup(self):
        from app.llm.personal_models import PersonalModel, PersonalModelStore

        store = PersonalModelStore(self.root / 'user_data')
        store.ensure(12)
        path = store.path_for(12)
        data = json.loads(path.read_text(encoding='utf-8'))
        self.assertIsNone(data['active_provider'])
        self.assertEqual(data['providers']['deepseek']['base_url'], 'https://api.deepseek.com')
        self.assertEqual(data['providers']['tongyi']['base_url'], 'https://dashscope.aliyuncs.com/api/v1')
        selection = PersonalModel(model_merchant='tongyi', model_name='my-model', api_key='fake-key')
        store.update(12, selection, ())
        self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['providers']['tongyi']['base_url'],
                         'https://dashscope.aliyuncs.com/api/v1')

    def test_existing_personal_model_gets_its_official_address_without_changing_the_key(self):
        from app.llm.personal_models import PersonalModelStore

        store = PersonalModelStore(self.root / 'user_data')
        path = store.path_for(12)
        path.parent.mkdir(parents=True)
        original = {'model_merchant': 'tongyi', 'model_name': 'legacy-model', 'api_key': 'legacy-test-key'}
        path.write_text(json.dumps({'model': original}), encoding='utf-8')
        self.assertEqual(store.get(12).public_model().base_url, 'https://dashscope.aliyuncs.com/api/v1')
        saved = json.loads(path.read_text(encoding='utf-8'))
        self.assertEqual(saved['active_provider'], 'tongyi')
        self.assertEqual(saved['providers']['tongyi']['model_name'], 'legacy-model')
        self.assertEqual(saved['providers']['tongyi']['api_key'], 'legacy-test-key')

    def test_database_pool_uses_system_config(self):
        from pydantic import SecretStr
        from app.database.schema import open_pool
        from app.config.system_config import DatabaseConfig

        database = DatabaseConfig(host='db.internal', port=3307, user='app', password=SecretStr('test-password'),
                                  name='AppDatabase')
        with patch('app.database.schema.pymysql.connect') as connect:
            pool = open_pool(config=database)
            try:
                with pool.connection():
                    args = connect.call_args.kwargs
                    self.assertEqual((args['host'], args['port'], args['user'], args['password'], args['database']),
                                     ('db.internal', 3307, 'app', 'test-password', 'AppDatabase'))
            finally:
                pool.close()

    def test_application_startup_migrates_the_actual_admin_and_uses_chat_limits(self):
        from fastapi.testclient import TestClient
        from app.accounts.profile import ProfileStore
        from app.accounts.repository import User
        from app.application import build_application
        from app.llm.legacy_settings import SettingsStore
        from app.config.system_config import ChatConfig

        legacy = self.root / 'auth_config'
        legacy.mkdir()
        (self.root / '.env').write_text('DEEPSEEK_API_KEY=old-admin-key\n', encoding='utf-8')
        old_settings = self.root / 'settings.json'
        old_settings.write_text('{"model":{"model_merchant":"deepseek","model_name":"OldModel"}}', encoding='utf-8')
        db = MagicMock()
        with (patch.dict('os.environ', {}, clear=True),
              patch('app.application.settings_store', SettingsStore(old_settings)),
              patch('app.application.SQLAccountStore') as accounts,
              patch('app.application.initialize_schema'), patch('app.application.reset_chat_history') as reset,
              patch('app.accounts.preferences.UserPreferencesStore.find', return_value=None),
              patch('app.llm.factory.create_agents', return_value=(object(), object())) as agents):
            accounts.return_value.get_admin.return_value = User(12, 'admin', 'admin')
            app = build_application(db, ProfileStore(self.root / 'user_data'), legacy,
                                    chat_config=ChatConfig(concurrency=6, queue_size=10, queue_timeout=3,
                                                           clear_history_on_startup=False))
            with TestClient(app):
                file = app.state.model_configuration.admin_models.get()
                self.assertEqual(file.model.model_name, 'OldModel')
                self.assertEqual(file.key_for('deepseek').get_secret_value(), 'old-admin-key')
                self.assertFalse((self.root / 'user_data' / '12' / 'model.json').exists())
                self.assertEqual(agents.call_args.args, ('deepseek', 'old-admin-key', 'OldModel'))
                self.assertEqual(agents.call_args.kwargs['base_url'], 'https://api.deepseek.com')
                self.assertEqual(app.state.chat._max_waiting, 10)
                self.assertEqual(app.state.chat._wait_timeout, 3)
                reset.assert_not_called()

    def test_startup_without_legacy_settings_uses_global_defaults(self):
        from fastapi.testclient import TestClient
        from app.accounts.profile import ProfileStore
        from app.accounts.repository import User
        from app.application import build_application
        from app.llm.legacy_settings import SettingsStore
        from app.llm.catalog import default_model_catalog
        from app.config.system_config import SystemConfig

        legacy = self.root / 'auth_config'
        legacy.mkdir()
        (self.root / '.env').write_text('TONGYI_API_KEY=test-legacy-key\n', encoding='utf-8')
        catalog = default_model_catalog().model_copy(update={'default_provider': 'tongyi'})
        config = SystemConfig(models=catalog, defaults={'theme': 'theme2', 'send_shortcut': 'ctrl_enter'})
        with (patch.dict('os.environ', {}, clear=True),
              patch('app.application.settings_store', SettingsStore(self.root / 'settings.json')),
              patch('app.application.SQLAccountStore') as accounts,
              patch('app.application.initialize_schema'), patch('app.application.reset_chat_history'),
              patch('app.accounts.preferences.UserPreferencesStore.find', return_value=None),
              patch('app.accounts.preferences.UserPreferencesStore.import_legacy') as import_preferences,
              patch('app.llm.factory.create_agents', return_value=(object(), object())) as agents):
            accounts.return_value.get_admin.return_value = User(12, 'admin', 'admin')
            profiles = ProfileStore(self.root / 'user_data')
            app = build_application(MagicMock(), profiles, legacy, system_config=config)
            with TestClient(app):
                file = app.state.model_configuration.admin_models.get()
                self.assertEqual(file.model.model_merchant, 'tongyi')
                self.assertEqual(file.model.model_name, catalog.providers['tongyi'].default_model)
                self.assertEqual(agents.call_args.args[:2], ('tongyi', 'test-legacy-key'))
                self.assertEqual(app.state.preferences.get(12).theme, 'theme2')
                self.assertEqual(app.state.preferences.get(12).send_shortcut, 'ctrl_enter')
                import_preferences.assert_not_called()

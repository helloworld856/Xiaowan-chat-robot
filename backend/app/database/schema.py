"""创建数据库、迁移表结构，并在应用启动时清理本次运行的会话数据。"""
import re

import pymysql

from app.config.system_config import DatabaseConfig, load_system_config
from .pool import ConnectionPool


def open_pool(database=None, *, config: DatabaseConfig | None = None, create_if_missing=True, **overrides):
    config = config or load_system_config().database
    database = config.name if database is None else database
    if not re.fullmatch(r'[A-Za-z0-9_]+', database):
        raise ValueError('数据库名称无效')
    options = {
        'host': config.host,
        'user': config.user,
        'password': config.password.get_secret_value(),
        'port': config.port,
        'charset': config.charset,
        'connect_timeout': 5,
        'read_timeout': 15,
        'write_timeout': 15,
        **overrides,
    }

    # 连接池按需建连接，只有允许初始化时才补建缺失的数据库。
    def connect():
        try:
            return pymysql.connect(database=database, **options)
        except pymysql.OperationalError as error:
            if error.args[0] != 1049 or not create_if_missing:
                raise
        connection = pymysql.connect(**options)
        try:
            with connection.cursor() as cursor:
                cursor.execute(f'CREATE DATABASE IF NOT EXISTS `{database}` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci')
        finally:
            connection.close()
        return pymysql.connect(database=database, **options)

    return ConnectionPool(connect)


def initialize_schema(pool):
    with pool.connection() as connection, connection.cursor() as cursor:
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS users (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                username VARCHAR(32) NOT NULL,
                username_key VARCHAR(32) CHARACTER SET ascii COLLATE ascii_bin NOT NULL UNIQUE,
                password_hash VARCHAR(255) NOT NULL,
                role VARCHAR(16) NOT NULL,
                uses_username_directory BOOLEAN NOT NULL DEFAULT FALSE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')
        cursor.execute("SHOW COLUMNS FROM users LIKE 'uses_username_directory'")
        if cursor.fetchone() is None:
            cursor.execute('ALTER TABLE users ADD COLUMN uses_username_directory BOOLEAN NOT NULL DEFAULT FALSE')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS account_limits (
                user_id BIGINT UNSIGNED PRIMARY KEY,
                enabled BOOLEAN NOT NULL DEFAULT TRUE,
                daily_limit BIGINT UNSIGNED NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS token_usage_daily (
                user_id BIGINT UNSIGNED NOT NULL,
                usage_date DATE NOT NULL,
                provider VARCHAR(32) NOT NULL,
                model_name VARCHAR(200) NOT NULL,
                input_tokens BIGINT UNSIGNED NOT NULL,
                output_tokens BIGINT UNSIGNED NOT NULL,
                requests BIGINT UNSIGNED NOT NULL,
                estimated_requests BIGINT UNSIGNED NOT NULL,
                PRIMARY KEY (user_id, usage_date, provider, model_name),
                INDEX idx_usage_date (usage_date, user_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS model_prices (
                provider VARCHAR(32) NOT NULL,
                model_name VARCHAR(200) NOT NULL,
                input_price DECIMAL(13,6) NOT NULL,
                output_price DECIMAL(13,6) NOT NULL,
                PRIMARY KEY (provider, model_name)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_bin
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS user_preferences (
                user_id BIGINT UNSIGNED PRIMARY KEY,
                send_shortcut VARCHAR(16) NOT NULL,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS conversations (
                id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
                user_id BIGINT UNSIGNED NOT NULL,
                title VARCHAR(120) NOT NULL,
                abstract MEDIUMTEXT NOT NULL,
                abstract_through_turn INT NOT NULL DEFAULT -1,
                created_at BIGINT NOT NULL,
                updated_at BIGINT NOT NULL,
                INDEX idx_conversations_user_updated (user_id, updated_at, id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS conversation_turns (
                conversation_id BIGINT UNSIGNED NOT NULL,
                user_id BIGINT UNSIGNED NOT NULL,
                turn_index INT NOT NULL,
                user MEDIUMTEXT NOT NULL,
                answer MEDIUMTEXT NOT NULL,
                parts MEDIUMTEXT NOT NULL,
                created_at BIGINT NOT NULL,
                emotion VARCHAR(16) NULL,
                PRIMARY KEY (conversation_id, turn_index),
                INDEX idx_turns_user (user_id, conversation_id)
            ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
        ''')
        cursor.execute("SHOW COLUMNS FROM conversation_turns LIKE 'emotion'")
        if cursor.fetchone() is None:
            cursor.execute('ALTER TABLE conversation_turns ADD COLUMN emotion VARCHAR(16) NULL')
        # 移除旧版单会话陪聊表，统一使用多会话表结构。
        cursor.execute('DROP TABLE IF EXISTS history_messages')
        cursor.execute('DROP TABLE IF EXISTS abstract_messages')
        cursor.execute('''
            SELECT table_name FROM information_schema.tables
            WHERE table_schema = DATABASE() AND engine <> 'InnoDB'
              AND table_name IN ('conversations', 'conversation_turns')
        ''')
        legacy_engines = {table for (table,) in cursor.fetchall()}
        for table in ('conversations', 'conversation_turns'):
            if table in legacy_engines:
                cursor.execute(f'ALTER TABLE {table} ENGINE=InnoDB')
        connection.commit()


def delete_user_history(cursor, user_id: int) -> None:
    cursor.execute('DELETE FROM conversation_turns WHERE user_id = %s', (user_id,))
    cursor.execute('DELETE FROM conversations WHERE user_id = %s', (user_id,))


def reset_chat_history(pool, user_id: int | None = None):
    # 同时清空会话与轮次记录，启动清理可覆盖全部账号。
    with pool.connection() as connection, connection.cursor() as cursor:
        if user_id is None:
            cursor.execute('DELETE FROM conversation_turns')
            cursor.execute('DELETE FROM conversations')
        else:
            delete_user_history(cursor, user_id)
        connection.commit()

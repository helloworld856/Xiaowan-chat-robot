"""Account authentication and process-local cookie sessions."""

import hashlib
import math
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from typing import Callable

from app.config.system_config import AuthConfig, PasswordConfig, RateLimitConfig

from .models import USERNAME_PATTERN, Account, User
from .repository import (HASH_ITERATIONS, AccountDeleteUnknown, AccountStorageError, AccountStore,
                         LocalAccountStore, PasswordCommitUnknown, ReservedUsername, unpack_hash)

COOKIE_NAME = 'xiaowan_session'
TOKEN_PATTERN = re.compile(r'[a-zA-Z0-9_-]{43}')


class InvalidCredentials(Exception):
    pass


class AccountDisabled(Exception):
    pass


class InvalidSession(Exception):
    pass


class InvalidPassword(Exception):
    pass


class PasswordSaveFailed(Exception):
    pass


class AdminDeletionForbidden(Exception):
    pass


class LoginThrottled(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


@dataclass(eq=False, frozen=True)
class _Attempt:
    at: float


class _AttemptLimiter:
    def __init__(self, clock: Callable[[], float], limit: int, config: RateLimitConfig):
        self.clock = clock
        self.limit = limit
        self.window_seconds = config.window_seconds
        self.max_clients = config.max_clients
        self.lock = Lock()
        self.clients: dict[str, list[_Attempt]] = {}

    def reserve(self, client: str) -> _Attempt:
        with self.lock:
            now = self.clock()
            if client not in self.clients and len(self.clients) >= self.max_clients:
                self.clients = {key: active for key, attempts in self.clients.items()
                                if (active := [a for a in attempts if now - a.at < self.window_seconds])}
                if len(self.clients) >= self.max_clients:
                    oldest = min(attempts[0].at for attempts in self.clients.values())
                    raise LoginThrottled(max(1, math.ceil(self.window_seconds - (now - oldest))))
            active = [a for a in self.clients.get(client, ()) if now - a.at < self.window_seconds]
            if len(active) >= self.limit:
                raise LoginThrottled(max(1, math.ceil(self.window_seconds - (now - active[0].at))))
            attempt = _Attempt(now)
            self.clients[client] = [*active, attempt]
            return attempt

    def release(self, client: str, attempt: _Attempt) -> None:
        with self.lock:
            active = [a for a in self.clients.get(client, ()) if a is not attempt]
            if active:
                self.clients[client] = active
            else:
                self.clients.pop(client, None)


@dataclass(frozen=True)
class _Session:
    user: User
    expires: float


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, HASH_ITERATIONS)
    return f'pbkdf2_sha256${HASH_ITERATIONS}${salt.hex()}${digest.hex()}'


def _verify_password(password: str, password_hash: str | None) -> bool:
    # Also hash unknown usernames to avoid a cheap account-existence timing shortcut.
    iterations, salt, expected = HASH_ITERATIONS, b'\x00' * 16, b'\x00' * 32
    if password_hash is not None:
        try:
            iterations, salt, expected = unpack_hash(password_hash)
        except (ValueError, AttributeError):
            raise AccountStorageError() from None
    try:
        digest = hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'), salt, iterations)
    except UnicodeError:
        return False
    return secrets.compare_digest(digest, expected) and password_hash is not None


def _validate_new_password(password: str, policy: PasswordConfig) -> None:
    if not policy.min_length <= len(password) <= policy.max_length:
        raise InvalidPassword(f'新密码须为 {policy.min_length}–{policy.max_length} 个字符')
    try:
        password.encode('utf-8')
    except UnicodeError:
        raise InvalidPassword('密码包含无效字符') from None


# 会话表只存令牌摘要，原令牌用于 Cookie。
def _token_digest(token: str | None) -> str | None:
    if not token or not TOKEN_PATTERN.fullmatch(token):
        return None
    return hashlib.sha256(token.encode('ascii')).hexdigest()


class AuthService:
    def __init__(self, credentials_path: Path | None = None, clock: Callable[[], float] = time.monotonic,
                 *, account_store: AccountStore | None = None, config: AuthConfig | None = None,
                 delete_account: Callable[[Account], None] | None = None,
                 login_allowed: Callable[[int], bool] | None = None,
                 restore_user: Callable[[User], None] | None = None):
        self.account_store = account_store if account_store is not None else LocalAccountStore(credentials_path)
        self._delete_account = delete_account
        self._login_allowed = login_allowed
        self._restore_user = restore_user
        self.config = config if config is not None else AuthConfig()
        self.clock = clock
        self._session_lock = Lock()
        self._sessions: dict[str, _Session] = {}
        # A fixed-size set of locks avoids retaining one lock for every supplied username.
        self._account_locks = tuple(Lock() for _ in range(64))
        rate_limit = self.config.rate_limit
        self._login_attempts = _AttemptLimiter(clock, rate_limit.login_attempts, rate_limit)
        self._registrations = _AttemptLimiter(clock, rate_limit.registration_attempts, rate_limit)

    def _account_lock(self, username_key: str):
        return self._account_locks[hash(username_key) % len(self._account_locks)]

    def _verify_current_password(self, user: User, token: str | None, password: str) -> Account:
        # 等待账号锁期间会话可能已失效，拿到锁后再次核对。
        if self.get_user(token) != user:
            raise InvalidSession()
        account = self.account_store.find(user.username.lower())
        if account is None or account.user != user or not _verify_password(password, account.password_hash):
            raise InvalidCredentials()
        return account

    def _prune_sessions(self, now: float) -> None:
        # 会话按创建顺序插入，有效期相同，遇到首个未到期的会话即可停止。
        while self._sessions:
            oldest = next(iter(self._sessions))
            if self._sessions[oldest].expires > now:
                break
            del self._sessions[oldest]

    def _revoke_user_sessions(self, user_id: int) -> None:
        with self._session_lock:
            self._sessions = {key: session for key, session in self._sessions.items() if session.user.id != user_id}

    def revoke_sessions(self, user_id: int, username: str) -> None:
        # 等待已经读到旧账号状态的并发登录完成，连同其新令牌一起撤销。
        with self._account_lock(username.lower()):
            self._revoke_user_sessions(user_id)

    def register(self, username: str, password: str, client: str) -> User:
        if re.fullmatch(USERNAME_PATTERN, username) is None:
            raise ValueError('用户名须为 3–32 位字母、数字或下划线')
        if username.lower() == 'admin':
            raise ReservedUsername()
        _validate_new_password(password, self.config.password)
        attempt = self._registrations.reserve(client)
        try:
            password_hash = hash_password(password)
            with self._account_lock(username.lower()):
                return self.account_store.register(username, password_hash)
        except AccountStorageError:
            self._registrations.release(client, attempt)
            raise

    def login(self, username: str, password: str, client: str, *, previous_token: str | None = None) -> tuple[str, User]:
        username = username.strip()
        username_key = username.lower()
        attempt = self._login_attempts.reserve(client)
        try:
            with self._account_lock(username_key):
                account = self.account_store.find(username_key) if re.fullmatch(USERNAME_PATTERN, username) else None
                valid = _verify_password(password, account.password_hash if account else None)
                if account is None or not valid:
                    raise InvalidCredentials()
                if self._login_allowed is not None and not self._login_allowed(account.user.id):
                    raise AccountDisabled()
                if self._restore_user is not None:
                    self._restore_user(account.user)
                token = secrets.token_urlsafe(32)
                token_hash = hashlib.sha256(token.encode('ascii')).hexdigest()
                previous_digest = _token_digest(previous_token)
                with self._session_lock:
                    now = self.clock()
                    self._prune_sessions(now)
                    # 重新登录成功后撤销浏览器此前的会话，防止旧令牌继续使用。
                    if previous_digest is not None:
                        self._sessions.pop(previous_digest, None)
                    self._sessions[token_hash] = _Session(account.user, now + self.config.session_ttl_seconds)
        except (AccountStorageError, OSError):
            self._login_attempts.release(client, attempt)
            raise AccountStorageError() from None
        self._login_attempts.release(client, attempt)
        return token, account.user

    def change_password(self, user: User, token: str | None, current_password: str, new_password: str, client: str):
        _validate_new_password(new_password, self.config.password)
        username_key = user.username.lower()
        attempt = self._login_attempts.reserve(client)
        try:
            with self._account_lock(username_key):
                account = self._verify_current_password(user, token, current_password)
                if secrets.compare_digest(current_password.encode('utf-8'), new_password.encode('utf-8')):
                    raise InvalidPassword('新密码不能与当前密码相同')
                try:
                    self.account_store.save_password(account, hash_password(new_password))
                except PasswordCommitUnknown:
                    # 密码可能已经写入，先撤销旧会话，要求账号重新登录。
                    self._revoke_user_sessions(user.id)
                    raise
                except (AccountStorageError, OSError):
                    raise PasswordSaveFailed() from None
                self._revoke_user_sessions(user.id)
        except (AccountStorageError, InvalidSession, InvalidPassword, PasswordCommitUnknown, PasswordSaveFailed):
            self._login_attempts.release(client, attempt)
            raise
        self._login_attempts.release(client, attempt)

    def get_user(self, token: str | None) -> User | None:
        digest = _token_digest(token)
        if digest is None:
            return None
        with self._session_lock:
            self._prune_sessions(self.clock())
            session = self._sessions.get(digest)
            return session.user if session is not None else None

    def delete_account(self, user: User, token: str | None, current_password: str, client: str) -> None:
        if user.role != 'user':
            raise AdminDeletionForbidden()
        username_key = user.username.lower()
        attempt = self._login_attempts.reserve(client)
        try:
            with self._account_lock(username_key):
                account = self._verify_current_password(user, token, current_password)
                try:
                    delete = self._delete_account or self.account_store.delete
                    delete(account)
                except AccountDeleteUnknown:
                    self._revoke_user_sessions(user.id)
                    raise
                self._revoke_user_sessions(user.id)
        except (AccountStorageError, InvalidSession, AccountDeleteUnknown, OSError) as error:
            self._login_attempts.release(client, attempt)
            if isinstance(error, OSError):
                raise AccountStorageError() from None
            raise
        self._login_attempts.release(client, attempt)

    def logout(self, token: str | None):
        digest = _token_digest(token)
        if digest is not None:
            with self._session_lock:
                self._sessions.pop(digest, None)

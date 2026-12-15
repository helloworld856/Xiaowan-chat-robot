"""单进程聊天并发调度、每账号多会话缓存与流式协作取消。"""

import asyncio
from collections import OrderedDict, deque
from collections.abc import AsyncIterator, Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, asynccontextmanager
from contextvars import copy_context
from dataclasses import dataclass, field
from functools import partial
from threading import Event, Lock
from time import monotonic, perf_counter
from typing import Any
from uuid import uuid4

from app.accounts.models import User
from app.accounts.preferences import FilePreferencesStore
from app.chat.errors import ChatNotStarted
from app.chat.memory import ConversationMemory, ConversationNotFound
from app.chat.progress import ChatCancelled, chat_cancel_context, check_cancelled
from app.chat.usage import UsageMeter
from app.chat.workflow import DEFAULT_COMPRESSION_TOKENS, run_agent_turn
from app.llm.personal_models import PersonalModelStore
from app.llm.runtime import AdminModelRuntime
from app.logger.account_logging import discard_logs_after, logger


MAX_CACHED_CONVERSATIONS_PER_ACCOUNT = 16


@dataclass
class TurnHandle:
    turn_id: str
    cancel_event: Event
    commit_lock: Lock = field(default_factory=Lock)
    committing: bool = False
    waiter: asyncio.Task | None = None
    running: bool = False

    def try_cancel(self) -> bool:
        with self.commit_lock:
            if self.committing:
                return False
            self.cancel_event.set()
            return True

    def enter_commit(self) -> None:
        with self.commit_lock:
            if self.cancel_event.is_set():
                raise ChatCancelled()
            self.committing = True


@dataclass
class AccountChat:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    waiting: bool = False
    maintenance: bool = False
    runtime: Any = None
    memories: OrderedDict[int, ConversationMemory] = field(default_factory=OrderedDict)
    worker: asyncio.Task | None = None
    cancelling_worker: bool = False
    turns: dict[str, TurnHandle] = field(default_factory=dict)
    last_used: float = 0

    @property
    def busy(self) -> bool:
        return self.maintenance or self.waiting or self.lock.locked() or self.worker is not None or bool(self.turns)

    def remember(self, memory: ConversationMemory) -> None:
        cid = memory.conversation_id
        self.memories.pop(cid, None)
        self.memories[cid] = memory
        while len(self.memories) > MAX_CACHED_CONVERSATIONS_PER_ACCOUNT:
            self.memories.popitem(last=False)


class ChatSessions:
    def __init__(self, connection, *, personal_models: PersonalModelStore | None = None,
                 admin_model: AdminModelRuntime | None = None,
                 preferences: FilePreferencesStore | None = None,
                 usage_store=None,
                 compression_tokens: int = DEFAULT_COMPRESSION_TOKENS,
                 runner: Callable | None = None,
                 max_running=4, max_waiting=8, wait_timeout=2.0,
                 max_cached_accounts: int = 128, idle_timeout: float = 1800):
        if max_running < 1 or max_waiting < 0 or not wait_timeout > 0:
            raise ValueError('invalid chat capacity')
        if max_cached_accounts < 1 or not idle_timeout > 0:
            raise ValueError('invalid account cache limits')
        self._connection = connection
        self._personal_models = personal_models
        self._preferences = preferences
        self._admin_model = admin_model
        self._usage_store = usage_store
        self._started_at = monotonic()
        self._max_running = max_running
        self._compression_tokens = compression_tokens
        self._runner = runner or run_agent_turn
        self._users: OrderedDict[int, AccountChat] = OrderedDict()
        # 取消请求可能先于聊天到达，单独保留有限的轮次 ID，避免占住整份会话记忆。
        self._cancelled: OrderedDict[int, tuple[float, deque[str]]] = OrderedDict()
        self._max_cached_accounts = max_cached_accounts
        self._idle_timeout = idle_timeout
        self._slots = asyncio.BoundedSemaphore(max_running)
        self._executor = ThreadPoolExecutor(max_workers=max_running, thread_name_prefix='xiaowan-chat')
        self._max_waiting = max_waiting
        self._wait_timeout = wait_timeout
        self._waiting = 0
        self._closing = False

    def status(self) -> dict:
        # 在事件循环中取快照，与排队和任务释放使用相同的线程。
        return {
            'uptime_seconds': int(monotonic() - self._started_at),
            'running': sum(entry.worker is not None for entry in self._users.values()),
            'waiting': self._waiting,
            'capacity': self._max_running,
            'queue_capacity': self._max_waiting,
        }

    @staticmethod
    def _reject(status: int, message: str):
        logger.info('chat admission rejected status=%d', status)
        raise ChatNotStarted(status, message)

    def _prune(self) -> None:
        # 仅在事件循环中维护顺序。全部繁忙时允许暂时超出容量，释放后立即回收。
        cutoff = monotonic() - self._idle_timeout
        for user_id, entry in list(self._users.items()):
            if entry.busy:
                continue
            if len(self._users) <= self._max_cached_accounts and entry.last_used > cutoff:
                break
            del self._users[user_id]
        while self._cancelled:
            if next(iter(self._cancelled.values()))[0] > cutoff:
                break
            self._cancelled.popitem(last=False)

    def _release(self, user_id: int, entry: AccountChat, handle: TurnHandle | None) -> None:
        if handle is not None:
            entry.turns.pop(handle.turn_id, None)
        entry.cancelling_worker = False
        entry.worker = None
        self._slots.release()
        entry.lock.release()
        entry.last_used = monotonic()
        self._users.move_to_end(user_id)
        self._prune()

    @asynccontextmanager
    async def maintenance(self, user_id: int):
        if self._closing:
            raise ChatNotStarted(503, '聊天服务正在关闭，请稍后重试')
        entry = self._users.setdefault(user_id, AccountChat())
        if entry.busy:
            raise ChatNotStarted(409, '该账号还有聊天请求正在处理，请稍后重试')
        entry.maintenance = True
        self._prune()
        try:
            yield
        finally:
            # 丢弃缓存的会话记忆，后续请求从数据库重新读取。
            self._users.pop(user_id, None)
            self._cancelled.pop(user_id, None)

    def sync_conversation_title(self, user_id: int, conversation_id: int, title: str) -> None:
        entry = self._users.get(user_id)
        if entry is None:
            return
        memory = entry.memories.get(conversation_id)
        if memory is not None:
            memory.title = title

    def evict_conversation(self, user_id: int, conversation_id: int) -> None:
        entry = self._users.get(user_id)
        if entry is not None:
            entry.memories.pop(conversation_id, None)

    def cancel(self, user_id: int, turn_id: str | None = None) -> bool:
        if self._closing:
            return False
        self._prune()
        if turn_id is not None:
            prior = self._cancelled.pop(user_id, None)
            turns = prior[1] if prior is not None else deque(maxlen=16)
            if turn_id not in turns:
                turns.append(turn_id)
            self._cancelled[user_id] = (monotonic(), turns)
            if len(self._cancelled) > self._max_cached_accounts:
                self._cancelled.popitem(last=False)
        entry = self._users.get(user_id)
        if entry is None:
            return False

        targets = ([entry.turns[turn_id]] if turn_id in entry.turns else []) if turn_id is not None else list(
            entry.turns.values()
        )
        if not targets:
            return False
        cancelled_count = 0
        for handle in targets:
            if not handle.try_cancel():
                continue
            cancelled_count += 1
            if handle.running:
                entry.cancelling_worker = True
            if handle.waiter is not None and not handle.waiter.done():
                handle.waiter.cancel()
        if not cancelled_count:
            return False
        logger.info('chat turn cancel_requested count=%d', cancelled_count)
        return True

    async def _admit(
        self, user: User, *, turn_id: str | None, always_track_handle: bool = False,
    ) -> tuple[AccountChat, TurnHandle | None, float]:
        start = perf_counter()
        user_id = user.id
        if self._closing:
            self._reject(503, '聊天服务正在关闭，请稍后重试')
        self._prune()
        entry = self._users.get(user_id)
        if turn_id and user_id in self._cancelled and turn_id in self._cancelled[user_id][1]:
            raise ChatCancelled()
        if entry is not None and entry.maintenance:
            self._reject(503, '正在清理账号数据，请稍后重试')
        if entry is not None and entry.waiting:
            self._reject(429, '这个账号已有一条消息在等待，请稍后重试')
        queued = self._slots.locked() or (entry is not None and entry.lock.locked())
        if queued and self._waiting >= self._max_waiting:
            self._reject(503, '聊天请求过多，请稍后重试')
        if entry is None:
            entry = self._users[user_id] = AccountChat(last_used=monotonic())

        handle: TurnHandle | None = None
        effective_id = turn_id or (f'auto_{uuid4().hex[:12]}' if always_track_handle else None)
        if effective_id is not None:
            handle = TurnHandle(turn_id=effective_id, cancel_event=Event())
            entry.turns[effective_id] = handle

        wait_budget = max(self._wait_timeout, 15.0) if entry.cancelling_worker else self._wait_timeout
        if queued:
            entry.waiting = True
            self._waiting += 1

        account_acquired = False
        slot_acquired = False

        # 先拿账号锁，再占全局执行位，避免同账号的等待任务占住执行容量。
        async def acquire():
            nonlocal account_acquired, slot_acquired
            await entry.lock.acquire()
            account_acquired = True
            if len(self._users) > self._max_cached_accounts:
                self._prune()
            await self._slots.acquire()
            slot_acquired = True

        try:
            if queued:
                deadline = start + wait_budget
                attempt = asyncio.create_task(acquire())
                if handle is not None:
                    handle.waiter = attempt
                try:
                    await asyncio.wait((attempt,), timeout=max(0, deadline - perf_counter()))
                finally:
                    if handle is not None:
                        handle.waiter = None
                    if not attempt.done():
                        attempt.cancel()
                        await asyncio.gather(attempt, return_exceptions=True)
                if handle is not None and handle.cancel_event.is_set():
                    raise ChatCancelled()
                if attempt.cancelled() or perf_counter() >= deadline:
                    raise asyncio.TimeoutError
                attempt.result()
            else:
                await acquire()
                if handle is not None and handle.cancel_event.is_set():
                    raise ChatCancelled()
        except BaseException as error:
            if handle is not None:
                entry.turns.pop(handle.turn_id, None)
            if slot_acquired:
                self._slots.release()
            if account_acquired:
                entry.lock.release()
            if isinstance(error, asyncio.TimeoutError):
                self._reject(503, '等待处理超时，请稍后重试')
            raise
        finally:
            if queued:
                entry.waiting = False
                self._waiting -= 1
                self._prune()

        if self._closing:
            if handle is not None:
                entry.turns.pop(handle.turn_id, None)
            self._slots.release()
            entry.lock.release()
            self._reject(503, '聊天服务正在关闭，请稍后重试')

        entry.cancelling_worker = False
        if handle is not None:
            handle.running = True
        logger.info('chat queue_ms=%.1f', (perf_counter() - start) * 1000)
        return entry, handle, start

    async def send(
        self,
        user: User,
        text: str,
        *,
        conversation_id: int | None = None,
        turn_id: str | None = None,
        on_event: Callable[[str, dict], None] | None = None,
    ):
        entry, handle, start = await self._admit(user, turn_id=turn_id)
        work = asyncio.create_task(self._execute(
            entry, user, text,
            conversation_id=conversation_id,
            on_event=on_event,
            handle=handle,
        ))
        entry.worker = work
        work.add_done_callback(self._consume_error)
        # HTTP 请求断开后，后台任务仍持有账号锁和执行位，直到本轮处理或取消收尾结束。
        result = await asyncio.shield(work)
        logger.info('chat response_ready_ms=%.1f', (perf_counter() - start) * 1000)
        return result

    async def begin_stream(
        self,
        user: User,
        text: str,
        *,
        conversation_id: int | None = None,
        turn_id: str | None = None,
    ) -> AsyncIterator[tuple[str, dict]]:
        entry, handle, start = await self._admit(user, turn_id=turn_id, always_track_handle=True)
        assert handle is not None
        loop = asyncio.get_running_loop()
        ready = loop.create_future()
        queue: asyncio.Queue[tuple[str, dict] | None] = asyncio.Queue()

        def emit(event: str, payload: dict) -> None:
            if not handle.cancel_event.is_set():
                loop.call_soon_threadsafe(queue.put_nowait, (event, payload))

        work = asyncio.create_task(self._execute_stream(
            entry, user, text,
            conversation_id=conversation_id,
            ready=ready,
            handle=handle,
            queue=queue,
            emit=emit,
            start=start,
        ))
        entry.worker = work
        work.add_done_callback(self._consume_error)
        # 预加载完成后才能返回 SSE。请求断开只触发协作取消，线程退出前仍持有账号锁和执行位。
        try:
            await ready
        except asyncio.CancelledError:
            if not work.done() and handle.try_cancel():
                entry.cancelling_worker = True
            raise

        public_turn_id = turn_id or handle.turn_id

        async def iterate() -> AsyncIterator[tuple[str, dict]]:
            try:
                yield ('start', {'conversation_id': conversation_id, 'turn_id': public_turn_id})
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    yield item
            finally:
                if not work.done() and handle.try_cancel():
                    entry.cancelling_worker = True

        return iterate()

    async def drain(self):
        """Finish admitted work before its database connections are closed."""
        self._closing = True
        workers = [entry.worker for entry in self._users.values() if entry.worker is not None]
        await asyncio.gather(*(asyncio.shield(worker) for worker in workers), return_exceptions=True)
        self._executor.shutdown()
        self._users.clear()
        self._cancelled.clear()

    @staticmethod
    def _consume_error(task: asyncio.Task):
        if not task.cancelled():
            task.exception()

    async def _execute(
        self,
        entry: AccountChat,
        user: User,
        text: str,
        *,
        conversation_id: int | None = None,
        on_event: Callable[[str, dict], None] | None = None,
        handle: TurnHandle | None = None,
    ):
        cancel_event = handle.cancel_event if handle is not None else None
        try:
            loop = asyncio.get_running_loop()
            if conversation_id is None and on_event is None:
                runner = partial(self._run, entry, user, text)
            else:
                runner = partial(self._run, entry, user, text, conversation_id=conversation_id, emit=on_event)
            # 模型调用在线程池执行，复制上下文让线程日志和取消信号都归属当前账号与轮次。
            with chat_cancel_context(cancel_event):
                if cancel_event is not None:
                    with discard_logs_after(cancel_event):
                        return await loop.run_in_executor(self._executor, copy_context().run, runner)
                return await loop.run_in_executor(self._executor, copy_context().run, runner)
        finally:
            self._release(user.id, entry, handle)

    async def _execute_stream(
        self,
        entry: AccountChat,
        user: User,
        text: str,
        *,
        conversation_id: int | None,
        ready: asyncio.Future,
        handle: TurnHandle,
        queue: asyncio.Queue[tuple[str, dict] | None],
        emit: Callable[[str, dict], None],
        start: float,
    ) -> None:
        cancel_event = handle.cancel_event
        loop = asyncio.get_running_loop()

        def mark_ready():
            if not ready.done():
                ready.set_result(None)

        try:
            runner = partial(
                self._run, entry, user, text,
                conversation_id=conversation_id, emit=emit,
                on_ready=partial(loop.call_soon_threadsafe, mark_ready),
                before_commit=handle.enter_commit,
            )
            with chat_cancel_context(cancel_event), discard_logs_after(cancel_event):
                result = await loop.run_in_executor(self._executor, copy_context().run, runner)
            if cancel_event.is_set() and not handle.committing:
                queue.put_nowait(('cancelled', {}))
                return
            logger.info('chat response_ready_ms=%.1f', (perf_counter() - start) * 1000)
            queue.put_nowait((
                'done',
                {
                    'saved': result['saved'],
                    'conversation': result['conversation'],
                    'turn': result['turn'],
                },
            ))
        except Exception as error:
            if not ready.done():
                ready.set_exception(ChatCancelled() if cancel_event.is_set() else error)
            elif isinstance(error, ChatCancelled) or cancel_event.is_set():
                queue.put_nowait(('cancelled', {}))
            elif isinstance(error, ChatNotStarted):
                queue.put_nowait(('error', {'message': str(error)}))
            else:
                logger.error('chat stream failed: %s', type(error).__name__)
                queue.put_nowait(('error', {'message': 'AI 处理失败，请稍后重试'}))
        finally:
            if not ready.done():
                ready.cancel()
            queue.put_nowait(None)
            self._release(user.id, entry, handle)

    def _snapshot_agents(self, on_select=None):
        snapshot = self._admin_model.snapshot() if self._admin_model is not None else None
        if snapshot is None:
            raise ChatNotStarted(503, '聊天模型尚未就绪，请稍后重试')
        if on_select is not None:
            on_select(snapshot[0])
        return snapshot[1]

    def _agents_for(self, user: User, scope: ExitStack, meter: UsageMeter | None = None):
        options = {'on_select': meter.select} if meter is not None else {}
        if user.role == 'admin':
            return self._snapshot_agents(**options)
        try:
            agents = self._personal_models.agents_for(user.id, scope=scope, **options) if self._personal_models else None
        except ValueError:
            agents = None
        except Exception as error:
            logger.warning('personal model unavailable: %s', type(error).__name__)
            raise ChatNotStarted(503, '个人模型暂时无法加载，请稍后重试') from None
        if agents is None:
            raise ChatNotStarted(403, '请先在设置中配置个人模型和 API Key')
        return agents

    def _get_or_load_memory(self, entry: AccountChat, user_id: int, conversation_id: int) -> ConversationMemory:
        memory = entry.memories.get(conversation_id)
        try:
            if memory is None:
                start = perf_counter()
                memory = ConversationMemory(user_id, conversation_id, self._connection)
                logger.info('chat memory_load_ms=%.1f', (perf_counter() - start) * 1000)
            else:
                memory.refresh_if_needed()
        except ConversationNotFound:
            entry.memories.pop(conversation_id, None)
            raise ChatNotStarted(404, '会话不存在或已删除') from None
        entry.remember(memory)
        return memory

    def _run_with_agents(
        self,
        entry: AccountChat,
        user: User,
        text: str,
        *,
        agents,
        memory: ConversationMemory | None,
        meter: UsageMeter | None = None,
        emit: Callable[[str, dict], None] | None = None,
        before_commit: Callable[[], None] | None = None,
    ) -> dict:
        # 在当前账号的工作线程读取，改动下轮生效，避免不同账号共享模型时串用偏好。
        emotion_mode = 'off'
        if self._preferences is not None:
            try:
                emotion_mode = self._preferences.get(user.id).emotion_mode
            except Exception as error:
                logger.warning('emotion preference unavailable: %s', type(error).__name__)
        try:
            result = self._runner(
                text,
                memory,
                agents,
                connection=self._connection,
                user_id=user.id,
                emit=emit,
                before_commit=before_commit,
                compression_tokens=self._compression_tokens,
                **({'emotion_mode': emotion_mode} if emotion_mode != 'off' else {}),
                **({'meter': meter} if meter is not None else {}),
            )
        except ConversationNotFound:
            if memory is not None:
                entry.memories.pop(memory.conversation_id, None)
            raise ChatNotStarted(404, '会话不存在或已删除') from None

        saved_memory = result.get('memory')
        if result.get('saved') and isinstance(saved_memory, ConversationMemory):
            entry.remember(saved_memory)
        return result

    def _run(
        self,
        entry: AccountChat,
        user: User,
        text: str,
        *,
        conversation_id: int | None = None,
        emit: Callable[[str, dict], None] | None = None,
        on_ready: Callable[[], None] | None = None,
        before_commit: Callable[[], None] | None = None,
    ):
        if conversation_id is not None and conversation_id < 1:
            raise ChatNotStarted(404, '会话不存在或已删除')
        check_cancelled()
        with ExitStack() as scope:
            meter = UsageMeter(self._usage_store, user.id) if self._usage_store is not None else None
            if meter is not None:
                meter.check_access()
            agents = self._agents_for(user, scope, meter)
            check_cancelled()
            memory = (
                self._get_or_load_memory(entry, user.id, conversation_id)
                if conversation_id is not None
                else None
            )
            check_cancelled()
            if on_ready is not None:
                on_ready()
            return self._run_with_agents(
                entry, user, text, agents=agents, memory=memory, meter=meter, emit=emit, before_commit=before_commit,
            )

"""本地音乐库搜索、点播、歌单构建与播放器控制工具。"""
from collections.abc import Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
import json
import random
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.logger.account_logging import log_event, logger
from app.tools.access import require_enabled
from .client import (
    LocalTrackRecord,
    TRACK_ID_PATTERN,
    get_music_dir,
    get_music_index,
    is_valid_track_id,
)


DEFAULT_SEARCH_LIMIT = 6
MAX_SEARCH_RESULTS = 20
DEFAULT_PLAYLIST_LIMIT = 10
MAX_PLAYLIST_TRACKS = 20
PLAYER_ACTION_LABELS = {
    'pause': '已暂停播放',
    'resume': '已继续播放',
    'next': '已切换到下一首',
    'prev': '已切换到上一首',
    'stop': '已停止播放',
}
_NEXT_TERMS = ('下一首', '换一首', '换首歌', '换一首歌', '再换一首', '切歌', '换曲', 'next')
_PREV_TERMS = ('上一首', 'prev')
_GENERIC_TERMS = frozenset((
    '随机', '随机播放', '随机歌曲', '随机音乐', '随机一首',
    '随便', '随便放', '随便来一首', '随便一首', '随便播',
    '来一首', '来首歌', '来首音乐', '放首歌', '放一首歌', '播首歌',
    '听歌', '音乐', '歌曲', '全部', '所有', '列表', '曲库', '本地音乐', '本地曲库',
    *_NEXT_TERMS, *_PREV_TERMS, '再来一首', '另一首', '别的歌', '其他歌', '其他歌曲',
    'random', 'shuffle', 'music', 'song', 'songs', 'all', 'list', 'any',
))


def is_random_play(args: dict) -> bool:
    query = args.get('query', '')
    return (
        not args.get('append') and not args.get('track_id')
        and isinstance(query, str) and (not query.strip() or query.strip().lower() in _GENERIC_TERMS)
    )


@dataclass(frozen=True)
class MusicTurnContext:
    """当前会话已播放曲目轨迹（按时间升序，末项为最近播放）及是否存在多曲目歌单。"""
    recent_track_ids: tuple[str, ...] = ()
    has_active_playlist: bool = False
    current_track_id: str | None = None


class MusicPlayerState(BaseModel):
    """聊天请求发出时的浏览器播放状态，不包含路径或整份歌单。"""
    model_config = ConfigDict(strict=True, extra='forbid', frozen=True)

    queue_size: int = Field(ge=0)
    current_track_id: str | None = Field(pattern=TRACK_ID_PATTERN.pattern)

    @model_validator(mode='after')
    def validate_current_track(self):
        if (self.queue_size == 0) != (self.current_track_id is None):
            raise ValueError('当前曲目与队列长度不符')
        return self


_MUSIC_PLAYER_STATE: ContextVar[MusicPlayerState | None] = ContextVar(
    'xiaowan_music_player_state', default=None,
)


@contextmanager
def bind_music_player_state(state: MusicPlayerState | None):
    token = _MUSIC_PLAYER_STATE.set(state)
    try:
        yield
    finally:
        _MUSIC_PLAYER_STATE.reset(token)


_MUSIC_TURN_CONTEXT: ContextVar[MusicTurnContext | None] = ContextVar(
    'xiaowan_music_turn_context',
    default=None,
)


def _record_played_id(recent_ids: tuple[str, ...], track_id: str | None) -> tuple[str, ...]:
    if not track_id:
        return recent_ids
    return tuple(tid for tid in recent_ids if tid != track_id) + (track_id,)


def parse_music_payload(raw_output: str) -> dict | None:
    if not raw_output or '"_xiaowan_music"' not in raw_output:
        return None
    try:
        parsed = json.loads(raw_output)
    except ValueError:
        return None
    if not isinstance(parsed, dict) or parsed.get('_xiaowan_music') is not True:
        return None
    if parsed.get('kind') not in ('search', 'play', 'playlist', 'control'):
        return None
    return parsed


def apply_music_output(context: MusicTurnContext, payload: dict) -> MusicTurnContext:
    """按播放器规则应用本轮指令。暂停和停止都保留队列。"""
    kind = payload.get('kind')
    if kind not in ('play', 'playlist'):
        return context
    command = payload.get('player_command')
    command = command if isinstance(command, dict) else {}
    tracks = command.get('tracks') or payload.get('tracks')
    if kind == 'play' and isinstance(command.get('track'), dict):
        tracks = [command['track']]
    if not isinstance(tracks, list):
        return context
    ids = [t['id'] for t in tracks if isinstance(t, dict) and is_valid_track_id(t.get('id'))]
    if not ids:
        return context
    if command.get('action') == 'enqueue' and context.current_track_id:
        return replace(
            context, has_active_playlist=context.has_active_playlist or ids[0] != context.current_track_id,
        )
    recent = context.recent_track_ids
    if command.get('autoplay', True) is not False:
        recent = _record_played_id(recent, ids[0])
    return MusicTurnContext(recent, len(set(ids)) > 1, ids[0])


def extract_music_turn_context(raw_outputs: Iterable[str]) -> MusicTurnContext:
    context = MusicTurnContext()
    for raw in raw_outputs:
        payload = parse_music_payload(raw)
        if payload is not None:
            context = apply_music_output(context, payload)
    # 用户也可点击历史卡片或在另一个会话切歌，因此当前队列以本次请求为准。
    state = _MUSIC_PLAYER_STATE.get()
    if state is None:
        return context
    return MusicTurnContext(
        recent_track_ids=_record_played_id(context.recent_track_ids, state.current_track_id),
        has_active_playlist=state.queue_size > 1,
        current_track_id=state.current_track_id,
    )


@contextmanager
def bind_music_turn_context(context: MusicTurnContext | None):
    token = _MUSIC_TURN_CONTEXT.set(context)
    try:
        yield
    finally:
        _MUSIC_TURN_CONTEXT.reset(token)


def _pick_random_track(
    all_tracks: tuple[LocalTrackRecord, ...],
    recent_track_ids: tuple[str, ...],
) -> LocalTrackRecord:
    if len(all_tracks) <= 1 or not recent_track_ids:
        return random.choice(all_tracks)

    played_set = set(recent_track_ids)
    unplayed = [track for track in all_tracks if track.id not in played_set]
    if unplayed:
        return random.choice(unplayed)

    # 全部曲目都已播过一轮时，优先避开最近刚播过的 1~2 首，杜绝“换一首还是同一首”。
    avoid_count = 2 if len(all_tracks) > 2 and len(recent_track_ids) >= 2 else 1
    avoid_ids = set(recent_track_ids[-avoid_count:])
    candidates = [track for track in all_tracks if track.id not in avoid_ids]
    return random.choice(candidates or all_tracks)


def _empty_library_hint() -> str:
    folder = get_music_dir()
    return (
        f'本地音乐文件夹暂无可播放音频。请将 .mp3 / .flac / .wav / .m4a / .ogg 等音频文件放入 '
        f'「{folder}」目录（支持按歌手建子文件夹，也支持“歌手 - 歌名.mp3”命名），放好后直接点播即可，无需重启。'
    )


def _music_payload(kind: str, *, message: str, tracks: list[dict] | None = None,
                   total: int | None = None, playlist_title: str = '',
                   player_command: dict | None = None) -> str:
    data: dict = {
        '_xiaowan_music': True,
        'kind': kind,
        'message': message,
    }
    if tracks is not None:
        data['tracks'] = tracks
    if total is not None:
        data['total'] = total
    if playlist_title:
        data['playlist_title'] = playlist_title
    if player_command is not None:
        data['player_command'] = player_command
    return json.dumps(data, ensure_ascii=False)


def search_music(query: str = '', limit: int = DEFAULT_SEARCH_LIMIT, offset: int = 0) -> str:
    logger.info('调用本地音乐搜索工具...')
    keyword = query.strip()
    if len(keyword) > 100:
        log_event('tool_failure', tool='search_music', reason='invalid_query')
        return '搜索关键词过长，请控制在 100 个字符以内。'
    if limit < 1 or limit > MAX_SEARCH_RESULTS:
        log_event('tool_failure', tool='search_music', reason='invalid_limit')
        return f'返回数量须在 1 到 {MAX_SEARCH_RESULTS} 之间。'
    if offset < 0:
        offset = 0

    index = get_music_index()
    all_tracks = index.records
    if not all_tracks:
        return _empty_library_hint()

    list_all = not keyword or keyword.lower() in _GENERIC_TERMS
    matches = all_tracks if list_all else index.matching_tracks(keyword)
    total = len(matches)
    records = matches[offset:offset + limit]
    if not records:
        if offset > 0 and total > 0:
            return f'已经到底了（共 {total} 首曲目）。'
        return f'本地音乐库中未找到与「{keyword}」匹配的曲目（当前曲库共 {len(all_tracks)} 首，可说“看看本地有哪些歌”列出部分曲目）。'

    tracks = [record.public_dict() for record in records]
    logger.info('本地音乐搜索成功，返回 %d / %d 首曲目', len(tracks), total)
    msg = (
        f'本地音乐库共有 {total} 首曲目，当前展示 {len(tracks)} 首'
        if list_all
        else f'在本地音乐库中找到 {total} 首与「{keyword}」相关的歌曲，当前展示 {len(tracks)} 首'
    )
    return _music_payload('search', message=msg, tracks=tracks, total=total)


def play_music(query: str = '', track_id: str = '', append: bool = False) -> str:
    logger.info('调用本地音乐点播工具...')
    cleaned_id = track_id.strip()
    cleaned_query = query.strip()
    if cleaned_id and not is_valid_track_id(cleaned_id):
        log_event('tool_failure', tool='play_music', reason='invalid_track_id')
        return '曲目编号格式无效。'
    if len(cleaned_query) > 100:
        log_event('tool_failure', tool='play_music', reason='invalid_query')
        return '搜索关键词过长，请控制在 100 个字符以内。'

    ctx = _MUSIC_TURN_CONTEXT.get()
    recent_ids = ctx.recent_track_ids if ctx is not None else ()
    if ctx and ctx.has_active_playlist and not cleaned_id and not append:
        if cleaned_query.lower() in _NEXT_TERMS:
            require_enabled('control_player')
            return control_player('next')
        if cleaned_query.lower() in _PREV_TERMS:
            require_enabled('control_player')
            return control_player('prev')

    index = get_music_index()
    all_tracks = index.records
    if cleaned_id:
        record = index.lookup(cleaned_id)
    elif not all_tracks:
        return _empty_library_hint()
    elif cleaned_query and cleaned_query.lower() not in _GENERIC_TERMS:
        matches = index.matching_tracks(cleaned_query)
        record = index.lookup(matches[0].id) if matches else None
    else:
        if len(all_tracks) == 1 and all_tracks[0].id in recent_ids and not append:
            only = all_tracks[0]
            return f'本地音乐库目前只有 1 首歌曲（《{only.title}》- {only.artist}），暂无其他歌曲可切换。'
        record = index.lookup(_pick_random_track(all_tracks, recent_ids).id)

    if record is None:
        target = cleaned_id or cleaned_query or '所选曲目'
        return f'本地音乐库中未找到可播放的「{target}」，请重新选曲。'

    track = record.public_dict()
    action = 'enqueue' if append else 'play_track'
    verb = '已加入队列' if append else '正在播放'
    logger.info('本地音乐点播成功：%s - %s', record.artist, record.title)
    return _music_payload(
        'play',
        message=f'{verb}：《{record.title}》- {record.artist}（前端音乐卡片已自动展示封面与播放器，回复简短一句即可，不要插入图片或链接）',
        tracks=[track],
        player_command={'action': action, 'track': track},
    )


def create_playlist(title: str, queries: list[str] | None = None, autoplay: bool = True) -> str:
    logger.info('调用本地歌单创建工具...')
    cleaned_title = title.strip()[:60] or '本地音乐歌单'
    index = get_music_index()
    all_tracks = index.records
    if not all_tracks:
        return _empty_library_hint()

    cleaned_queries = [
        q.strip() for q in (queries or [])
        if isinstance(q, str) and q.strip() and q.strip().lower() not in _GENERIC_TERMS
    ][:MAX_PLAYLIST_TRACKS]

    collected = []
    seen_ids: set[str] = set()
    if cleaned_queries:
        for item_query in cleaned_queries:
            if len(item_query) > 100:
                continue
            for record in index.matching_tracks(item_query)[:3]:
                if record.id not in seen_ids:
                    seen_ids.add(record.id)
                    collected.append(record.public_dict())
                    break
    else:
        sample = list(all_tracks[:DEFAULT_PLAYLIST_LIMIT])
        collected = [record.public_dict() for record in sample]

    if not collected:
        return f'本地音乐库中未找到与所选关键词匹配的曲目，无法创建歌单「{cleaned_title}」。'

    logger.info('本地歌单「%s」创建成功，共 %d 首曲目', cleaned_title, len(collected))
    return _music_payload(
        'playlist',
        message=f'已从本地曲库生成歌单「{cleaned_title}」，共 {len(collected)} 首（前端卡片已展示封面与播放按钮，回复简短说明即可，不要插入图片或链接）',
        tracks=collected,
        playlist_title=cleaned_title,
        player_command={
            'action': 'load_playlist',
            'title': cleaned_title,
            'tracks': collected,
            'autoplay': bool(autoplay),
        },
    )


def control_player(
    action: Literal['pause', 'resume', 'next', 'prev', 'stop'],
) -> str:
    logger.info('调用播放器控制工具 action=%s', action)
    label = PLAYER_ACTION_LABELS.get(action)
    if label is None:
        log_event('tool_failure', tool='control_player', reason='invalid_action')
        return '不支持的播放器控制动作。'
    ctx = _MUSIC_TURN_CONTEXT.get()
    if ctx is not None and action in ('next', 'prev') and not ctx.has_active_playlist:
        require_enabled('play_music')
        return play_music(query='')
    return _music_payload(
        'control',
        message=label,
        player_command={'action': action},
    )

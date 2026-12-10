"""本地音乐库搜索、点播、歌单构建与播放器控制工具。"""
from collections.abc import Iterable
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json
import random
from typing import Literal

from app.logger.account_logging import log_event, logger
from .client import (
    LocalTrackRecord,
    count_matching_tracks,
    get_music_dir,
    is_valid_track_id,
    lookup_track,
    scan_local_tracks,
    search_tracks,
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
_GENERIC_TERMS = frozenset((
    '随机', '随机播放', '随机歌曲', '随机音乐', '随机一首',
    '随便', '随便放', '随便来一首', '随便一首', '随便播',
    '来一首', '来首歌', '来首音乐', '放首歌', '放一首歌', '播首歌',
    '听歌', '音乐', '歌曲', '全部', '所有', '列表', '曲库', '本地音乐', '本地曲库',
    '换一首', '换首歌', '换一首歌', '再换一首', '再来一首', '下一首', '上一首',
    '切歌', '另一首', '别的歌', '其他歌', '其他歌曲', '换曲',
    'random', 'shuffle', 'music', 'song', 'songs', 'all', 'list', 'any', 'next',
))


@dataclass(frozen=True)
class MusicTurnContext:
    """当前会话已播放曲目轨迹（按时间升序，末项为最近播放）及是否存在多曲目歌单。"""
    recent_track_ids: tuple[str, ...] = ()
    has_active_playlist: bool = False


_MUSIC_TURN_CONTEXT: ContextVar[MusicTurnContext | None] = ContextVar(
    'xiaowan_music_turn_context',
    default=None,
)


def _record_played_id(recent_ids: list[str], track_id: str) -> None:
    if not is_valid_track_id(track_id):
        return
    if track_id in recent_ids:
        recent_ids.remove(track_id)
    recent_ids.append(track_id)


def extract_music_turn_context(raw_outputs: Iterable[str]) -> MusicTurnContext:
    recent_ids: list[str] = []
    playlist_active = False
    for raw in raw_outputs:
        if not raw or '"_xiaowan_music"' not in raw:
            continue
        try:
            parsed = json.loads(raw)
        except ValueError:
            continue
        if not isinstance(parsed, dict) or parsed.get('_xiaowan_music') is not True:
            continue

        kind = parsed.get('kind')
        cmd = parsed.get('player_command')
        cmd_dict = cmd if isinstance(cmd, dict) else {}
        action = cmd_dict.get('action')

        if kind == 'play':
            track = cmd_dict.get('track')
            if not isinstance(track, dict):
                tracks = parsed.get('tracks')
                track = tracks[0] if isinstance(tracks, list) and tracks and isinstance(tracks[0], dict) else None
            track_id = str(track.get('id', '')).strip() if isinstance(track, dict) else ''
            if is_valid_track_id(track_id):
                if action != 'enqueue':
                    _record_played_id(recent_ids, track_id)
                    playlist_active = False
                elif not recent_ids:
                    _record_played_id(recent_ids, track_id)
        elif kind == 'playlist':
            raw_tracks = cmd_dict.get('tracks')
            if not isinstance(raw_tracks, list):
                raw_tracks = parsed.get('tracks')
            valid_ids: list[str] = []
            if isinstance(raw_tracks, list):
                for item in raw_tracks:
                    tid = str(item.get('id', '')).strip() if isinstance(item, dict) else ''
                    if is_valid_track_id(tid) and tid not in valid_ids:
                        valid_ids.append(tid)
            if valid_ids:
                playlist_active = len(valid_ids) > 1
                if cmd_dict.get('autoplay', True) is not False:
                    _record_played_id(recent_ids, valid_ids[0])
        elif kind == 'control' and action == 'stop':
            playlist_active = False

    return MusicTurnContext(
        recent_track_ids=tuple(recent_ids),
        has_active_playlist=playlist_active,
    )


@contextmanager
def bind_music_turn_context(context: MusicTurnContext):
    token = _MUSIC_TURN_CONTEXT.set(context)
    try:
        yield
    finally:
        _MUSIC_TURN_CONTEXT.reset(token)


def _pick_random_track(
    all_tracks: list[LocalTrackRecord],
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

    all_tracks = scan_local_tracks()
    if not all_tracks:
        return _empty_library_hint()

    list_all = not keyword or keyword.lower() in _GENERIC_TERMS
    total = len(all_tracks) if list_all else count_matching_tracks(keyword)
    records = all_tracks[offset:offset + limit] if list_all else search_tracks(keyword, limit=limit, offset=offset)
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

    all_tracks = scan_local_tracks()
    if not all_tracks:
        return _empty_library_hint()

    ctx = _MUSIC_TURN_CONTEXT.get()
    recent_ids = ctx.recent_track_ids if ctx is not None else ()

    record = lookup_track(cleaned_id) if cleaned_id else None
    if record is None:
        is_random = not cleaned_query or cleaned_query.lower() in _GENERIC_TERMS
        if is_random:
            if len(all_tracks) == 1 and all_tracks[0].id in recent_ids and not append:
                only = all_tracks[0]
                return f'本地音乐库目前只有 1 首歌曲（《{only.title}》- {only.artist}），暂无其他歌曲可切换。'
            record = _pick_random_track(all_tracks, recent_ids)
        else:
            matches = search_tracks(cleaned_query, limit=1)
            record = matches[0] if matches else None

    if record is None:
        return f'本地音乐库中未找到「{cleaned_query or cleaned_id}」（当前曲库共 {len(all_tracks)} 首）。'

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
    all_tracks = scan_local_tracks()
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
            for record in search_tracks(item_query, limit=3):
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
        return play_music(query='')
    return _music_payload(
        'control',
        message=label,
        player_command={'action': action},
    )

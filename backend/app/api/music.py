"""本地音乐流、曲库搜索与个人歌单。"""
from collections.abc import Iterable
from contextlib import contextmanager
import re
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, TypeAdapter, field_validator
from starlette.concurrency import run_in_threadpool

from app.accounts.paths import UserDataPaths
from app.tools.music_tool.artwork import extract_track_artwork
from app.tools.music_tool.client import TRACK_ID_PATTERN, get_music_index, is_valid_track_id, lookup_track
from app.utils.files import read_text, replace_json


router = APIRouter(prefix='/music', tags=['music'])

RANGE_PATTERN = re.compile(r'^bytes=(\d*)-(\d*)$')
CHUNK_SIZE = 65536


class PlaylistInput(BaseModel):
    model_config = ConfigDict(strict=True, extra='forbid')
    title: Annotated[str, StringConstraints(
        strip_whitespace=True, min_length=1, max_length=60, pattern=r'^[^\x00-\x1f]+$',
    )]
    track_ids: list[Annotated[str, Field(pattern=TRACK_ID_PATTERN.pattern)]] = Field(
        default_factory=list, max_length=500,
    )

    @field_validator('track_ids')
    @classmethod
    def distinct_ids(cls, value: list[str]) -> list[str]:
        return list(dict.fromkeys(value))


class PlaylistEdit(PlaylistInput):
    revision: int = Field(ge=1)


class Playlist(PlaylistEdit):
    id: str = Field(pattern=r'^[0-9a-f]{32}$')


_playlists = TypeAdapter(list[Playlist])


@contextmanager
def _playlist_file(request: Request, *, write: bool = False):
    paths: UserDataPaths | None = request.app.state.user_data_paths
    if paths is None:
        raise HTTPException(503, '个人歌单存储暂不可用')
    user_id = request.state.user.id
    try:
        with paths.lock(user_id):
            path = paths.ensure_directory(user_id) / 'playlists.json'
            try:
                items = _playlists.validate_json(read_text(path))
            except FileNotFoundError:
                items = []
            yield items
            if write:
                replace_json(path, [item.model_dump() for item in items])
    except (OSError, ValueError):
        # 遇到损坏的文件保留原件，避免用空列表覆盖。
        raise HTTPException(500, '无法读写个人歌单，请检查文件权限和格式') from None


def _find_playlist(items: list[Playlist], playlist_id: str, revision: int) -> int:
    for position, item in enumerate(items):
        if item.id == playlist_id:
            if item.revision != revision:
                raise HTTPException(409, '歌单已在其他页面更改，请重新打开后再试')
            return position
    raise HTTPException(404, '歌单不存在或已删除')


def _public_playlist(item: Playlist, tracks: dict) -> dict:
    return {**item.model_dump(), 'tracks': [tracks[key] for key in item.track_ids if key in tracks]}


def _available_tracks(ids: Iterable[str]) -> dict[str, dict]:
    # 只传公开元数据。保留原有失效编号和位置，原文件放回后可恢复。
    index = get_music_index()
    return {key: track.public_dict() for key in dict.fromkeys(ids) if (track := index.lookup(key))}


@router.get('/tracks')
def search_library(query: str = Query('', max_length=100), offset: int = Query(0, ge=0),
                   limit: int = Query(30, ge=1, le=100)):
    index = get_music_index()
    matches = index.matching_tracks(query)
    return {
        'tracks': [record.public_dict() for record in matches[offset:offset + limit] if index.lookup(record.id)],
        'total': len(matches),
    }


@router.get('/playlists')
def list_playlists(request: Request):
    with _playlist_file(request) as items:
        if not items:
            return {'playlists': []}
    tracks = _available_tracks(key for item in items for key in item.track_ids)
    return {'playlists': [_public_playlist(item, tracks) for item in items]}


@router.post('/playlists', status_code=201)
def create_playlist(request: Request, body: PlaylistInput):
    tracks = _available_tracks(body.track_ids)
    if len(tracks) != len(body.track_ids):
        raise HTTPException(400, '部分曲目已失效，请移除后再保存')
    item = Playlist(id=uuid4().hex, revision=1, **body.model_dump())
    with _playlist_file(request, write=True) as items:
        if len(items) >= 100:
            raise HTTPException(400, '每个账号最多可创建 100 张歌单')
        items.insert(0, item)
    return {'playlist': _public_playlist(item, tracks)}


@router.put('/playlists/{playlist_id}')
def update_playlist(request: Request, playlist_id: str, body: PlaylistEdit):
    tracks = _available_tracks(body.track_ids)
    with _playlist_file(request, write=True) as items:
        position = _find_playlist(items, playlist_id, body.revision)
        if set(body.track_ids).difference(tracks, items[position].track_ids):
            raise HTTPException(400, '不能添加已失效的曲目，请移除后再保存')
        item = Playlist(id=playlist_id, revision=body.revision + 1, title=body.title, track_ids=body.track_ids)
        items[position] = item
    return {'playlist': _public_playlist(item, tracks)}


@router.delete('/playlists/{playlist_id}')
def delete_playlist(request: Request, playlist_id: str, revision: int = Query(ge=1)):
    with _playlist_file(request, write=True) as items:
        del items[_find_playlist(items, playlist_id, revision)]
    return {'ok': True}


def _parse_range(header: str, file_size: int) -> tuple[int, int] | None:
    match = RANGE_PATTERN.fullmatch(header.strip())
    if not match:
        return None
    raw_start, raw_end = match.group(1), match.group(2)
    if not raw_start and not raw_end:
        return None
    if not raw_start:
        suffix = int(raw_end)
        if suffix <= 0:
            raise HTTPException(status_code=416, detail='请求的音频范围无效')
        start = max(file_size - suffix, 0)
        end = file_size - 1
    else:
        start = int(raw_start)
        end = int(raw_end) if raw_end else file_size - 1
    if start >= file_size or start > end:
        raise HTTPException(status_code=416, detail='请求的音频范围无效')
    return start, min(end, file_size - 1)


def _iter_file_range(path, start: int, end: int):
    remaining = end - start + 1
    with path.open('rb') as handle:
        handle.seek(start)
        while remaining > 0:
            chunk = handle.read(min(CHUNK_SIZE, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            yield chunk


@router.get('/stream/{track_id}')
async def stream_music(track_id: str, request: Request):
    if not is_valid_track_id(track_id):
        raise HTTPException(status_code=400, detail='曲目编号无效')
    record = await run_in_threadpool(lookup_track, track_id)
    if record is None:
        raise HTTPException(status_code=404, detail='未找到对应的本地音频文件')

    file_size = record.size_bytes

    range_header = (request.headers.get('range') or '').strip()
    byte_range = _parse_range(range_header, file_size) if range_header else None

    if byte_range is not None:
        start, end = byte_range
        content_length = end - start + 1
        headers = {
            'Accept-Ranges': 'bytes',
            'Content-Range': f'bytes {start}-{end}/{file_size}',
            'Content-Length': str(content_length),
            'X-Content-Type-Options': 'nosniff',
        }
        return StreamingResponse(
            _iter_file_range(record.file_path, start, end),
            status_code=206,
            media_type=record.mime_type,
            headers=headers,
        )

    headers = {
        'Accept-Ranges': 'bytes',
        'Content-Length': str(file_size),
        'X-Content-Type-Options': 'nosniff',
    }
    return StreamingResponse(
        _iter_file_range(record.file_path, 0, file_size - 1),
        status_code=200,
        media_type=record.mime_type,
        headers=headers,
    )


@router.get('/artwork/{track_id}')
async def music_artwork(track_id: str):
    if not is_valid_track_id(track_id):
        raise HTTPException(status_code=400, detail='曲目编号无效')
    record = await run_in_threadpool(lookup_track, track_id)
    if record is None:
        raise HTTPException(status_code=404, detail='未找到对应的本地音频文件')
    extracted = await run_in_threadpool(extract_track_artwork, record.file_path)
    if extracted is None:
        raise HTTPException(status_code=404, detail='该曲目暂无专辑封面')
    data, mime_type = extracted
    return Response(
        content=data,
        media_type=mime_type,
        headers={'X-Content-Type-Options': 'nosniff'},
    )

"""本地音乐文件夹音频流接口（支持 HTTP Range 拖动进度与登录鉴权）。"""
import re

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from app.tools.music_tool.artwork import extract_track_artwork
from app.tools.music_tool.client import is_valid_track_id, lookup_track


router = APIRouter(prefix='/music', tags=['music'])

RANGE_PATTERN = re.compile(r'^bytes=(\d*)-(\d*)$')
CHUNK_SIZE = 65536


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
    if record is None or not record.file_path.is_file():
        raise HTTPException(status_code=404, detail='未找到对应的本地音频文件')

    file_size = record.file_path.stat().st_size
    if file_size <= 0:
        raise HTTPException(status_code=404, detail='音频文件为空')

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
    if record is None or not record.file_path.is_file():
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

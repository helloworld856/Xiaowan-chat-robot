"""本地音乐目录扫描、元数据解析与安全路径索引。"""
from collections.abc import Mapping
from dataclasses import dataclass, replace
import hashlib
from pathlib import Path
import re
from stat import S_ISREG
from threading import Lock
from time import monotonic
from types import MappingProxyType

from app.config import paths


SUPPORTED_AUDIO_TYPES: dict[str, str] = {
    '.mp3': 'audio/mpeg',
    '.m4a': 'audio/mp4',
    '.wav': 'audio/wav',
    '.ogg': 'audio/ogg',
    '.flac': 'audio/flac',
    '.aac': 'audio/aac',
    '.opus': 'audio/opus',
}
TRACK_ID_PATTERN = re.compile(r'^[0-9a-f]{16}$')
_ARTIST_TITLE_SPLIT = re.compile(r'\s+[-—–]\s+')
INDEX_TTL_SECONDS = 30


def is_valid_track_id(value: str) -> bool:
    return isinstance(value, str) and bool(TRACK_ID_PATTERN.fullmatch(value))


def get_music_dir(music_dir: Path | None = None) -> Path:
    return Path(music_dir) if music_dir is not None else paths.MUSIC_DIR


def _track_id_for(relative_posix: str) -> str:
    return hashlib.sha256(relative_posix.encode('utf-8')).hexdigest()[:16]


def _parse_metadata(relative_path: Path) -> tuple[str, str, str]:
    stem = relative_path.stem.strip() or relative_path.name
    parent_name = relative_path.parent.name if relative_path.parent != Path('.') else ''
    parts = _ARTIST_TITLE_SPLIT.split(stem, maxsplit=1)
    if len(parts) == 2 and parts[0].strip() and parts[1].strip():
        # 国内常见音频文件命名为“歌名 - 歌手.mp3”
        title = parts[0].strip()
        artist = parts[1].strip()
    else:
        title = stem
        artist = parent_name or '本地曲库'
    album = parent_name or '本地音乐'
    return title, artist, album


@dataclass(frozen=True)
class LocalTrackRecord:
    id: str
    title: str
    artist: str
    album: str
    fmt: str
    mime_type: str
    size_bytes: int
    file_path: Path
    relative_path: str

    def public_dict(self) -> dict:
        return {
            'id': self.id,
            'title': self.title,
            'artist': self.artist,
            'album': self.album,
            'is_local': True,
        }


def scan_local_tracks(music_dir: Path | None = None) -> list[LocalTrackRecord]:
    root = get_music_dir(music_dir)
    if not root.exists() or not root.is_dir():
        return []
    try:
        resolved_root = root.resolve(strict=True)
    except OSError:
        return []

    records: list[LocalTrackRecord] = []
    for candidate in sorted(resolved_root.rglob('*')):
        try:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            ext = candidate.suffix.lower()
            mime_type = SUPPORTED_AUDIO_TYPES.get(ext)
            if mime_type is None:
                continue
            resolved_file = candidate.resolve(strict=True)
            if not resolved_file.is_relative_to(resolved_root):
                continue
            rel = resolved_file.relative_to(resolved_root)
            stat = resolved_file.stat()
            if stat.st_size <= 0:
                continue
        except OSError:
            continue

        rel_posix = rel.as_posix()
        title, artist, album = _parse_metadata(rel)
        records.append(LocalTrackRecord(
            id=_track_id_for(rel_posix),
            title=title,
            artist=artist,
            album=album,
            fmt=ext.lstrip('.').upper(),
            mime_type=mime_type,
            size_bytes=stat.st_size,
            file_path=resolved_file,
            relative_path=rel_posix,
        ))
    return records


def _match_score(record: LocalTrackRecord, query: str) -> int:
    q = query.strip().lower()
    if not q:
        return 1
    title = record.title.lower()
    artist = record.artist.lower()
    album = record.album.lower()
    rel = record.relative_path.lower()
    haystack = f'{title} {artist} {album} {rel}'

    if q == title:
        return 100
    if q in title:
        return 80
    if q in artist:
        return 70
    if q in haystack:
        return 60

    tokens = [token for token in re.split(r'[\s/\\,，、]+', q) if token]
    if len(tokens) > 1:
        matched = sum(1 for token in tokens if token in haystack)
        if matched == len(tokens):
            return 75
        if matched > 0:
            return 30 + matched * 10
    return 0


@dataclass(frozen=True)
class LocalMusicIndex:
    root: Path
    root_mtime_ns: int
    expires_at: float
    records: tuple[LocalTrackRecord, ...]
    by_id: Mapping[str, LocalTrackRecord]

    def matching_tracks(self, query: str) -> tuple[LocalTrackRecord, ...]:
        cleaned = query.strip()
        if not cleaned:
            return self.records
        scored = []
        for record in self.records:
            score = _match_score(record, cleaned)
            if score > 0:
                scored.append((score, record.title.lower(), record))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return tuple(item[2] for item in scored)

    def lookup(self, track_id: str) -> LocalTrackRecord | None:
        record = self.by_id.get(track_id)
        if record is None:
            return None
        # 缓存建好后，文件或上级目录可能被删除、替换为符号链接或重定向到库外。
        path = record.file_path
        try:
            resolved = path.resolve(strict=True)
            if path.is_symlink() or resolved != path or not resolved.is_relative_to(self.root):
                return None
            info = path.stat()
        except (OSError, RuntimeError):
            return None
        if not S_ISREG(info.st_mode) or info.st_size <= 0:
            return None
        return record if info.st_size == record.size_bytes else replace(record, size_bytes=info.st_size)


_index_lock = Lock()
_cached_index: LocalMusicIndex | None = None


def get_music_index(music_dir: Path | None = None, *, refresh: bool = False) -> LocalMusicIndex:
    """同一进程只保留当前曲库的只读快照。根目录变更立即刷新，子目录变更由 TTL 兜底。"""
    global _cached_index
    with _index_lock:
        root = get_music_dir(music_dir)
        try:
            root = root.resolve(strict=True)
            mtime_ns = root.stat().st_mtime_ns
        except (OSError, RuntimeError):
            _cached_index = None
            return LocalMusicIndex(root, 0, 0, (), MappingProxyType({}))

        cached = _cached_index
        if (not refresh and cached is not None and cached.root == root
                and cached.root_mtime_ns == mtime_ns and monotonic() < cached.expires_at):
            return cached
        records = tuple(scan_local_tracks(root))
        _cached_index = LocalMusicIndex(
            root, mtime_ns, monotonic() + INDEX_TTL_SECONDS, records,
            MappingProxyType({record.id: record for record in records}),
        )
        return _cached_index


def search_tracks(
    query: str = '',
    *,
    limit: int = 6,
    offset: int = 0,
    music_dir: Path | None = None,
) -> list[LocalTrackRecord]:
    records = get_music_index(music_dir).matching_tracks(query)
    start = max(offset, 0)
    return list(records[start:start + limit])


def count_matching_tracks(query: str = '', *, music_dir: Path | None = None) -> int:
    return len(get_music_index(music_dir).matching_tracks(query))


def lookup_track(track_id: str, *, music_dir: Path | None = None) -> LocalTrackRecord | None:
    if not is_valid_track_id(track_id):
        return None
    return get_music_index(music_dir).lookup(track_id)

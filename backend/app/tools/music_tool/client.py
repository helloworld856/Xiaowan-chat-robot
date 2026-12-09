"""本地音乐目录扫描、元数据解析与安全路径索引。"""
from dataclasses import dataclass
import hashlib
from pathlib import Path
import re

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


def search_tracks(
    query: str = '',
    *,
    limit: int = 6,
    offset: int = 0,
    music_dir: Path | None = None,
) -> list[LocalTrackRecord]:
    records = scan_local_tracks(music_dir)
    if not records:
        return []
    start = max(offset, 0)
    cleaned = query.strip()
    if not cleaned:
        return records[start:start + limit]

    scored = []
    for record in records:
        score = _match_score(record, cleaned)
        if score > 0:
            scored.append((score, record.title.lower(), record))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [item[2] for item in scored[start:start + limit]]


def count_matching_tracks(query: str = '', *, music_dir: Path | None = None) -> int:
    records = scan_local_tracks(music_dir)
    cleaned = query.strip()
    if not cleaned:
        return len(records)
    return sum(1 for record in records if _match_score(record, cleaned) > 0)


def lookup_track(track_id: str, *, music_dir: Path | None = None) -> LocalTrackRecord | None:
    if not is_valid_track_id(track_id):
        return None
    for record in scan_local_tracks(music_dir):
        if record.id == track_id:
            return record
    return None

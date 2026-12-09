"""从本地音频文件（MP3/FLAC/M4A）或同目录同名封面图提取专辑图片（零第三方依赖）。"""
from pathlib import Path
import struct


MAX_ARTWORK_BYTES = 5 * 1024 * 1024
_IMAGE_EXTS = ('.jpg', '.jpeg', '.png', '.webp')
_FOLDER_COVER_NAMES = ('cover', 'folder', 'album', 'front')


def detect_image_mime(data: bytes) -> str | None:
    if len(data) < 12 or len(data) > MAX_ARTWORK_BYTES:
        return None
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def _read_image_file(path: Path) -> tuple[bytes, str] | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        size = path.stat().st_size
        if size <= 0 or size > MAX_ARTWORK_BYTES:
            return None
        data = path.read_bytes()
    except OSError:
        return None
    mime = detect_image_mime(data)
    return (data, mime) if mime else None


def _find_sidecar_artwork(audio_path: Path) -> tuple[bytes, str] | None:
    parent = audio_path.parent
    stem = audio_path.stem
    for ext in _IMAGE_EXTS:
        found = _read_image_file(parent / f'{stem}{ext}')
        if found is not None:
            return found
    for name in _FOLDER_COVER_NAMES:
        for ext in _IMAGE_EXTS:
            found = _read_image_file(parent / f'{name}{ext}')
            if found is not None:
                return found
    return None


def _synchsafe_to_int(raw: bytes) -> int:
    return ((raw[0] & 0x7F) << 21) | ((raw[1] & 0x7F) << 14) | ((raw[2] & 0x7F) << 7) | (raw[3] & 0x7F)


def _skip_encoded_string(payload: bytes, offset: int, encoding: int) -> int:
    if encoding in (1, 2):
        # UTF-16 以双 0x00 结尾，按 2 字节步进查找
        pos = offset
        while pos + 1 < len(payload):
            if payload[pos] == 0 and payload[pos + 1] == 0:
                return pos + 2
            pos += 2
        return len(payload)
    end = payload.find(b'\x00', offset)
    return end + 1 if end != -1 else len(payload)


def _extract_id3_artwork(path: Path) -> tuple[bytes, str] | None:
    try:
        with path.open('rb') as handle:
            header = handle.read(10)
            if len(header) < 10 or header[:3] != b'ID3':
                return None
            version_major = header[3]
            flags = header[5]
            tag_size = _synchsafe_to_int(header[6:10])
            if tag_size <= 0 or tag_size > MAX_ARTWORK_BYTES + 1024 * 1024:
                return None
            tag_data = handle.read(tag_size)
    except OSError:
        return None

    offset = 0
    if flags & 0x40 and len(tag_data) >= 4:
        ext_size = _synchsafe_to_int(tag_data[:4]) if version_major == 4 else struct.unpack('>I', tag_data[:4])[0]
        offset += ext_size if version_major == 4 else ext_size + 4

    while offset + (6 if version_major == 2 else 10) <= len(tag_data):
        if version_major == 2:
            frame_id = tag_data[offset:offset + 3]
            if frame_id == b'\x00\x00\x00':
                break
            frame_size = (tag_data[offset + 3] << 16) | (tag_data[offset + 4] << 8) | tag_data[offset + 5]
            offset += 6
        else:
            frame_id = tag_data[offset:offset + 4]
            if frame_id == b'\x00\x00\x00\x00':
                break
            raw_size = tag_data[offset + 4:offset + 8]
            frame_size = _synchsafe_to_int(raw_size) if version_major == 4 else struct.unpack('>I', raw_size)[0]
            offset += 10

        if frame_size <= 0 or offset + frame_size > len(tag_data):
            break
        frame_body = tag_data[offset:offset + frame_size]
        offset += frame_size

        if frame_id == b'APIC' and len(frame_body) > 4:
            encoding = frame_body[0]
            mime_end = frame_body.find(b'\x00', 1)
            if mime_end == -1 or mime_end + 2 >= len(frame_body):
                continue
            desc_start = mime_end + 2  # 跳过 MIME 的 \x00 与 picture_type 字节
            img_start = _skip_encoded_string(frame_body, desc_start, encoding)
            img_bytes = frame_body[img_start:]
            mime = detect_image_mime(img_bytes)
            if mime:
                return img_bytes, mime
        elif frame_id == b'PIC' and len(frame_body) > 6:
            encoding = frame_body[0]
            img_start = _skip_encoded_string(frame_body, 5, encoding)
            img_bytes = frame_body[img_start:]
            mime = detect_image_mime(img_bytes)
            if mime:
                return img_bytes, mime
    return None


def _extract_flac_artwork(path: Path) -> tuple[bytes, str] | None:
    try:
        with path.open('rb') as handle:
            if handle.read(4) != b'fLaC':
                return None
            while True:
                block_header = handle.read(4)
                if len(block_header) < 4:
                    return None
                is_last = bool(block_header[0] & 0x80)
                block_type = block_header[0] & 0x7F
                block_size = (block_header[1] << 16) | (block_header[2] << 8) | block_header[3]
                if block_type == 6 and 32 <= block_size <= MAX_ARTWORK_BYTES + 4096:
                    data = handle.read(block_size)
                    pos = 4  # picture type
                    if pos + 4 > len(data):
                        return None
                    mime_len = struct.unpack('>I', data[pos:pos + 4])[0]
                    pos += 4 + mime_len
                    if pos + 4 > len(data):
                        return None
                    desc_len = struct.unpack('>I', data[pos:pos + 4])[0]
                    pos += 4 + desc_len + 16  # 跳过宽/高/色深/索引色数
                    if pos + 4 > len(data):
                        return None
                    img_len = struct.unpack('>I', data[pos:pos + 4])[0]
                    pos += 4
                    img_bytes = data[pos:pos + img_len]
                    mime = detect_image_mime(img_bytes)
                    if mime:
                        return img_bytes, mime
                else:
                    handle.seek(block_size, 1)
                if is_last:
                    return None
    except OSError:
        return None


def _extract_mp4_artwork(path: Path) -> tuple[bytes, str] | None:
    try:
        file_size = path.stat().st_size
        if file_size <= 0:
            return None
        with path.open('rb') as handle:
            # 仅扫描前 8MB（moov/meta 通常位于文件头部，或读取末尾 2MB）
            head = handle.read(min(file_size, 8 * 1024 * 1024))
            idx = head.find(b'covr')
            buf = head
            if idx == -1 and file_size > 8 * 1024 * 1024:
                tail_size = min(file_size, 4 * 1024 * 1024)
                handle.seek(file_size - tail_size)
                buf = handle.read(tail_size)
                idx = buf.find(b'covr')
            if idx == -1 or idx < 4:
                return None
            covr_size = struct.unpack('>I', buf[idx - 4:idx])[0]
            covr_end = min(len(buf), idx - 4 + covr_size)
            data_idx = buf.find(b'data', idx + 4, covr_end)
            if data_idx == -1 or data_idx < 4 or data_idx + 12 > covr_end:
                return None
            data_box_size = struct.unpack('>I', buf[data_idx - 4:data_idx])[0]
            img_start = data_idx + 12  # 4 ('data') + 4 (flags) + 4 (locale)
            img_end = min(covr_end, data_idx - 4 + data_box_size)
            img_bytes = buf[img_start:img_end]
            mime = detect_image_mime(img_bytes)
            return (img_bytes, mime) if mime else None
    except OSError:
        return None


def extract_track_artwork(audio_path: Path) -> tuple[bytes, str] | None:
    ext = audio_path.suffix.lower()
    if ext == '.mp3':
        embedded = _extract_id3_artwork(audio_path)
        if embedded is not None:
            return embedded
    elif ext == '.flac':
        embedded = _extract_flac_artwork(audio_path)
        if embedded is not None:
            return embedded
    elif ext in ('.m4a', '.mp4', '.aac'):
        embedded = _extract_mp4_artwork(audio_path)
        if embedded is not None:
            return embedded
    return _find_sidecar_artwork(audio_path)

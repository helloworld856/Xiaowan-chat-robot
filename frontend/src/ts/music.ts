export interface MusicTrack {
    id: string;
    title: string;
    artist: string;
    album: string;
    stream_url: string;
    artwork_url: string;
    is_local?: boolean;
}

export type MusicPayloadKind = 'search' | 'play' | 'playlist' | 'control';

export type PlayMode = 'list' | 'single' | 'shuffle';

export interface MusicPlayerState {
    queue_size: number;
    current_track_id: string | null;
}

export type MusicPlayerCommand =
    | {action: 'play_track'; track: MusicTrack}
    | {action: 'enqueue'; track: MusicTrack}
    | {action: 'load_playlist'; title?: string; tracks: MusicTrack[]; autoplay?: boolean}
    | {action: 'pause' | 'resume' | 'next' | 'prev' | 'stop'};

export interface MusicPayload {
    _xiaowan_music: true;
    kind: MusicPayloadKind;
    message: string;
    tracks: MusicTrack[];
    total?: number;
    playlist_title?: string;
    player_command?: MusicPlayerCommand;
}

const LOCAL_TRACK_ID_PATTERN = /^[0-9a-f]{16}$/;

export function normalizeMusicTrack(raw: unknown): MusicTrack | null {
    if (!raw || typeof raw !== 'object') return null;
    const item = raw as Record<string, unknown>;
    const id = typeof item.id === 'string' ? item.id.trim() : '';
    const title = typeof item.title === 'string' ? item.title.trim() : '';
    const artist = typeof item.artist === 'string' ? item.artist.trim() : '';
    if (!LOCAL_TRACK_ID_PATTERN.test(id) || !title || !artist) {
        return null;
    }
    // 若载荷中显式提供了 stream_url，须严格匹配本地同源路径。
    if (item.stream_url !== undefined && item.stream_url !== `/music/stream/${id}`) {
        return null;
    }
    return {
        id,
        title,
        artist,
        album: typeof item.album === 'string' ? item.album.trim() : '',
        stream_url: `/music/stream/${id}`,
        artwork_url: `/music/artwork/${id}`,
        is_local: true,
    };
}

export function parseMusicToolPayload(output: string): MusicPayload | null {
    if (!output || !output.includes('"_xiaowan_music"')) return null;
    let parsed: unknown;
    try {
        parsed = JSON.parse(output);
    } catch {
        return null;
    }
    if (!parsed || typeof parsed !== 'object') return null;
    const record = parsed as Record<string, unknown>;
    if (record._xiaowan_music !== true) return null;
    const kind = record.kind;
    if (kind !== 'search' && kind !== 'play' && kind !== 'playlist' && kind !== 'control') {
        return null;
    }
    const rawTracks = Array.isArray(record.tracks) ? record.tracks : [];
    const tracks = rawTracks.map(normalizeMusicTrack).filter((item): item is MusicTrack => item !== null);
    const rawTotal = record.total;
    const total = typeof rawTotal === 'number' && Number.isFinite(rawTotal) && rawTotal >= tracks.length
        ? Math.round(rawTotal)
        : undefined;
    return {
        _xiaowan_music: true,
        kind,
        message: typeof record.message === 'string' ? record.message : '',
        tracks,
        total,
        playlist_title: typeof record.playlist_title === 'string' ? record.playlist_title : '',
        player_command: record.player_command && typeof record.player_command === 'object'
            ? (record.player_command as MusicPlayerCommand)
            : undefined,
    };
}

export function formatDurationSeconds(seconds: number): string {
    if (!Number.isFinite(seconds) || seconds < 0) return '0:00';
    const whole = Math.floor(seconds);
    const mins = Math.floor(whole / 60);
    const secs = whole % 60;
    return `${mins}:${secs < 10 ? '0' : ''}${secs}`;
}

import {requestJSON} from './api.ts';
import {normalizeMusicTrack} from './music.ts';
import type {MusicTrack} from './music.ts';

export interface Playlist {
    id: string;
    revision: number;
    title: string;
    track_ids: string[];
    tracks: MusicTrack[];
}

type PlaylistData = Omit<Playlist, 'tracks'> & {tracks: unknown[]};
const base = '/music/playlists';

function normalizeTracks(raw: unknown[]): MusicTrack[] {
    return raw.map(normalizeMusicTrack).filter((track): track is MusicTrack => track !== null);
}

function normalizePlaylist(data: PlaylistData): Playlist {
    const available = new Map(normalizeTracks(data.tracks).map(track => [track.id, track]));
    const tracks = data.track_ids.map(id => available.get(id)).filter((track): track is MusicTrack => !!track);
    return {...data, tracks};
}

export async function listPlaylists() {
    const data = await requestJSON<{playlists: PlaylistData[]}>(base, {method: 'GET'}, '读取歌单失败，请稍后重试');
    return data.playlists.map(normalizePlaylist);
}

export async function savePlaylist({id, revision, title, track_ids}: Playlist) {
    const data = await requestJSON<{playlist: PlaylistData}>(id ? `${base}/${encodeURIComponent(id)}` : base, {
        method: id ? 'PUT' : 'POST', signal: AbortSignal.timeout(15000),
        body: JSON.stringify({title: title.trim(), track_ids, revision: id ? revision : undefined}),
    }, '保存歌单失败，请检查名称和曲目后再试');
    return normalizePlaylist(data.playlist);
}

export function deletePlaylist({id, revision}: Playlist) {
    return requestJSON<{ok: boolean}>(`${base}/${encodeURIComponent(id)}?revision=${revision}`,
        {method: 'DELETE', signal: AbortSignal.timeout(15000)}, '删除歌单失败，请稍后重试');
}

export const tracksPerPage = 30;

export async function searchTracks(query: string, offset: number) {
    const params = new URLSearchParams({query, offset: String(offset), limit: String(tracksPerPage)});
    const data = await requestJSON<{tracks: unknown[]; total: number}>(`/music/tracks?${params}`,
        {method: 'GET'}, '读取本地曲库失败，请稍后重试');
    return {tracks: normalizeTracks(data.tracks), total: data.total};
}

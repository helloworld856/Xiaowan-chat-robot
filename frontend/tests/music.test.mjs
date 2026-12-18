import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import {compileModule, mountComponent, nextTick} from './vue-harness.mjs';

const musicModule = compileModule(fs.readFileSync(new URL('../src/ts/music.ts', import.meta.url), 'utf8'));
const playerModule = compileModule(
    fs.readFileSync(new URL('../src/composables/useMusicPlayer.ts', import.meta.url), 'utf8'),
    {'../ts/music.ts': musicModule},
);
const {formatDurationSeconds, parseMusicToolPayload} = musicModule;
const {createMusicPlayer} = playerModule;

function makeTrack(hexId, title, artist = '周杰伦') {
    return {
        id: hexId,
        title,
        artist,
        album: '本地音乐',
        is_local: true,
    };
}

function createFakeAudio({rejectPlayWith} = {}) {
    const listeners = new Map();
    const audio = {
        src: '',
        currentTime: 0,
        duration: 210,
        volume: 1,
        muted: false,
        preload: '',
        paused: true,
        play() {
            if (rejectPlayWith) {
                return Promise.reject(rejectPlayWith);
            }
            audio.paused = false;
            listeners.get('play')?.();
            return Promise.resolve();
        },
        pause() {
            audio.paused = true;
            listeners.get('pause')?.();
        },
        load() {},
        addEventListener(type, fn) {
            listeners.set(type, fn);
        },
        emit(type) {
            listeners.get(type)?.();
        },
    };
    return audio;
}

test('parseMusicToolPayload parses local tracks and filters unsafe URLs', () => {
    const payload = parseMusicToolPayload(JSON.stringify({
        _xiaowan_music: true,
        kind: 'search',
        message: '找到 1 首',
        tracks: [
            makeTrack('0123456789abcdef', '晴天'),
            {...makeTrack('fedcba9876543210', '坏链接'), stream_url: 'https://evil.example/x.mp3'},
        ],
    }));
    assert.ok(payload);
    assert.equal(payload.kind, 'search');
    assert.equal(payload.tracks.length, 1);
    assert.equal(payload.tracks[0].id, '0123456789abcdef');
    assert.equal(payload.tracks[0].stream_url, '/music/stream/0123456789abcdef');
    assert.equal(payload.tracks[0].artwork_url, '/music/artwork/0123456789abcdef');
    assert.equal(parseMusicToolPayload('普通工具输出'), null);
    assert.equal(formatDurationSeconds(65), '1:05');
});

test('inline music player handles playlist, controls, auto-advance and reset', () => {
    const audio = createFakeAudio();
    const player = createMusicPlayer(() => audio);

    const t1 = makeTrack('1111111111111111', '晴天');
    const t2 = makeTrack('2222222222222222', '稻香');

    player.applyMusicAction({
        action: 'load_playlist',
        title: '本地精选',
        tracks: [t1, t2],
        autoplay: true,
    });
    assert.equal(player.playlistTitle.value, '本地精选');
    assert.equal(player.currentTrack.value?.id, t1.id);
    assert.equal(player.playing.value, true);

    player.applyMusicAction({action: 'next'});
    assert.equal(player.currentTrack.value?.id, t2.id);

    player.applyMusicAction({action: 'pause'});
    assert.equal(player.playing.value, false);

    player.applyMusicAction({action: 'resume'});
    assert.equal(player.playing.value, true);

    // 歌单播放完最后一首后循环回到第一首
    audio.emit('ended');
    assert.equal(player.currentTrack.value?.id, t1.id);
    assert.equal(player.playing.value, true);

    // 登出重置关闭播放器
    player.reset();
    assert.equal(player.queue.value.length, 0);
    assert.equal(player.currentTrack.value, null);
});

test('music player surfaces friendly notice when browser blocks autoplay', async () => {
    const blocked = new Error('blocked');
    blocked.name = 'NotAllowedError';
    const audio = createFakeAudio({rejectPlayWith: blocked});
    const player = createMusicPlayer(() => audio);

    player.playTrack(makeTrack('aaaaaaaaaaaaaaaa', '花海'));
    await Promise.resolve();
    await Promise.resolve();

    assert.equal(player.playing.value, false);
    assert.match(player.notice.value, /自动播放/);
});

test('chat navigates playlist tracks, while consecutive single-track switches stay single', () => {
    const player = createMusicPlayer(() => createFakeAudio());
    const a = makeTrack('1111111111111111', '晴天');
    const b = makeTrack('2222222222222222', '稻香');
    const c = makeTrack('3333333333333333', '夜曲');
    player.applyMusicAction({action: 'load_playlist', tracks: [a, b]});
    assert.deepEqual(player.queue.value.map(t => t.id), [a.id, b.id]);
    player.applyMusicAction({action: 'next'});
    assert.equal(player.currentTrack.value.id, b.id);
    player.seek(30);
    player.applyMusicAction({action: 'prev'});
    assert.equal(player.currentTrack.value.id, a.id);
    player.applyMusicAction({action: 'play_track', track: b});
    player.applyMusicAction({action: 'play_track', track: c});
    assert.deepEqual(player.queue.value.map(t => t.id), [c.id]);
});

test('chat state follows manual card playback, stop and logout', () => {
    const player = createMusicPlayer(() => createFakeAudio());
    const a = makeTrack('1111111111111111', '晴天');
    const b = makeTrack('2222222222222222', '稻香');
    player.playTrack(b, [a, b], '手动歌单', 'card');
    assert.deepEqual(player.getMusicState(), {queue_size: 2, current_track_id: b.id});
    player.stop();
    assert.deepEqual(player.getMusicState(), {queue_size: 2, current_track_id: b.id});
    player.reset();
    assert.deepEqual(player.getMusicState(), {queue_size: 0, current_track_id: null});
});

function mountCenter(t, requestJSON = () => assert.fail('unexpected request'), confirmAction = async () => '') {
    const audio = createFakeAudio();
    const player = createMusicPlayer(() => audio);
    const imports = {
        '../composables/useMusicPlayer.ts': {useMusicPlayer: () => player},
        '../ts/music.ts': musicModule,
        '../ts/dialogs.ts': compileModule(fs.readFileSync(new URL('../src/ts/dialogs.ts', import.meta.url), 'utf8')),
        '../ts/api.ts': {requestJSON},
    };
    imports['../ts/playlists.ts'] = compileModule(
        fs.readFileSync(new URL('../src/ts/playlists.ts', import.meta.url), 'utf8'), {
            './api.ts': imports['../ts/api.ts'], './music.ts': musicModule,
        },
    );
    const alerts = [];
    const center = mountComponent(new URL('../src/components/MusicCenter.vue', import.meta.url), {
        imports, props: {showAlert: (...args) => alerts.push(args), confirmAction},
    });
    t.after(center.unmount);
    const payload = parseMusicToolPayload(JSON.stringify({
        _xiaowan_music: true, kind: 'playlist', playlist_title: '雨天',
        tracks: [makeTrack('1111111111111111', '晴天'), makeTrack('2222222222222222', '稻香')],
    }));
    return {center, player, audio, imports, payload, alerts};
}

test('mini player follows the shared audio without playback queue controls', async t => {
    const {center, player, audio, imports, payload} = mountCenter(t);
    const card = mountComponent(new URL('../src/components/MusicCard.vue', import.meta.url), {imports, props: {payload}});
    player.applyMusicAction({action: 'load_playlist', tracks: payload.tracks});
    card.unmount();
    audio.emit('loadedmetadata');
    await nextTick();
    assert.match(center.element('music-mini').text, /晴天/);
    assert.throws(() => center.element('music-queue'));
    assert.throws(() => center.element('music-prev'));
    assert.throws(() => center.element('music-next'));
    center.act('music-toggle');
    assert.equal(audio.paused, true);
    center.input('music-seek', '17');
    assert.equal(audio.currentTime, 17);
    center.act('music-dismiss');
    await nextTick();
    assert.equal(Boolean(center.element('music-dialog').open), false);
    assert.equal(audio.paused, true);
    assert.equal(player.getMusicState().queue_size, 0);
});

test('the mini player and music card share one warning per failed playback attempt', async t => {
    const {center, player, audio, imports, payload, alerts} = mountCenter(t);
    const card = mountComponent(new URL('../src/components/MusicCard.vue', import.meta.url), {imports, props: {payload}});
    t.after(card.unmount);
    audio.play = () => Promise.reject(new Error('unsupported media'));
    player.loadPlaylist(payload.tracks);
    audio.emit('error');
    await nextTick();
    await nextTick();
    assert.deepEqual(alerts, [['本地音频加载失败，请确认文件仍在音乐文件夹中', 'warning']]);
    assert.doesNotMatch(center.element('music-mini').text, /加载失败|启动失败/);
    assert.doesNotMatch(card.element('music-card-1-add-0').parent.parent.parent.text, /加载失败|启动失败/);
    center.act('music-toggle');
    audio.emit('error');
    await nextTick();
    assert.equal(alerts.length, 2);
});

test('player discards late audio events after an account switch', () => {
    const oldAudio = createFakeAudio();
    const nextAudio = createFakeAudio();
    const sources = [oldAudio, nextAudio];
    const player = createMusicPlayer(() => sources.shift());
    const a = makeTrack('1111111111111111', '晴天');
    const b = makeTrack('2222222222222222', '稻香');
    player.applyMusicAction({action: 'load_playlist', tracks: [a, b]});
    player.reset();
    player.applyMusicAction({action: 'load_playlist', tracks: [a, b]});
    oldAudio.emit('ended');
    oldAudio.emit('error');
    assert.equal(player.currentTrack.value.id, a.id);
    assert.equal(player.playing.value, true);
    assert.equal(player.notice.value, '');
});

test('create a playlist, search and edit ordered tracks, play, then confirm deletion', async t => {
    const calls = [];
    let saved;
    let approved = false;
    const extra = makeTrack('3333333333333333', '夜曲');
    const {center, player, payload, alerts} = mountCenter(t, async (path, options) => {
        const body = options.body && JSON.parse(options.body);
        calls.push({method: options.method, path, body});
        if (path.startsWith('/music/tracks?')) return {tracks: [extra], total: 1};
        if (options.method === 'DELETE') return {ok: true};
        if (!body) return {playlists: saved ? [saved] : []};
        const tracks = body.track_ids.map(id => [...payload.tracks, extra].find(item => item.id === id));
        saved = {...body, id: 'day', revision: (saved?.revision ?? 0) + 1, tracks};
        return {playlist: saved};
    }, async () => approved ? '' : null);
    await center.session.open(payload.tracks, '雨天');
    await nextTick();
    center.act('playlist-new');
    await nextTick();
    assert.equal(center.element('playlist-title').value, '雨天');
    await center.act('playlist-save');
    await nextTick();
    assert.deepEqual(alerts[0], ['已保存「雨天」', 'success']);
    assert.doesNotMatch(center.element('music-dialog').text, /已保存/);
    assert.deepEqual(calls.at(-1), {method: 'POST', path: '/music/playlists',
        body: {title: '雨天', track_ids: payload.tracks.map(track => track.id)}});
    center.act('playlist-edit-day');
    await nextTick();
    center.input('playlist-title', '夜晚');
    await center.act('playlist-library');
    await nextTick();
    center.act('playlist-add-0');
    center.act('playlist-back');
    await nextTick();
    center.act('playlist-up-2');
    await nextTick();
    center.act('playlist-remove-0');
    await nextTick();
    await center.act('playlist-save');
    await nextTick();
    assert.deepEqual(calls.at(-1), {method: 'PUT', path: '/music/playlists/day',
        body: {title: '夜晚', track_ids: [extra.id, payload.tracks[1].id], revision: 1}});
    center.act('playlist-play-day');
    assert.equal(player.currentTrack.value.stream_url, '/music/stream/' + extra.id);
    assert.equal(player.playlistTitle.value, '夜晚');
    await center.session.open();
    await nextTick();
    await center.act('playlist-delete-day');
    assert.equal(calls.at(-1).path, '/music/playlists');
    approved = true;
    await center.act('playlist-delete-day');
    assert.equal(calls.at(-1).path, '/music/playlists/day?revision=2');
    assert.equal(player.currentTrack.value.id, extra.id);
    assert.deepEqual(alerts.slice(1), [['已保存「夜晚」', 'success'], ['已删除歌单', 'success']]);
    assert.doesNotMatch(center.element('music-dialog').text, /已删除歌单/);
});

test('adding from a card retains unavailable IDs and skips unavailable or unsafe audio on playback', async t => {
    const missing = makeTrack('3333333333333333', '失效歌曲');
    const saved = {id: 'day', revision: 1, title: '日常', track_ids: [missing.id],
        tracks: [{...missing, stream_url: 'https://external.invalid/audio'}]};
    const {center, player, imports, payload} = mountCenter(t, async (_, options) => {
        if (!options.body) return {playlists: [saved]};
        Object.assign(saved, JSON.parse(options.body), {tracks: [payload.tracks[0]], revision: 2});
        return {playlist: saved};
    });
    const card = mountComponent(new URL('../src/components/MusicCard.vue', import.meta.url), {imports, props: {payload}});
    t.after(card.unmount);
    card.act('music-card-1-add-0');
    await new Promise(resolve => setImmediate(resolve));
    assert.ok(center.element('music-dialog').open);
    assert.equal(player.currentTrack.value, null);
    center.act('playlist-edit-day');
    await nextTick();
    assert.match(center.element('music-dialog').text, /已失效/);
    await center.act('playlist-save');
    await nextTick();
    assert.deepEqual(saved.track_ids, [missing.id, payload.tracks[0].id]);
    center.act('playlist-play-day');
    assert.deepEqual(player.queue.value.map(track => track.id), [payload.tracks[0].id]);
});

test('logout prevents a delayed playlist response from reappearing', async t => {
    let resolve;
    const {center} = mountCenter(t, () => new Promise(r => { resolve = r; }));
    const opening = center.session.open();
    center.session.reset();
    resolve({playlists: [{id: 'day', title: '旧账号', track_ids: [], tracks: [], revision: 1}]});
    await opening;
    await nextTick();
    assert.equal(center.element('music-dialog').open, false);
    assert.doesNotMatch(center.element('music-dialog').text, /旧账号/);
});

test('a failed playlist read offers retry and a failed save preserves the draft', async t => {
    let offline = true;
    const {center, alerts} = mountCenter(t, async (_, options) => {
        if (offline) throw new Error('获取歌单失败');
        if (options.method === 'POST') throw new Error('未能保存');
        return {playlists: []};
    });
    await center.session.open();
    await nextTick();
    assert.doesNotMatch(center.element('music-dialog').text, /还没有歌单|未能读取歌单|获取歌单失败/);
    assert.deepEqual(alerts[0]?.slice(0, 2), ['获取歌单失败', 'error']);
    offline = false;
    assert.equal(alerts[0][2].label, '重试');
    await alerts[0][2].run();
    await nextTick();
    center.act('playlist-new');
    await nextTick();
    center.input('playlist-title', '练习');
    await center.act('playlist-save');
    await nextTick();
    assert.equal(center.element('playlist-title').value, '练习');
    assert.deepEqual(alerts[1], ['未能保存', 'error']);
});

test('cancelling a library load error returns to the unsaved playlist', async t => {
    const {center, alerts} = mountCenter(t, async path => {
        if (path.startsWith('/music/tracks?')) throw new Error('曲库不可用');
        return {playlists: []};
    });
    await center.session.open();
    await center.act('playlist-new');
    center.input('playlist-title', '草稿');
    await center.act('playlist-library');
    assert.deepEqual(alerts[0]?.slice(0, 2), ['曲库不可用', 'error']);
    alerts[0][2].cancel();
    await nextTick();
    assert.equal(center.element('playlist-title').value, '草稿');
});

test('prepending a history page cannot steal playback progress from a newer card', () => {
    const player = createMusicPlayer(() => createFakeAudio());
    const card = new URL('../src/components/MusicCard.vue', import.meta.url);
    const imports = {
        '../composables/useMusicPlayer.ts': {useMusicPlayer: () => player},
        '../ts/music.ts': musicModule,
    };
    const track = makeTrack('9999999999999999', '歌曲');
    const payload = parseMusicToolPayload(JSON.stringify({_xiaowan_music: true, kind: 'play', tracks: [track]}));
    const newer = mountComponent(card, {imports, props: {payload, turnIndex: 78}});
    player.applyMusicAction({action: 'play_track', track});
    const playing = player.activeCardId.value;
    const older = mountComponent(card, {imports, props: {payload, turnIndex: 26}});
    assert.ok(playing);
    assert.equal(player.activeCardId.value, playing);
    older.unmount();
    newer.unmount();
});

test('duplicate MusicCards for the same track only show active state and progress on one card at a time', () => {
    const audio = createFakeAudio();
    const player = createMusicPlayer(() => audio);
    const cardUrl = new URL('../src/components/MusicCard.vue', import.meta.url);
    const customPlayerImports = {
        '../composables/useMusicPlayer.ts': {useMusicPlayer: () => player},
        '../ts/music.ts': musicModule,
    };

    const payload = parseMusicToolPayload(JSON.stringify({
        _xiaowan_music: true,
        kind: 'play',
        message: '正在播放',
        tracks: [makeTrack('9999999999999999', '忽然之间', '洛依er')],
    }));
    assert.ok(payload);

    // 挂载第一张卡片并触发 SSE 播放
    const firstCard = mountComponent(cardUrl, {imports: customPlayerImports, props: {payload}});
    player.applyMusicAction({action: 'play_track', track: payload.tracks[0]});
    firstCard.update();

    // 挂载同曲目的第二张新卡片：仅最新卡片显示暂停态与进度条，旧卡片自动退回待播态
    const secondCard = mountComponent(cardUrl, {imports: customPlayerImports, props: {payload}});
    player.applyMusicAction({action: 'play_track', track: payload.tracks[0]});
    firstCard.update();
    secondCard.update();

    assert.equal(player.isCardTrackCurrent('music-card-1', '9999999999999999'), false);
    assert.equal(player.isCardTrackCurrent('music-card-2', '9999999999999999'), true);

    // 用户主动激活旧卡片时，进度条控制权平滑切回旧卡片
    player.activateCard('music-card-1');
    assert.equal(player.isCardTrackCurrent('music-card-1', '9999999999999999'), true);
    assert.equal(player.isCardTrackCurrent('music-card-2', '9999999999999999'), false);

    firstCard.unmount();
    assert.equal(player.isCardTrackCurrent('music-card-2', '9999999999999999'), true);
    secondCard.unmount();
});

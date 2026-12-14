import assert from 'node:assert/strict';
import fs from 'node:fs';
import test from 'node:test';
import {compileModule, mountComponent} from './vue-harness.mjs';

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

test('inline music player handles playlist, controls, loop and reset', () => {
    const audio = createFakeAudio();
    const player = createMusicPlayer(() => audio);

    const t1 = makeTrack('1111111111111111', '晴天');
    const t2 = makeTrack('2222222222222222', '稻香');
    const t3 = makeTrack('3333333333333333', '夜曲');

    player.applyMusicAction({
        action: 'load_playlist',
        title: '本地精选',
        tracks: [t1, t2],
        autoplay: true,
    });
    assert.equal(player.playlistTitle.value, '本地精选');
    assert.equal(player.currentTrack.value?.id, t1.id);
    assert.equal(player.playing.value, true);

    player.applyMusicAction({action: 'enqueue', track: t3});
    assert.deepEqual(player.queue.value.map(t => t.id), [t1.id, t2.id, t3.id]);

    player.applyMusicAction({action: 'next'});
    assert.equal(player.currentTrack.value?.id, t2.id);

    player.applyMusicAction({action: 'pause'});
    assert.equal(player.playing.value, false);

    player.applyMusicAction({action: 'resume'});
    assert.equal(player.playing.value, true);

    // 单曲循环下播完自动重播当前曲目
    player.cycleMode();
    assert.equal(player.mode.value, 'single');
    audio.emit('ended');
    assert.equal(player.currentTrack.value?.id, t2.id);
    assert.equal(player.playing.value, true);

    // 登出重置清空队列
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

test('chat navigates queued tracks, while consecutive single-track switches stay single', () => {
    const player = createMusicPlayer(() => createFakeAudio());
    const a = makeTrack('1111111111111111', '晴天');
    const b = makeTrack('2222222222222222', '稻香');
    const c = makeTrack('3333333333333333', '夜曲');
    player.applyMusicAction({action: 'play_track', track: a});
    player.applyMusicAction({action: 'enqueue', track: b});
    player.applyMusicAction({action: 'enqueue', track: b});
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

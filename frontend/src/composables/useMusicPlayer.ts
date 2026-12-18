import {computed, ref} from 'vue';
import {normalizeMusicTrack} from '../ts/music.ts';
import type {MusicPlayerCommand, MusicPlayerState, MusicTrack} from '../ts/music.ts';

interface AudioLike {
    src: string;
    currentTime: number;
    readonly duration: number;
    volume: number;
    muted: boolean;
    preload: string;
    play(): Promise<void> | void;
    pause(): void;
    load?(): void;
    removeAttribute?(name: string): void;
    addEventListener(type: string, listener: () => void): void;
}

export function createMusicPlayer(createAudio?: () => AudioLike | null) {
    const queue = ref<MusicTrack[]>([]);
    const currentIndex = ref(-1);
    const playlistTitle = ref('');
    const playlistRequest = ref<MusicTrack | null>(null);
    const playing = ref(false);
    const loading = ref(false);
    const currentTime = ref(0);
    const duration = ref(0);
    const notice = ref('');
    const mountedCards = ref<Array<{cardId: string; trackIds: string[]; order: number}>>([]);
    const pinnedCardId = ref('');
    let nextCardSeq = 0;

    function allocateCardId(): string {
        return `music-card-${++nextCardSeq}`;
    }

    const currentTrack = computed<MusicTrack | null>(() => {
        const index = currentIndex.value;
        return index >= 0 && index < queue.value.length ? queue.value[index] : null;
    });

    function getMusicState(): MusicPlayerState {
        return {queue_size: queue.value.length, current_track_id: currentTrack.value?.id ?? null};
    }

    const activeCardId = computed<string>(() => {
        const active = currentTrack.value;
        if (!active) return '';
        const cards = mountedCards.value;
        if (pinnedCardId.value) {
            const pinned = cards.find(
                entry => entry.cardId === pinnedCardId.value && entry.trackIds.includes(active.id),
            );
            if (pinned) return pinned.cardId;
        }
        // 向上翻页会更晚挂载旧卡片。按消息顺序选取，用户手动激活的卡片仍优先。
        let latest: typeof cards[number] | undefined;
        for (const card of cards) {
            if ((!latest || card.order >= latest.order) && card.trackIds.includes(active.id)) latest = card;
        }
        return latest?.cardId ?? '';
    });

    function registerCard(cardId: string, trackIds: readonly string[], turnIndex?: number | null) {
        if (!cardId) return;
        const card = {cardId, trackIds: [...trackIds], order: turnIndex ?? Infinity};
        const existingIndex = mountedCards.value.findIndex(entry => entry.cardId === cardId);
        if (existingIndex >= 0) {
            mountedCards.value[existingIndex] = card;
        } else {
            mountedCards.value.push(card);
        }
    }

    function unregisterCard(cardId: string) {
        if (!cardId) return;
        mountedCards.value = mountedCards.value.filter(entry => entry.cardId !== cardId);
        if (pinnedCardId.value === cardId) {
            pinnedCardId.value = '';
        }
    }

    function activateCard(cardId: string) {
        pinnedCardId.value = cardId;
    }

    function isCardTrackCurrent(cardId: string, trackId: string): boolean {
        if (currentTrack.value?.id !== trackId) return false;
        if (mountedCards.value.length === 0) return true;
        return activeCardId.value === cardId;
    }

    let audio: AudioLike | null = null;
    let loadGeneration = 0;

    function ensureAudio(): AudioLike | null {
        if (audio) return audio;
        if (createAudio) {
            audio = createAudio();
        } else if (typeof Audio !== 'undefined') {
            audio = new Audio();
        } else {
            return null;
        }
        if (!audio) return null;
        audio.preload = 'metadata';
        audio.volume = 0.85;
        audio.muted = false;
        const element = audio;
        // 账号退出或清空队列后，旧音频发出的异步事件不能改变新播放器状态。
        function listen(type: string, handler: () => void) {
            element.addEventListener(type, () => {
                if (audio === element) handler();
            });
        }
        listen('loadedmetadata', () => {
            if (!audio) return;
            const d = audio.duration;
            if (Number.isFinite(d) && d > 0) duration.value = d;
            loading.value = false;
        });
        listen('timeupdate', () => {
            if (!audio) return;
            if (Number.isFinite(audio.currentTime)) currentTime.value = audio.currentTime;
            if (Number.isFinite(audio.duration) && audio.duration > 0) duration.value = audio.duration;
        });
        listen('play', () => {
            playing.value = true;
            loading.value = false;
            notice.value = '';
        });
        listen('pause', () => {
            playing.value = false;
        });
        listen('ended', () => {
            handleEnded();
        });
        listen('error', () => {
            loading.value = false;
            playing.value = false;
            if (currentTrack.value && !notice.value) {
                notice.value = '本地音频加载失败，请确认文件仍在音乐文件夹中';
            }
        });
        return audio;
    }

    function startAudioPlayback(element: AudioLike, token: number) {
        try {
            const promise = element.play();
            if (promise && typeof promise.then === 'function') {
                promise.catch((error: unknown) => {
                    if (token !== loadGeneration) return;
                    loading.value = false;
                    playing.value = false;
                    const name = (error as {name?: string})?.name || '';
                    // 同一次失败可能同时触发音频 error 事件和 play() 拒绝。
                    if (name === 'AbortError' || notice.value) return;
                    if (name === 'NotAllowedError') {
                        notice.value = '浏览器限制了自动播放，点击播放按钮即可开始';
                    } else {
                        notice.value = '播放启动失败，请重试';
                    }
                });
            } else {
                playing.value = true;
                loading.value = false;
            }
        } catch {
            loading.value = false;
            playing.value = false;
            if (!notice.value) notice.value = '播放启动失败，请重试';
        }
    }

    function loadCurrentTrack(autoplay: boolean) {
        const track = currentTrack.value;
        loadGeneration++;
        const token = loadGeneration;
        notice.value = '';
        currentTime.value = 0;
        duration.value = 0;

        const element = ensureAudio();
        if (!track) {
            if (element) {
                element.pause();
                element.src = '';
            }
            playing.value = false;
            loading.value = false;
            return;
        }

        if (!element) {
            playing.value = autoplay;
            loading.value = false;
            return;
        }

        loading.value = autoplay;
        element.src = track.stream_url;
        element.load?.();
        if (autoplay) {
            startAudioPlayback(element, token);
        } else {
            element.pause();
            playing.value = false;
            loading.value = false;
        }
    }

    function playTrack(track: MusicTrack, contextTracks?: MusicTrack[], title = '', cardId = '') {
        pinnedCardId.value = cardId;
        if (contextTracks && contextTracks.length > 0) {
            const unique: MusicTrack[] = [];
            const seen = new Set<string>();
            for (const item of contextTracks) {
                if (!seen.has(item.id)) {
                    seen.add(item.id);
                    unique.push(item);
                }
            }
            const targetIndex = unique.findIndex(item => item.id === track.id);
            queue.value = targetIndex >= 0 ? unique : [...unique, track];
            currentIndex.value = targetIndex >= 0 ? targetIndex : queue.value.length - 1;
            playlistTitle.value = title;
            loadCurrentTrack(true);
            return;
        }
        queue.value = [track];
        currentIndex.value = 0;
        playlistTitle.value = title;
        loadCurrentTrack(true);
    }

    function loadPlaylist(tracks: MusicTrack[], title = '', autoplay = true, cardId = '') {
        if (!tracks.length) return;
        pinnedCardId.value = cardId;
        const unique: MusicTrack[] = [];
        const seen = new Set<string>();
        for (const item of tracks) {
            if (!seen.has(item.id)) {
                seen.add(item.id);
                unique.push(item);
            }
        }
        queue.value = unique;
        playlistTitle.value = title;
        currentIndex.value = 0;
        loadCurrentTrack(autoplay);
    }

    function pause() {
        const element = ensureAudio();
        element?.pause();
        playing.value = false;
        loading.value = false;
    }

    function resume() {
        if (!currentTrack.value) {
            if (queue.value.length > 0) {
                currentIndex.value = 0;
                loadCurrentTrack(true);
            }
            return;
        }
        const element = ensureAudio();
        if (!element) {
            playing.value = true;
            return;
        }
        if (!element.src || !element.src.endsWith(currentTrack.value.stream_url)) {
            loadCurrentTrack(true);
            return;
        }
        notice.value = '';
        startAudioPlayback(element, ++loadGeneration);
    }

    function togglePlay() {
        if (playing.value) pause();
        else resume();
    }

    function next() {
        const count = queue.value.length;
        if (count === 0) return;
        currentIndex.value = (currentIndex.value + 1) % count;
        loadCurrentTrack(true);
    }

    function prev(restartCurrent = true) {
        const count = queue.value.length;
        if (count === 0) return;
        if (restartCurrent && currentTime.value > 3 && audio) {
            seek(0);
            return;
        }
        currentIndex.value = currentIndex.value <= 0 ? count - 1 : currentIndex.value - 1;
        loadCurrentTrack(true);
    }

    function handleEnded() {
        if (queue.value.length > 1) {
            next();
            return;
        }
        playing.value = false;
        currentTime.value = 0;
    }

    function stop() {
        const element = ensureAudio();
        if (element) {
            element.pause();
            element.currentTime = 0;
        }
        playing.value = false;
        loading.value = false;
        currentTime.value = 0;
    }

    function seek(seconds: number) {
        const maxTime = duration.value > 0 ? duration.value : Math.max(seconds, 0);
        const clamped = Math.max(0, Math.min(seconds, maxTime));
        currentTime.value = clamped;
        if (audio) {
            audio.currentTime = clamped;
        }
    }

    function applyMusicAction(command: MusicPlayerCommand) {
        switch (command.action) {
            case 'play_track': {
                const track = normalizeMusicTrack(command.track);
                if (track) loadPlaylist([track]);
                break;
            }
            case 'load_playlist': {
                const rawTracks = Array.isArray(command.tracks) ? command.tracks : [];
                const tracks = rawTracks.map(normalizeMusicTrack).filter((item): item is MusicTrack => item !== null);
                if (tracks.length) {
                    loadPlaylist(tracks, command.title || '', command.autoplay !== false);
                }
                break;
            }
            case 'pause':
                pause();
                break;
            case 'resume':
                resume();
                break;
            case 'next':
                next();
                break;
            case 'prev':
                prev(false);
                break;
            case 'stop':
                stop();
                break;
        }
    }

    function clearQueue() {
        loadGeneration++;
        if (audio) {
            const element = audio;
            audio = null;
            element.pause();
            if (element.removeAttribute) element.removeAttribute('src');
            else element.src = '';
            element.load?.();
        }
        queue.value = [];
        currentIndex.value = -1;
        playlistTitle.value = '';
        playing.value = false;
        loading.value = false;
        currentTime.value = 0;
        duration.value = 0;
        notice.value = '';
        pinnedCardId.value = '';
    }

    function reset() {
        clearQueue();
        playlistRequest.value = null;
    }

    return {
        queue,
        currentIndex,
        currentTrack,
        getMusicState,
        activeCardId,
        playlistTitle,
        playlistRequest,
        playing,
        loading,
        currentTime,
        duration,
        notice,
        allocateCardId,
        registerCard,
        unregisterCard,
        activateCard,
        isCardTrackCurrent,
        playTrack,
        clearQueue,
        loadPlaylist,
        togglePlay,
        pause,
        resume,
        next,
        prev,
        stop,
        seek,
        applyMusicAction,
        reset,
    };
}

export type MusicPlayerController = ReturnType<typeof createMusicPlayer>;

const sharedMusicPlayer = createMusicPlayer();

export function useMusicPlayer(): MusicPlayerController {
    return sharedMusicPlayer;
}

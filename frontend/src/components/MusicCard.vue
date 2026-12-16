<script setup lang="ts">
import InlineNotice from './InlineNotice.vue';
import {computed, onBeforeUnmount, ref, watch} from 'vue';
import {useMusicPlayer} from '../composables/useMusicPlayer.ts';
import {formatDurationSeconds} from '../ts/music.ts';
import type {MusicPayload, MusicTrack} from '../ts/music.ts';

const props = defineProps<{
    payload: MusicPayload;
    turnIndex?: number | null;
}>();

const player = useMusicPlayer();
const cardUid = player.allocateCardId();
const brokenCovers = ref<Set<string>>(new Set());

watch(
    [() => props.payload.tracks, () => props.turnIndex],
    ([tracks, turnIndex]) => {
        player.registerCard(cardUid, tracks.map(item => item.id), turnIndex);
    },
    {immediate: true},
);

onBeforeUnmount(() => {
    player.unregisterCard(cardUid);
});

const isSingleTrack = computed(() => props.payload.tracks.length === 1);
const singleTrack = computed(() => (props.payload.tracks.length === 1 ? props.payload.tracks[0] : null));

const listHeading = computed(() => {
    if (props.payload.playlist_title) return props.payload.playlist_title;
    return '本地音乐';
});

const hasActiveTrackInCard = computed(() => props.payload.tracks.some(item => isCurrentTrack(item)));

const maxDuration = computed(() => (player.duration.value > 0 ? player.duration.value : 1));

function isCurrentTrack(track: MusicTrack): boolean {
    return player.isCardTrackCurrent(cardUid, track.id);
}

function isPlayingTrack(track: MusicTrack): boolean {
    return isCurrentTrack(track) && player.playing.value;
}

function handlePlayOrToggle(track: MusicTrack) {
    if (isCurrentTrack(track)) {
        player.togglePlay();
    } else if (player.currentTrack.value?.id === track.id) {
        player.activateCard(cardUid);
        if (!player.playing.value) {
            player.resume();
        }
    } else {
        player.playTrack(track, props.payload.tracks, props.payload.playlist_title || '', cardUid);
    }
}

function handlePlayAll() {
    if (!props.payload.tracks.length) return;
    player.loadPlaylist(props.payload.tracks, props.payload.playlist_title || '', true, cardUid);
}

function markCoverBroken(trackId: string) {
    const next = new Set(brokenCovers.value);
    next.add(trackId);
    brokenCovers.value = next;
}

function onSeekInput(event: Event) {
    const value = Number((event.target as HTMLInputElement).value);
    if (Number.isFinite(value)) player.seek(value);
}
</script>

<template>
    <div v-if="payload.tracks.length > 0" class="music-card" :class="{'is-single': isSingleTrack}" @click.stop>
        <!-- 单曲极简卡片 -->
        <template v-if="singleTrack">
            <div class="music-single-main">
                <div class="music-cover music-cover-lg">
                    <img v-if="!brokenCovers.has(singleTrack.id)" :src="singleTrack.artwork_url"
                        :alt="singleTrack.title" @error="markCoverBroken(singleTrack.id)">
                    <span v-else class="music-cover-fallback" aria-hidden="true">♪</span>
                </div>
                <div class="music-meta">
                    <div class="music-title" :title="singleTrack.title">{{ singleTrack.title }}</div>
                    <div class="music-artist" :title="singleTrack.artist">{{ singleTrack.artist }}</div>
                </div>
                <button :id="`${cardUid}-add-0`" type="button" class="music-add" title="加入歌单"
                    :aria-label="`将 ${singleTrack.title} 加入歌单`"
                    @click.stop="player.playlistRequest.value = singleTrack">
                    <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8"
                        stroke-linecap="round" aria-hidden="true">
                        <path d="M10 4.5v11M4.5 10h11"/>
                    </svg>
                </button>
                <button type="button" class="music-play-circle"
                    :aria-label="isPlayingTrack(singleTrack) ? `暂停 ${singleTrack.title}` : `播放 ${singleTrack.title}`"
                    @click="handlePlayOrToggle(singleTrack)">
                    <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                        <path v-if="isPlayingTrack(singleTrack)" d="M5.5 4.5h3v11h-3zm6 0h3v11h-3z"/>
                        <path v-else d="M6.5 4.2v11.6L16 10z"/>
                    </svg>
                </button>
            </div>
            <div v-if="isCurrentTrack(singleTrack)" class="music-progress-bar">
                <span class="music-time">{{ formatDurationSeconds(player.currentTime.value) }}</span>
                <input type="range" class="music-range" aria-label="播放进度"
                    min="0" :max="maxDuration" step="0.2" :value="player.currentTime.value"
                    @input="onSeekInput">
                <span class="music-time">{{ formatDurationSeconds(player.duration.value) }}</span>
            </div>
            <InlineNotice v-if="isCurrentTrack(singleTrack) && player.notice.value" class="music-notice" kind="warning">{{ player.notice.value }}</InlineNotice>
        </template>

        <!-- 多曲目/歌单极简卡片 -->
        <template v-else>
            <div class="music-list-header">
                <span class="music-list-title">
                    {{ listHeading }}
                    <span v-if="payload.total && payload.total > payload.tracks.length" class="music-list-more">
                        （已展示 {{ payload.tracks.length }} / 共 {{ payload.total }} 首）
                    </span>
                </span>
                <button type="button" class="music-play-all-btn" @click="handlePlayAll">▶ 播放全部</button>
            </div>
            <div class="music-list">
                <div v-for="(track, index) in payload.tracks" :key="track.id" class="music-row"
                    :class="{'is-active': isCurrentTrack(track)}" @click="handlePlayOrToggle(track)">
                    <div class="music-cover music-cover-sm">
                        <img v-if="!brokenCovers.has(track.id)" :src="track.artwork_url"
                            :alt="track.title" @error="markCoverBroken(track.id)">
                        <span v-else class="music-cover-fallback" aria-hidden="true">♪</span>
                    </div>
                    <div class="music-meta">
                        <div class="music-title" :title="track.title">{{ track.title }}</div>
                        <div class="music-artist" :title="track.artist">{{ track.artist }}</div>
                    </div>
                    <button :id="`${cardUid}-add-${index}`" type="button" class="music-add" title="加入歌单"
                        :aria-label="`将 ${track.title} 加入歌单`"
                        @click.stop="player.playlistRequest.value = track">
                        <svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.8"
                            stroke-linecap="round" aria-hidden="true">
                            <path d="M10 4.5v11M4.5 10h11"/>
                        </svg>
                    </button>
                    <button type="button" class="music-row-play"
                        :aria-label="isPlayingTrack(track) ? `暂停 ${track.title}` : `播放 ${track.title}`"
                        @click.stop="handlePlayOrToggle(track)">
                        <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true">
                            <path v-if="isPlayingTrack(track)" d="M5.5 4.5h3v11h-3zm6 0h3v11h-3z"/>
                            <path v-else d="M6.5 4.2v11.6L16 10z"/>
                        </svg>
                    </button>
                </div>
            </div>
            <div v-if="hasActiveTrackInCard" class="music-list-footer">
                <div class="music-progress-bar">
                    <span class="music-time">{{ formatDurationSeconds(player.currentTime.value) }}</span>
                    <input type="range" class="music-range" aria-label="播放进度"
                        min="0" :max="maxDuration" step="0.2" :value="player.currentTime.value"
                        @input="onSeekInput">
                    <span class="music-time">{{ formatDurationSeconds(player.duration.value) }}</span>
                </div>
                <div class="music-mini-transport">
                    <button type="button" class="music-mini-btn" aria-label="上一首" @click="player.prev()">
                        <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true"><path d="M4.5 4.5h1.8v11H4.5zm11 0v11L7.5 10z"/></svg>
                    </button>
                    <button type="button" class="music-mini-btn" aria-label="下一首" @click="player.next()">
                        <svg viewBox="0 0 20 20" fill="currentColor" aria-hidden="true"><path d="M13.7 4.5h1.8v11h-1.8zM4.5 4.5v11L12.5 10z"/></svg>
                    </button>
                </div>
            </div>
            <p v-if="payload.total && payload.total > payload.tracks.length" class="music-list-hint">
                曲库共 {{ payload.total }} 首，可说歌名、歌手或“换一批”查看更多
            </p>
            <InlineNotice v-if="hasActiveTrackInCard && player.notice.value" class="music-notice" kind="warning">{{ player.notice.value }}</InlineNotice>
        </template>
    </div>
</template>

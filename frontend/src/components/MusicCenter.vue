<script setup lang="ts">
import InlineNotice from './InlineNotice.vue';
import DialogHeader from './DialogHeader.vue';
import {computed, onBeforeUnmount, ref, watch} from 'vue';
import {useMusicPlayer} from '../composables/useMusicPlayer.ts';
import {openDialog, resetDialog} from '../ts/dialogs.ts';
import type {ConfirmOptions, ShowAlert} from '../ts/dialogs.ts';
import {formatDurationSeconds} from '../ts/music.ts';
import type {MusicTrack} from '../ts/music.ts';
import {deletePlaylist, listPlaylists, savePlaylist, searchTracks, tracksPerPage} from '../ts/playlists.ts';
import type {Playlist} from '../ts/playlists.ts';

const props = defineProps<{
    showAlert: ShowAlert;
    confirmAction: (options: ConfirmOptions) => Promise<string | null>;
}>();
const player = useMusicPlayer();
const {currentTrack, currentTime, duration, playing, queue, currentIndex, playlistTitle, notice, mode, volume, muted} = player;
const modes = {list: '列表循环', single: '单曲循环', shuffle: '随机播放'};
const brokenCover = ref('');
const dialog = ref<HTMLDialogElement | null>(null);
const page = ref<'queue' | 'lists' | 'edit' | 'library'>('lists');
const playlists = ref<Playlist[]>([]);
const loaded = ref(false);
const incoming = ref<MusicTrack[]>([]);
const suggestedTitle = ref('');
const draft = ref<Playlist | null>(null);
const trackMap = computed(() => new Map(draft.value?.tracks.map(track => [track.id, track])));
const query = ref('');
const results = ref<MusicTrack[]>([]);
const offset = ref(0);
const total = ref(0);
const pending = ref<'read' | 'write' | null>(null);
const busy = computed(() => pending.value !== null);
const status = ref('');
let generation = 0;

const heading = computed(() => {
    if (page.value === 'queue') return '播放队列';
    if (page.value === 'edit') return draft.value?.id ? '编辑歌单' : '新建歌单';
    if (page.value === 'library') return '从本地曲库添加';
    return incoming.value.length ? '加入歌单' : '我的歌单';
});

function reset() {
    generation++;
    if (dialog.value) resetDialog(dialog.value);
    playlists.value = [];
    loaded.value = false;
    incoming.value = [];
    draft.value = null;
    suggestedTitle.value = query.value = status.value = brokenCover.value = '';
    results.value = [];
    total.value = offset.value = 0;
    pending.value = null;
    page.value = 'lists';
}

// 对话框关闭、账号切换后，迟到的响应不能再写回状态。
async function run<T>(operation: 'read' | 'write', request: () => Promise<T>, apply: (value: T) => void) {
    if (busy.value) return;
    const token = generation;
    pending.value = operation;
    status.value = '';
    try {
        const value = await request();
        if (token === generation) apply(value);
    } catch (error) {
        if (token === generation) props.showAlert(error instanceof Error && error.message
            ? error.message : '操作失败，请稍后重试', 'error');
    } finally {
        if (token === generation) pending.value = null;
    }
}

function showQueue() {
    page.value = 'queue';
    status.value = '';
    openDialog(dialog.value!);
}

function open(tracks: MusicTrack[] = [], title = '') {
    page.value = 'lists';
    incoming.value = [...tracks];
    suggestedTitle.value = title.slice(0, 60);
    playlists.value = [];
    loaded.value = false;
    openDialog(dialog.value!);
    return run('read', listPlaylists, items => {
        playlists.value = items;
        loaded.value = true;
    });
}

watch(player.playlistRequest, track => {
    if (track) {
        player.playlistRequest.value = null;
        void open([track]);
    }
});

function addTracks(tracks: MusicTrack[]) {
    const item = draft.value!;
    const ids = new Set(item.track_ids);
    for (const track of tracks) {
        if (ids.has(track.id)) continue;
        ids.add(track.id);
        item.track_ids.push(track.id);
        item.tracks.push(track);
    }
}

function edit(item?: Playlist) {
    draft.value = item ? {...item, track_ids: [...item.track_ids], tracks: [...item.tracks]} : {
        id: '', title: suggestedTitle.value, revision: 0, track_ids: [], tracks: [],
    };
    addTracks(incoming.value);
    status.value = '';
    page.value = 'edit';
}

function move(index: number, step: number) {
    const ids = draft.value!.track_ids;
    ids.splice(index + step, 0, ...ids.splice(index, 1));
}

function save() {
    const item = draft.value!;
    return run('write', () => savePlaylist(item), saved => {
        playlists.value = [saved, ...playlists.value.filter(entry => entry.id !== saved.id)];
        page.value = 'lists';
        status.value = `已保存「${saved.title}」`;
        incoming.value = [];
        suggestedTitle.value = '';
        draft.value = null;
    });
}

async function remove(item: Playlist) {
    const token = generation;
    const confirmed = await props.confirmAction({
        title: '确认删除歌单？', description: `「${item.title}」将被删除，本地音频文件和播放队列会保留。`,
        action: '删除歌单', destructive: true,
    });
    if (confirmed === null || token !== generation) return;
    await run('write', () => deletePlaylist(item), () => {
        playlists.value = playlists.value.filter(entry => entry.id !== item.id);
        status.value = '已删除歌单';
    });
}

function play(item: Playlist) {
    if (!item.tracks.length) return;
    player.loadPlaylist(item.tracks, item.title);
    reset();
}

function openLibrary() {
    query.value = '';
    return search();
}

function search(start = 0) {
    page.value = 'library';
    results.value = [];
    total.value = 0;
    return run('read', () => searchTracks(query.value.trim(), start), data => {
        results.value = data.tracks;
        offset.value = start;
        total.value = data.total;
    });
}

function back() {
    if (page.value === 'library') page.value = 'edit';
    else {
        page.value = 'lists';
        draft.value = null;
    }
    status.value = '';
}

function valueOfInput(event: Event) {
    return Number((event.target as HTMLInputElement).value);
}

onBeforeUnmount(reset);
defineExpose({open, reset});
</script>

<template>
    <section v-if="currentTrack" id="music-mini" aria-label="迷你播放器">
        <button class="music-now" type="button" title="查看播放队列" @click="showQueue">
            <span class="music-cover music-cover-sm">
                <img v-if="brokenCover !== currentTrack.id" :src="currentTrack.artwork_url" alt=""
                    @error="brokenCover = currentTrack.id">
                <span v-else aria-hidden="true">♪</span>
            </span>
            <span class="music-meta">
                <span class="music-title">{{ currentTrack.title }}</span>
                <span class="music-artist">{{ currentTrack.artist }}</span>
            </span>
        </button>
        <div class="music-transport">
            <button id="music-prev" type="button" aria-label="上一首" title="上一首" @click="player.prev(false)">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 5h2v14H5zm14 0v14L8 12z"/></svg>
            </button>
            <button id="music-toggle" type="button" :aria-label="playing ? '暂停' : '播放'" @click="player.togglePlay">
                <svg viewBox="0 0 24 24" aria-hidden="true">
                    <path :d="playing ? 'M6 5h4v14H6zm8 0h4v14h-4z' : 'M7 4v16l13-8z'"/>
                </svg>
            </button>
            <button id="music-next" type="button" aria-label="下一首" title="下一首" @click="player.next">
                <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M17 5h2v14h-2zM5 5v14l11-7z"/></svg>
            </button>
        </div>
        <div class="music-scrubber">
            <span class="music-time">{{ formatDurationSeconds(currentTime) }}</span>
            <input id="music-seek" type="range" min="0" :max="duration || 1" step="0.2" :disabled="!duration"
                :value="currentTime" aria-label="播放进度" @input="player.seek(valueOfInput($event))">
            <span class="music-time">{{ formatDurationSeconds(duration) }}</span>
        </div>
        <button id="music-queue" type="button" aria-label="播放队列和歌单" title="播放队列和歌单" @click="showQueue">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M3 5h17v2H3zm0 6h10v2H3zm0 6h10v2H3zm13-7v10l7-5z"/></svg>
            {{ queue.length }}
        </button>
        <button id="music-dismiss" type="button" aria-label="关闭播放器并清空队列" title="关闭播放器并清空队列"
            @click="player.clearQueue">×</button>
        <InlineNotice v-if="notice" class="music-notice" kind="warning">{{ notice }}</InlineNotice>
    </section>

    <dialog ref="dialog" id="music-dialog" class="app-dialog" aria-labelledby="music-heading" :aria-busy="busy"
        @cancel.prevent="pending !== 'write' && reset()">
        <DialogHeader title-id="music-heading" :title="heading" close-id="music-close"
            :disabled="pending === 'write'" autofocus @close="reset">
            <template #leading>
                <button v-if="page === 'edit' || page === 'library'" id="playlist-back" type="button"
                    class="ui-link" :disabled="busy" @click="back">返回</button>
            </template>
            <button v-if="page === 'queue'" class="ui-link" type="button" @click="open()">我的歌单</button>
            <button v-else-if="page === 'lists' && queue.length" class="ui-link" type="button"
                :disabled="busy" @click="showQueue">播放队列</button>
        </DialogHeader>
        <div class="music-panel">
            <p v-if="busy" class="music-status" role="status">{{ pending === 'write' ? '正在提交…' : '正在读取…' }}</p>
            <InlineNotice v-else-if="status" kind="success">{{ status }}</InlineNotice>
            <template v-if="page === 'queue'">
                <div class="music-actions">
                    <button id="music-mode" type="button" title="切换播放模式" @click="player.cycleMode">
                        {{ modes[mode] }}
                    </button>
                    <button type="button" @click="player.toggleMute">{{ muted ? '取消静音' : '静音' }}</button>
                    <input type="range" aria-label="音量" min="0" max="1" step="0.01" :value="muted ? 0 : volume"
                        @input="player.setVolume(valueOfInput($event))">
                </div>
                <ol class="music-items" aria-label="当前队列">
                    <li v-for="(track, index) in queue" :key="track.id" :class="{current: currentIndex === index}">
                        <button class="music-item-name" type="button"
                            @click="currentIndex === index ? player.togglePlay() : player.playTrack(track)">
                            {{ currentIndex === index && playing ? '❚❚' : '▶' }} {{ track.title }}
                            <small>{{ track.artist }}</small>
                        </button>
                        <button :id="`music-remove-${index}`" type="button" :aria-label="`从队列移除 ${track.title}`"
                            @click="player.removeFromQueue(index)">移除</button>
                    </li>
                </ol>
                <p v-if="!queue.length" class="music-empty">队列为空，可从我的歌单选择音乐。</p>
                <footer v-else>
                    <span>{{ playlistTitle || '当前队列' }} · {{ queue.length }} 首</span>
                    <button id="music-save-queue" class="ui-button ui-primary" type="button"
                        @click="open(queue, playlistTitle)">保存当前队列</button>
                </footer>
            </template>
            <template v-else-if="page === 'lists'">
                <div v-if="loaded" class="music-actions">
                    <button id="playlist-new" class="ui-button ui-primary" type="button" :disabled="busy"
                        @click="edit()">＋ 新建歌单</button>
                    <button v-if="queue.length && !incoming.length" type="button" :disabled="busy"
                        @click="open(queue, playlistTitle)">保存当前队列</button>
                </div>
                <p v-if="!busy && !loaded" class="music-empty">
                    未能读取歌单。<button id="playlist-retry" type="button" @click="open(incoming, suggestedTitle)">重试</button>
                </p>
                <p v-else-if="incoming.length" class="music-status">
                    将{{ incoming.length === 1 ? `《${incoming[0].title}》` : ` ${incoming.length} 首歌` }}加入新歌单或已有歌单，重复曲目自动跳过。
                </p>
                <p v-else-if="loaded && !playlists.length" class="music-empty">还没有歌单。新建后可从本地曲库或聊天卡片添加歌曲。</p>
                <ul class="music-items">
                    <li v-for="item in playlists" :key="item.id">
                        <button class="music-item-name" type="button" :disabled="busy" @click="edit(item)">
                            {{ item.title }}
                            <small>{{ item.track_ids.length }} 首<template v-if="item.tracks.length < item.track_ids.length">
                                · {{ item.track_ids.length - item.tracks.length }} 首已失效，播放时跳过</template></small>
                        </button>
                        <button v-if="!incoming.length" :id="`playlist-play-${item.id}`" type="button"
                            :disabled="busy || !item.tracks.length" @click="play(item)">播放</button>
                        <button :id="`playlist-edit-${item.id}`" type="button" :disabled="busy"
                            @click="edit(item)">{{ incoming.length ? '加入' : '编辑' }}</button>
                        <button v-if="!incoming.length" :id="`playlist-delete-${item.id}`" type="button" class="music-delete"
                            :disabled="busy" @click="remove(item)">删除</button>
                    </li>
                </ul>
            </template>
            <template v-else-if="page === 'edit' && draft">
                <input id="playlist-title" class="ui-field" v-model="draft.title" type="text" placeholder="歌单名称" maxlength="60"
                    aria-label="歌单名称" autocomplete="off" :disabled="busy">
                <div class="music-actions">
                    <button id="playlist-library" type="button" :disabled="busy" @click="openLibrary">＋ 从曲库添加</button>
                    <button v-if="queue.length" type="button" :disabled="busy" @click="addTracks(queue)">＋ 当前队列</button>
                </div>
                <ol class="music-items" aria-label="歌单曲目">
                    <li v-for="(id, index) in draft.track_ids" :key="id">
                        <span class="music-item-name">
                            {{ index + 1 }}. {{ trackMap.get(id)?.title || '曲目已失效' }}
                            <small>{{ trackMap.get(id)?.artist || '文件已移动或删除' }}</small>
                        </span>
                        <button :id="`playlist-up-${index}`" type="button" :disabled="busy || index === 0"
                            :aria-label="`上移第 ${index + 1} 首`" @click="move(index, -1)">↑</button>
                        <button :id="`playlist-down-${index}`" type="button" :disabled="busy || index === draft.track_ids.length - 1"
                            :aria-label="`下移第 ${index + 1} 首`" @click="move(index, 1)">↓</button>
                        <button :id="`playlist-remove-${index}`" type="button" :disabled="busy"
                            :aria-label="`移除第 ${index + 1} 首`" @click="draft.track_ids.splice(index, 1)">移除</button>
                    </li>
                </ol>
                <footer>
                    <span>{{ draft.track_ids.length }} 首{{ draft.track_ids.length > 500 ? '，最多可保存 500 首' : '' }}</span>
                    <button id="playlist-save" type="button" class="ui-button ui-primary"
                        :disabled="busy || !draft.title.trim() || draft.track_ids.length > 500" @click="save">保存歌单</button>
                </footer>
            </template>
            <template v-else-if="page === 'library' && draft">
                <form class="music-actions" @submit.prevent="search()">
                    <input v-model="query" class="ui-field" type="search" aria-label="搜索本地曲库" placeholder="搜索歌曲或歌手"
                        maxlength="100" :disabled="busy">
                    <button type="submit" class="ui-button ui-primary" :disabled="busy">搜索</button>
                </form>
                <p v-if="!busy && !results.length" class="music-empty">没有找到可添加的本地歌曲。</p>
                <ul class="music-items">
                    <li v-for="(track, index) in results" :key="track.id">
                        <span class="music-item-name">{{ track.title }}<small>{{ track.artist }}</small></span>
                        <button :id="`playlist-add-${index}`" type="button" :disabled="draft.track_ids.includes(track.id)"
                            @click="addTracks([track])">{{ draft.track_ids.includes(track.id) ? '已添加' : '添加' }}</button>
                    </li>
                </ul>
                <footer>
                    <button v-if="total > tracksPerPage" type="button" :disabled="busy || !offset"
                        @click="search(offset - tracksPerPage)">上一页</button>
                    <button v-if="total > tracksPerPage" type="button" :disabled="busy || offset + tracksPerPage >= total"
                        @click="search(offset + tracksPerPage)">下一页</button>
                    <button type="button" class="ui-button ui-primary" :disabled="busy" @click="back">完成 · {{ draft.track_ids.length }} 首</button>
                </footer>
            </template>
        </div>
    </dialog>
</template>

<style src="../styles/music-center.css"></style>

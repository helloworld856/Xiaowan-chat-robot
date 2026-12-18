<script setup lang="ts">
import {computed, ref} from 'vue';
import AccountMenu from './components/AccountMenu.vue';
import AppDialogs from './components/AppDialogs.vue';
import AuthScreen from './components/AuthScreen.vue';
import ChatWorkspace from './components/ChatWorkspace.vue';
import MusicCenter from './components/MusicCenter.vue';
import ToolCenter from './components/ToolCenter.vue';
import UsageCenter from './components/UsageCenter.vue';
import ProfileDialog from './components/ProfileDialog.vue';
import SettingsDialog from './components/SettingsDialog.vue';
import SceneLayer from './components/SceneLayer.vue';
import {useMusicPlayer} from './composables/useMusicPlayer.ts';
import {useSession} from './composables/useSession.ts';
import {memoryDraftFor, panelCommands} from './ts/account_menu.ts';
import {AuthRequiredError, CancelledRequestError, getRequestGeneration, personaAPI} from './ts/api.ts';
import type {ProfileInfo} from './ts/api.ts';
import type {ConfirmOptions, ShowAlert} from './ts/dialogs.ts';
import type {PersonaInfo} from './ts/global_config.ts';
import {defaultPreferences, type Preferences} from './ts/preferences.ts';

const menu = ref<InstanceType<typeof AccountMenu> | null>(null);
const musicCenter = ref<InstanceType<typeof MusicCenter> | null>(null);
const toolCenter = ref<InstanceType<typeof ToolCenter> | null>(null);
const usageCenter = ref<InstanceType<typeof UsageCenter> | null>(null);
const dialogs = ref<InstanceType<typeof AppDialogs> | null>(null);
const authScreen = ref<InstanceType<typeof AuthScreen> | null>(null);
const chat = ref<InstanceType<typeof ChatWorkspace> | null>(null);
const settings = ref<InstanceType<typeof SettingsDialog> | null>(null);
const profileDialog = ref<InstanceType<typeof ProfileDialog> | null>(null);
const sceneLayer = ref<InstanceType<typeof SceneLayer> | null>(null);
const preferences = ref<Preferences>({...defaultPreferences});
const profile = ref<ProfileInfo | null>(null);
const persona = ref<PersonaInfo | null>(null);
const ready = ref(false);
const chatBusy = ref(false);
const clearingHistory = ref(false);

const musicPlayer = useMusicPlayer();
const session = useSession({onAuthenticated: initialize, onSignedOut: resetAccount, confirmAction, showAlert});
const {user, starting, sessionHidden, busy: sessionBusy, loggingOut} = session;
const isAdmin = computed(() => user.value?.role === 'admin');
const loading = computed(() => starting.value || (user.value !== null && !ready.value));

const openPanel = {
    music: () => musicCenter.value?.open(),
    tools: () => toolCenter.value?.open(),
    usage: () => usageCenter.value?.open('usage'),
    settings: () => settings.value?.open(),
};

function handleCommand(text: string) {
    if (!preferences.value.quick_commands && text.startsWith('/')) return false;
    const note = memoryDraftFor(text);
    if (note !== null) {
        settings.value?.openMemory(note);
        return true;
    }
    const panel = panelCommands.find(entry => entry.command === text);
    if (!panel) return sceneLayer.value?.trigger(text) ?? false;
    openPanel[panel.key]();
    return true;
}

function showAlert(...args: Parameters<ShowAlert>) {
    dialogs.value?.showAlert(...args);
}

function confirmAction(options: ConfirmOptions) {
    return dialogs.value?.confirmAction(options) ?? Promise.resolve(null);
}

function applyPreferences(saved: Preferences) {
    preferences.value = {...defaultPreferences, ...saved};
    document.documentElement.className = saved.theme;
}

async function loadPersona() {
    const generation = getRequestGeneration();
    const saved = await personaAPI();
    if (generation !== getRequestGeneration()) throw new CancelledRequestError();
    persona.value = saved;
    if (saved.BOT_NAME) document.title = saved.BOT_NAME;
}

async function initialize() {
    const generation = getRequestGeneration();
    ready.value = false;
    // 资料先于人设和历史加载，其他步骤失败时仍可初始化可用的部分。
    const steps = [
        {name: '个人资料', load: () => profileDialog.value!.load()},
        {name: '角色信息', load: loadPersona},
        {name: '应用设置', load: () => settings.value!.load()},
        {name: '会话列表', load: () => chat.value!.loadConversations()},
    ];
    const warnings: string[] = [];
    try {
        for (const step of steps) {
            if (generation !== getRequestGeneration()) return;
            try {
                await step.load();
            } catch (error) {
                if (generation !== getRequestGeneration() || error instanceof AuthRequiredError || error instanceof CancelledRequestError) return;
                console.warn(`${step.name}加载失败`, error);
                warnings.push(`${step.name}加载失败，请检查后端、网络或相关配置。`);
            }
        }
        if (generation === getRequestGeneration() && warnings.length) showAlert(warnings.join('\n'), 'warning');
    } finally {
        if (generation === getRequestGeneration()) ready.value = true;
    }
}

function resetAccount() {
    ready.value = false;
    chatBusy.value = false;
    clearingHistory.value = false;
    dialogs.value?.reset();
    menu.value?.reset();
    profileDialog.value?.reset();
    settings.value?.reset();
    chat.value?.reset();
    musicCenter.value?.reset();
    toolCenter.value?.reset();
    usageCenter.value?.reset();
    musicPlayer.reset();
    profile.value = null;
    persona.value = null;
    applyPreferences(defaultPreferences);
}
</script>

<template>
    <div id="loading" :class="{close: !loading}">
        <div class="typing-indicator">
            <div v-for="index in 3" :key="`circle-${index}`" class="typing-circle"></div>
            <div v-for="index in 3" :key="`shadow-${index}`" class="typing-shadow"></div>
        </div>
    </div>
    <AuthScreen v-if="!starting && !user && !sessionHidden" ref="authScreen" :session="session" />
    <div id="app-shell" :data-chat-font-size="preferences.chat_font_size"
        :hidden="!user || sessionHidden" :inert="!ready || sessionHidden || !user">
        <SceneLayer v-if="ready && user && !sessionHidden" ref="sceneLayer" :scene="preferences.scene" />
        <ChatWorkspace ref="chat" :ready="ready" :shortcut="preferences.send_shortcut" :profile="profile"
            :quick-commands="preferences.quick_commands" :handle-command="handleCommand"
            :persona="persona" :clearing-history="clearingHistory" :show-alert="showAlert"
            :confirm-action="confirmAction" @busy-change="chatBusy = $event">
            <template #music>
                <MusicCenter ref="musicCenter" :show-alert="showAlert" :confirm-action="confirmAction" />
            </template>
        </ChatWorkspace>
        <ToolCenter ref="toolCenter" :show-alert="showAlert" />
        <UsageCenter ref="usageCenter" :is-admin="isAdmin" :show-alert="showAlert" :confirm-action="confirmAction" />
        <AccountMenu ref="menu" :is-admin="isAdmin" :display-name="profile?.nickname ?? user?.username ?? ''" :logout-busy="sessionBusy" :logging-out="loggingOut"
            @music="openPanel.music" @tools="openPanel.tools" @usage="openPanel.usage" @admin="usageCenter?.open('admin')"
            @profile="profileDialog?.open()" @settings="openPanel.settings" @logout="session.logout()" />
        <ProfileDialog ref="profileDialog" :is-admin="isAdmin" :show-alert="showAlert" :confirm-action="confirmAction"
            @profile-change="profile = $event" @close="user && menu?.focus()" />
        <SettingsDialog ref="settings" :is-admin="isAdmin" :preferences="preferences" :chat-busy="chatBusy"
            :show-alert="showAlert" :confirm-action="confirmAction" @preferences-change="applyPreferences"
            @clearing-history="clearingHistory = $event" @history-cleared="chat?.clearHistory()" />
    </div>
    <div :hidden="sessionHidden">
        <AppDialogs ref="dialogs" @alert-closed="authScreen?.restoreFocus()" />
    </div>
</template>

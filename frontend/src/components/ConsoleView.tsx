import { useRef, useState, type ClipboardEvent, type DragEvent, type RefObject } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import {
  Bell,
  Brain,
  Check,
  Copy,
  FileText,
  Mail,
  MessageCircle,
  MessageSquarePlus,
  Minus,
  PanelRight,
  PanelTop,
  Paperclip,
  RefreshCw,
  Settings2,
  Smartphone,
  Square,
  Volume2,
  VolumeX,
  Wrench,
  X,
} from 'lucide-react';
import type {
  AppAlert,
  ConversationSummary,
  HealthResponse,
  LlmHealthResponse,
  ReminderNotification,
  StepResult,
} from '../api';
import { AutoGrowTextarea } from './AutoGrowTextarea';
import BlurText from './reactbits/BlurText/BlurText';
import { MicToggle } from './MicToggle';
import { ProviderAndModelControls } from './ModelPicker';
import { SpecularSendButton } from './SpecularSendButton';
import { StepBadge } from './StepBadge';
import { WorkspaceDrawer, type WorkspaceDrawerProps } from './WorkspaceDrawer';
import {
  AMICRO_EASE,
  QUICK_COMMANDS,
  formatBytesShort,
  formatTimeShort,
  getBridge,
  type PendingImageAttachment,
  type ProviderChoice,
  type UiMessage,
  type ViewMode,
  type VoicePreset,
} from '../types/app';

export interface ConsoleViewProps {
  morphClass: string;
  transparentMode: boolean;
  conversations: ConversationSummary[];
  activeConvId: number | null;
  onNewChat: () => void;
  onLoadConversation: (id: number) => void;
  health: HealthResponse | null;
  llmHealth: LlmHealthResponse | null;
  checkingPhone: boolean;
  onCheckConnectivity: () => void;
  editingPhoneUrl: boolean;
  onToggleEditingPhoneUrl: () => void;
  onCloseEditingPhoneUrl: () => void;
  phoneUrlDraft: string;
  onPhoneUrlDraftChange: (v: string) => void;
  smartKeyDraft: string;
  onSmartKeyDraftChange: (v: string) => void;
  onSaveAdvancedConfig: (e: React.FormEvent) => void;
  activeProvider: ProviderChoice;
  providerModels: string[];
  selectedModel: string;
  switchingProvider: boolean;
  onSelectProviderOrModel: (provider: ProviderChoice, modelId?: string) => void;
  activeBrainText: string;
  ttsVoice: string;
  voicePresets: VoicePreset[];
  onVoiceChange: (voiceId: string) => void;
  inputDevices: Array<{ id: string; label: string }>;
  inputDevice: string;
  onInputDeviceChange: (deviceId: string) => void;
  speakingId: string | null;
  onStopSpeaking: () => void;
  wakeEnabled: boolean;
  onToggleWakeWord: () => void;
  voiceOutput: boolean;
  onToggleVoiceOutput: () => void;
  onSwitchViewMode: (target: ViewMode) => void;
  drawerOpen: boolean;
  onToggleDrawer: () => void;
  unreadAlertCount: number;
  pendingRemindersCount: number;
  memoriesCount: number;
  activeReminderAlerts: ReminderNotification[];
  activeAppAlerts: AppAlert[];
  onDismissReminderAlert: (seq: number) => void;
  onOpenAlertSourceApp: (source: string) => void;
  onDismissAppAlertBanner: (id: number) => void;
  messages: UiMessage[];
  running: boolean;
  voiceProcessing: boolean;
  voiceStageMsg: string;
  liveStage: { agent: string; message: string } | null;
  liveModelUsed: string;
  liveReply: string;
  liveSteps: StepResult[];
  feedBottomRef: RefObject<HTMLDivElement | null>;
  copiedId: string | null;
  onCopyText: (text: string, id: string) => void;
  onSpeakText: (text: string, msgId?: string) => void;
  onStopRunning: () => void;
  voiceError: string | null;
  listening: boolean;
  onToggleVoice: () => void;
  input: string;
  onInputChange: (v: string) => void;
  onSend: (text?: string) => void;
  pendingImage: PendingImageAttachment | null;
  onAttachImage: (file: File) => void;
  onClearImage: () => void;
  onPasteImage: (e: ClipboardEvent) => void;
  workspaceDrawerProps: Omit<WorkspaceDrawerProps, 'open' | 'onClose'>;
}

export function ConsoleView({
  morphClass,
  transparentMode,
  conversations,
  activeConvId,
  onNewChat,
  onLoadConversation,
  health,
  llmHealth,
  checkingPhone,
  onCheckConnectivity,
  editingPhoneUrl,
  onToggleEditingPhoneUrl,
  onCloseEditingPhoneUrl,
  phoneUrlDraft,
  onPhoneUrlDraftChange,
  smartKeyDraft,
  onSmartKeyDraftChange,
  onSaveAdvancedConfig,
  activeProvider,
  providerModels,
  selectedModel,
  switchingProvider,
  onSelectProviderOrModel,
  activeBrainText,
  ttsVoice,
  voicePresets,
  onVoiceChange,
  inputDevices,
  inputDevice,
  onInputDeviceChange,
  speakingId,
  onStopSpeaking,
  wakeEnabled,
  onToggleWakeWord,
  voiceOutput,
  onToggleVoiceOutput,
  onSwitchViewMode,
  drawerOpen,
  onToggleDrawer,
  unreadAlertCount,
  pendingRemindersCount,
  memoriesCount,
  activeReminderAlerts,
  activeAppAlerts,
  onDismissReminderAlert,
  onOpenAlertSourceApp,
  onDismissAppAlertBanner,
  messages,
  running,
  voiceProcessing,
  voiceStageMsg,
  liveStage,
  liveModelUsed,
  liveReply,
  liveSteps,
  feedBottomRef,
  copiedId,
  onCopyText,
  onSpeakText,
  onStopRunning,
  voiceError,
  listening,
  onToggleVoice,
  input,
  onInputChange,
  onSend,
  pendingImage,
  onAttachImage,
  onClearImage,
  onPasteImage,
  workspaceDrawerProps,
}: ConsoleViewProps) {
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer?.files?.[0];
    if (file) {
      onAttachImage(file);
    }
  };

  return (
    <div
      onDragOver={e => {
        e.preventDefault();
        if (!dragOver) setDragOver(true);
      }}
      onDragLeave={e => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragOver(false);
      }}
      onDrop={handleDrop}
      className={`relative z-10 flex h-screen w-full overflow-hidden bg-[#121212] ${morphClass}`}
    >
      {/* Left Rail */}
      <aside className="hidden w-68 shrink-0 flex-col border-r border-white/[0.07] bg-[#141414] md:flex">
        <div className="flex items-center justify-between px-4 py-4">
          <div className="flex items-center gap-2.5">
            <img
              src="/logo.png"
              alt="Peter Pool"
              className="h-8 w-8 rounded-full object-cover ring-1 ring-white/15"
            />
            <div>
              <BlurText
                text="Peter Pool"
                trigger="load"
                animateBy="letters"
                delay={20}
                className="text-sm font-semibold tracking-[-0.015em] text-white"
              />
              <p className="text-[11px] text-neutral-500">Desktop Agent</p>
            </div>
          </div>
        </div>

        <div className="px-3 pb-3">
          <button
            type="button"
            onClick={onNewChat}
            className="btn-interactive flex w-full items-center justify-center gap-2 rounded-xl bg-white px-3 py-2 text-xs font-semibold text-black hover:bg-neutral-200"
          >
            <MessageSquarePlus className="h-3.5 w-3.5" />
            <span>New Chat</span>
          </button>
        </div>

        <div className="min-h-0 flex-1 overflow-y-auto px-3 py-1">
          <p className="mb-2 px-2 text-[11px] font-medium uppercase tracking-wider text-neutral-500">
            Sessions
          </p>
          {conversations.length === 0 ? (
            <p className="px-2 py-4 text-xs text-neutral-500">No sessions yet.</p>
          ) : (
            <div className="space-y-1">
              {conversations.map(c => {
                const active = c.id === activeConvId;
                return (
                  <button
                    key={c.id}
                    type="button"
                    onClick={() => onLoadConversation(c.id)}
                    className={`btn-interactive flex w-full flex-col rounded-xl px-3 py-2 text-left ${
                      active
                        ? 'bg-[#2a2a2a] text-white'
                        : 'text-neutral-400 hover:bg-white/[0.04] hover:text-neutral-200'
                    }`}
                  >
                    <span className="truncate text-xs font-medium">
                      {c.title || `Session #${c.id}`}
                    </span>
                    <span className="mt-0.5 text-[10px] text-neutral-500">
                      {formatTimeShort(c.updated_at)}
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className="border-t border-white/[0.07] p-3">
          <div className="rounded-2xl border border-white/[0.07] bg-[#161616] p-3 shadow-[0_4px_24px_-4px_rgba(0,0,0,0.5),inset_0_1px_0_0_rgba(255,255,255,0.06)]">
            <div className="mb-2 flex items-center justify-between">
              <span className="text-[11px] font-medium text-neutral-400">Active Brain</span>
              <div className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={onCheckConnectivity}
                  title={health ? 'Ping Note 9 & refresh models' : 'Backend offline — click to retry'}
                  className="rounded p-1 text-neutral-400 hover:bg-white/[0.06] hover:text-white"
                >
                  <Smartphone
                    className={`h-3.5 w-3.5 ${
                      checkingPhone
                        ? 'animate-pulse text-white'
                        : llmHealth?.reachable
                          ? 'text-emerald-400'
                          : 'text-neutral-500'
                    }`}
                  />
                </button>
                <button
                  type="button"
                  onClick={onToggleEditingPhoneUrl}
                  title="Endpoint & API key settings"
                  className="rounded p-1 text-neutral-400 hover:bg-white/[0.06] hover:text-white"
                >
                  <Settings2 className="h-3.5 w-3.5" />
                </button>
              </div>
            </div>
            <ProviderAndModelControls
              stacked
              activeProvider={activeProvider}
              providerModels={providerModels}
              selectedModel={selectedModel}
              switchingProvider={switchingProvider}
              onSelectProviderOrModel={onSelectProviderOrModel}
            />
            <div className="mt-2.5 border-t border-white/[0.06] pt-2.5">
              <label className="mb-1 flex items-center justify-between text-[10px] font-medium text-neutral-400">
                <span>Reply Voice</span>
                <span className="text-[9px] text-neutral-500">
                  {voicePresets.find(v => v.id === ttsVoice)?.style ?? 'Neural'}
                </span>
              </label>
              <select
                value={ttsVoice}
                onChange={e => onVoiceChange(e.target.value)}
                className="w-full rounded-xl border border-white/[0.08] bg-[#121212] px-2.5 py-1.5 text-[11px] text-neutral-200 focus:border-white/25 focus:outline-none"
              >
                {voicePresets.map(v => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
              </select>
            </div>
            {inputDevices.length > 0 && (
              <div className="mt-2.5 border-t border-white/[0.06] pt-2.5">
                <label className="mb-1 flex items-center justify-between text-[10px] font-medium text-neutral-400">
                  <span>Mic Input</span>
                  <span className="text-[9px] text-neutral-500">WASAPI</span>
                </label>
                <select
                  value={inputDevice}
                  onChange={e => onInputDeviceChange(e.target.value)}
                  className="w-full rounded-xl border border-white/[0.08] bg-[#121212] px-2.5 py-1.5 text-[11px] text-neutral-200 focus:border-white/25 focus:outline-none"
                >
                  {inputDevices.map(d => (
                    <option key={d.id || 'auto'} value={d.id}>
                      {d.label}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>
        </div>
      </aside>

      {/* Main Chat Stage */}
      <div className="relative flex min-w-0 flex-1 flex-col bg-[#121212]/90">
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-white/[0.07] px-5">
          <div className="flex min-w-0 items-center gap-2.5">
            <button
              type="button"
              onClick={onNewChat}
              className="btn-interactive flex items-center gap-1 rounded-full border border-white/[0.08] bg-[#161616] px-2.5 py-1 text-xs text-neutral-200 hover:bg-[#2a2a2a] md:hidden"
            >
              <MessageSquarePlus className="h-3.5 w-3.5" />
              <span>New</span>
            </button>
            <span className="truncate text-sm font-medium tracking-[-0.01em] text-white">
              {activeConvId ? `Session #${activeConvId}` : 'New Chat'}
            </span>
            <span className="hidden rounded-full border border-white/[0.07] bg-[#161616] px-2.5 py-0.5 font-mono text-[11px] text-neutral-400 sm:inline-block">
              {activeBrainText}
            </span>
          </div>

          <div className="flex items-center gap-2">
            {speakingId && (
              <button
                type="button"
                onClick={onStopSpeaking}
                title="Stop speech output"
                className="btn-interactive flex items-center gap-1.5 rounded-full border border-rose-500/40 bg-rose-500/15 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/25"
              >
                <Square className="h-3 w-3 fill-current" />
                <span>Stop Voice</span>
              </button>
            )}
            {transparentMode && Boolean(getBridge()?.toggle_wake_word) && (
              <button
                type="button"
                onClick={onToggleWakeWord}
                title="Toggle hands-free wake word ('Hey Peter' / 'Hey Jarvis')"
                className={`btn-interactive flex items-center gap-1.5 rounded-full border px-2.5 py-1.5 text-xs font-medium ${
                  wakeEnabled
                    ? 'border-emerald-500/35 bg-emerald-500/10 text-emerald-300 hover:bg-emerald-500/20'
                    : 'border-white/[0.07] bg-[#161616] text-neutral-400 hover:border-white/[0.18] hover:text-white'
                }`}
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    wakeEnabled ? 'bg-emerald-400' : 'bg-neutral-500'
                  }`}
                />
                <span className="hidden sm:inline">Hey Peter</span>
              </button>
            )}
            <select
              value={ttsVoice}
              onChange={e => onVoiceChange(e.target.value)}
              title="Choose spoken reply voice"
              className="hidden h-8 rounded-full border border-white/[0.07] bg-[#161616] px-2.5 text-[11px] font-medium text-neutral-300 hover:border-white/[0.18] focus:border-white/25 focus:outline-none lg:inline-block"
            >
              {voicePresets.map(v => (
                <option key={v.id} value={v.id}>
                  Voice: {v.label.split(' — ')[0]}
                </option>
              ))}
            </select>
            <button
              type="button"
              onClick={onToggleVoiceOutput}
              title="Toggle spoken voice replies"
              className={`btn-interactive flex h-8 w-8 items-center justify-center rounded-full border ${
                voiceOutput
                  ? 'border-white/25 bg-white text-black'
                  : 'border-white/[0.07] bg-[#161616] text-neutral-400 hover:text-white'
              }`}
            >
              {voiceOutput ? <Volume2 className="h-3.5 w-3.5" /> : <VolumeX className="h-3.5 w-3.5" />}
            </button>

            <button
              type="button"
              onClick={() => onSwitchViewMode('hud')}
              className="btn-interactive flex items-center gap-1.5 rounded-full border border-white/[0.07] bg-[#161616] px-3 py-1.5 text-xs font-medium text-neutral-300 hover:border-white/[0.18] hover:text-white"
            >
              <PanelTop className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Floating UI</span>
            </button>

            <button
              type="button"
              onClick={() => onSwitchViewMode('mini')}
              className="btn-interactive rounded-full border border-white/[0.07] bg-[#161616] px-3 py-1.5 text-xs font-medium text-neutral-300 hover:border-white/[0.18] hover:text-white"
            >
              Island
            </button>

            <button
              type="button"
              onClick={onToggleDrawer}
              className={`btn-interactive flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium ${
                drawerOpen
                  ? 'border-white/20 bg-[#2a2a2a] text-white'
                  : 'border-white/[0.07] bg-[#161616] text-neutral-300 hover:border-white/[0.18] hover:text-white'
              }`}
            >
              <PanelRight className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Workspace</span>
              <span className="rounded-full bg-white/10 px-1.5 text-[10px]">
                {unreadAlertCount + pendingRemindersCount + memoriesCount}
              </span>
            </button>

            {transparentMode && (
              <button
                type="button"
                onClick={() => getBridge()?.minimize_window?.()}
                title="Minimize to Taskbar"
                className="btn-interactive rounded-full border border-white/[0.07] bg-[#161616] p-1.5 text-neutral-400 hover:border-white/25 hover:text-white"
              >
                <Minus className="h-3.5 w-3.5" />
              </button>
            )}

            {transparentMode && (
              <button
                type="button"
                onClick={() => getBridge()?.hide_to_tray?.()}
                title="Close to System Tray"
                className="btn-interactive rounded-full border border-white/[0.07] bg-[#161616] p-1.5 text-neutral-400 hover:border-rose-500/40 hover:text-rose-400"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </header>

        {(activeReminderAlerts.length > 0 || activeAppAlerts.length > 0) && (
          <div className="shrink-0 space-y-1.5 border-b border-emerald-500/20 bg-emerald-950/30 px-5 py-2.5">
            {activeReminderAlerts.map(alert => (
              <div
                key={`console-rem-${alert.seq}`}
                className="mx-auto flex max-w-3xl items-center justify-between gap-3 text-xs"
              >
                <div className="flex min-w-0 items-center gap-2">
                  <Bell className="h-4 w-4 shrink-0 text-emerald-400" />
                  <span className="font-semibold text-emerald-300">Reminder:</span>
                  <span className="truncate font-medium text-white">{alert.title}</span>
                  <span className="hidden text-[11px] text-neutral-400 sm:inline">
                    ({formatTimeShort(alert.remind_at)})
                  </span>
                </div>
                <button
                  type="button"
                  onClick={() => onDismissReminderAlert(alert.seq)}
                  className="btn-interactive shrink-0 rounded-full border border-white/15 px-2.5 py-0.5 text-[11px] text-neutral-300 hover:bg-white/10 hover:text-white"
                >
                  Dismiss
                </button>
              </div>
            ))}
            {activeAppAlerts.map(alert => (
              <div
                key={`console-alert-${alert.id}`}
                className="mx-auto flex max-w-3xl items-center justify-between gap-3 text-xs"
              >
                <div className="flex min-w-0 items-center gap-2">
                  {alert.source === 'whatsapp' ? (
                    <MessageCircle className="h-4 w-4 shrink-0 text-emerald-400" />
                  ) : (
                    <Mail className="h-4 w-4 shrink-0 text-sky-400" />
                  )}
                  <span className="shrink-0 font-semibold capitalize text-neutral-200">
                    {alert.source}:
                  </span>
                  <span className="truncate font-medium text-white">
                    {alert.sender ? `${alert.sender} — ${alert.title}` : alert.title}
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => {
                      onOpenAlertSourceApp(alert.source);
                      onDismissAppAlertBanner(alert.id);
                    }}
                    className="btn-interactive rounded-full border border-white/15 px-2.5 py-0.5 text-[11px] text-neutral-200 hover:bg-white/10"
                  >
                    Open
                  </button>
                  <button
                    type="button"
                    onClick={() => onDismissAppAlertBanner(alert.id)}
                    className="btn-interactive rounded-full border border-white/15 px-2.5 py-0.5 text-[11px] text-neutral-300 hover:bg-white/10 hover:text-white"
                  >
                    Dismiss
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        <AnimatePresence>
          {editingPhoneUrl && (
            <motion.form
              initial={{ opacity: 0, y: -6 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -6 }}
              transition={{ duration: 0.16, ease: AMICRO_EASE }}
              onSubmit={onSaveAdvancedConfig}
              className="absolute bottom-20 left-4 z-30 flex w-80 flex-col gap-2.5 rounded-2xl border border-white/10 bg-[#161616] p-4 shadow-2xl"
            >
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-white">Connection Settings</span>
                <button
                  type="button"
                  onClick={onCloseEditingPhoneUrl}
                  className="text-neutral-400 hover:text-white"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
              <label className="text-[11px] text-neutral-400">
                Note 9 Server URL
                <input
                  type="text"
                  value={phoneUrlDraft}
                  onChange={e => onPhoneUrlDraftChange(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-white/[0.08] bg-[#0d0d0d] px-3 py-1.5 text-xs text-white focus:border-white/25 focus:outline-none"
                />
              </label>
              <label className="text-[11px] text-neutral-400">
                Override Smart API Key (optional)
                <input
                  type="password"
                  value={smartKeyDraft}
                  onChange={e => onSmartKeyDraftChange(e.target.value)}
                  placeholder="Uses .env key if empty"
                  className="mt-1 w-full rounded-xl border border-white/[0.08] bg-[#0d0d0d] px-3 py-1.5 text-xs text-white focus:border-white/25 focus:outline-none"
                />
              </label>
              <button
                type="submit"
                className="rounded-xl bg-white py-1.5 text-xs font-semibold text-black hover:bg-neutral-200"
              >
                Save
              </button>
            </motion.form>
          )}
        </AnimatePresence>

        {/* Message Feed */}
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto flex min-h-full max-w-3xl flex-col px-5 py-6">
            {messages.length === 0 && (
              <div className="my-auto flex flex-col items-center py-10 text-center">
                <img
                  src="/logo.png"
                  alt="Peter Pool"
                  className="mb-4 h-12 w-12 rounded-full object-cover ring-1 ring-white/15"
                />
                <h1 className="text-xl font-semibold tracking-[-0.019em] text-white">
                  How can I help on your PC?
                </h1>
                <p className="mt-1.5 max-w-md text-xs text-neutral-400">
                  Launch apps, auto-play YouTube or Spotify, write notes, send WhatsApp
                  messages, or manage reminders.
                </p>

                <div className="mt-6 grid w-full max-w-xl grid-cols-1 gap-2 sm:grid-cols-2">
                  {QUICK_COMMANDS.map(cmd => (
                    <button
                      key={cmd}
                      type="button"
                      disabled={running}
                      onClick={() => onSend(cmd)}
                      className="btn-interactive rounded-2xl border border-white/[0.07] bg-[#161616] px-4 py-3 text-left text-xs text-neutral-300 hover:border-white/[0.18] hover:text-white"
                    >
                      {cmd}
                    </button>
                  ))}
                </div>
              </div>
            )}

            <div className="space-y-4">
              {messages.map(msg => (
                <div
                  key={msg.id}
                  className={`ui-enter flex flex-col gap-2 ${
                    msg.role === 'user' ? 'items-end' : 'items-start'
                  }`}
                >
                  <div
                    className={`max-w-[86%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                      msg.role === 'user'
                        ? 'bg-[#2a2a2a] text-white'
                        : msg.error
                          ? 'border border-rose-500/30 bg-rose-500/10 text-rose-200'
                          : 'border border-white/[0.07] bg-[#161616] text-neutral-100 shadow-[0_4px_24px_-4px_rgba(0,0,0,0.4)]'
                    }`}
                  >
                    {msg.role === 'assistant' && msg.modelUsed && (
                      <div className="mb-1.5">
                        <span className="rounded-full bg-white/[0.06] px-2 py-0.5 font-mono text-[10px] text-neutral-400">
                          {msg.modelUsed}
                        </span>
                      </div>
                    )}
                    {msg.role === 'user' && msg.imageUrl && (
                      <div className="mb-2">
                        <img
                          src={msg.imageUrl}
                          alt={msg.imageName || 'Uploaded image'}
                          className="max-h-48 rounded-xl border border-white/10 object-contain"
                        />
                      </div>
                    )}
                    {msg.role === 'user' && msg.fileName && (
                      <div className="mb-2 inline-flex items-center gap-2 rounded-xl border border-white/15 bg-black/25 px-2.5 py-1.5 text-xs text-neutral-200">
                        <FileText className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                        <span className="font-medium">{msg.fileName}</span>
                        {typeof msg.fileSize === 'number' && msg.fileSize > 0 && (
                          <span className="text-[10px] text-neutral-400">
                            {formatBytesShort(msg.fileSize)}
                          </span>
                        )}
                      </div>
                    )}
                    <div className="flex items-start gap-2.5">
                      <p className="flex-1 whitespace-pre-wrap">{msg.content}</p>
                      <div className="mt-0.5 flex shrink-0 items-center gap-1">
                        <button
                          type="button"
                          onClick={() => onCopyText(msg.content, `copy-${msg.id}`)}
                          className="btn-interactive rounded-lg p-1 text-neutral-400 hover:bg-white/[0.08] hover:text-white"
                          title={msg.role === 'user' ? 'Copy input message' : 'Copy reply'}
                        >
                          {copiedId === `copy-${msg.id}` ? (
                            <Check className="h-3.5 w-3.5 text-emerald-400" />
                          ) : (
                            <Copy className="h-3.5 w-3.5" />
                          )}
                        </button>
                        {msg.role === 'assistant' && !msg.error && (
                          <button
                            type="button"
                            onClick={() => onSpeakText(msg.content, `msg-${msg.id}`)}
                            className={`btn-interactive rounded-lg p-1 ${
                              speakingId === `msg-${msg.id}`
                                ? 'bg-rose-500/20 text-rose-300 hover:bg-rose-500/30'
                                : 'text-neutral-500 hover:bg-white/[0.06] hover:text-white'
                            }`}
                            title={speakingId === `msg-${msg.id}` ? 'Stop speaking' : 'Speak reply'}
                          >
                            {speakingId === `msg-${msg.id}` ? (
                              <Square className="h-3.5 w-3.5 fill-current" />
                            ) : (
                              <Volume2 className="h-3.5 w-3.5" />
                            )}
                          </button>
                        )}
                      </div>
                    </div>
                  </div>

                  {msg.savedMemory && (
                    <div className="flex items-center gap-1.5 rounded-xl border border-white/[0.07] bg-[#161616] px-3 py-1 text-xs text-neutral-300">
                      <Brain className="h-3.5 w-3.5 text-neutral-400" />
                      <span>
                        Saved [{msg.savedMemory.category}]: <strong>{msg.savedMemory.key}</strong> ={' '}
                        {msg.savedMemory.value}
                      </span>
                    </div>
                  )}

                  {msg.steps && msg.steps.length > 0 && (
                    <div className="w-full max-w-[86%] space-y-1.5 rounded-2xl border border-white/[0.07] bg-[#161616] p-3">
                      <div className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider text-neutral-500">
                        <Wrench className="h-3 w-3" />
                        Executed ({msg.steps.length})
                      </div>
                      {msg.steps.map((step, idx) => (
                        <StepBadge key={`${msg.id}-step-${idx}`} step={step} />
                      ))}
                    </div>
                  )}
                </div>
              ))}

              {(running || voiceProcessing) && (
                <div className="ui-enter space-y-2 rounded-2xl border border-white/[0.07] bg-[#161616] px-4 py-3 text-xs">
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-2">
                      <RefreshCw className="h-3.5 w-3.5 animate-spin text-white" />
                      <span className="rounded bg-white/[0.08] px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase text-neutral-200">
                        {liveStage?.agent ?? (voiceProcessing ? 'voice' : 'agent')}
                      </span>
                      <span className="text-neutral-400">
                        {liveStage?.message ?? (voiceStageMsg || 'Running...')}
                      </span>
                    </div>
                    <button
                      type="button"
                      onClick={onStopRunning}
                      className="rounded-lg bg-rose-500/20 px-2.5 py-1 text-[11px] font-medium text-rose-200 hover:bg-rose-500/30"
                    >
                      Stop
                    </button>
                  </div>
                  {liveReply && (
                    <div className="rounded-xl border border-white/[0.06] bg-[#121212] px-3.5 py-2.5 text-sm leading-relaxed text-neutral-100">
                      {liveModelUsed && (
                        <div className="mb-1">
                          <span className="rounded-full bg-white/[0.06] px-2 py-0.5 font-mono text-[10px] text-neutral-400">
                            {liveModelUsed}
                          </span>
                        </div>
                      )}
                      <p className="whitespace-pre-wrap">
                        {liveReply}
                        <span className="ml-1 inline-block h-3.5 w-1.5 animate-pulse rounded-sm bg-emerald-400 align-middle" />
                      </p>
                    </div>
                  )}
                  {liveSteps.length > 0 && (
                    <div className="space-y-1.5">
                      {liveSteps.map((step, idx) => (
                        <StepBadge key={`live-${idx}`} step={step} />
                      ))}
                    </div>
                  )}
                </div>
              )}

              <div ref={feedBottomRef} />
            </div>
          </div>
        </div>

        {/* Bottom Composer */}
        <div className="shrink-0 px-5 pb-5 pt-2">
          <form
            onSubmit={e => {
              e.preventDefault();
              onSend();
            }}
            className={`mx-auto max-w-3xl rounded-2xl border bg-[#161616] p-2.5 shadow-[0_4px_24px_-4px_rgba(0,0,0,0.5),inset_0_1px_0_0_rgba(255,255,255,0.06)] ${
              dragOver ? 'border-emerald-400/70' : 'border-white/[0.09]'
            }`}
          >
            {voiceError && <p className="mb-2 px-2 text-xs text-amber-300">{voiceError}</p>}
            {pendingImage && (
              <div className="mb-2 flex items-center justify-between gap-2 rounded-xl border border-white/[0.08] bg-[#121212] px-2.5 py-1.5 text-xs">
                <div className="flex min-w-0 items-center gap-2.5">
                  {pendingImage.kind === 'image' && pendingImage.previewUrl ? (
                    <img
                      src={pendingImage.previewUrl}
                      alt={pendingImage.name}
                      className="h-9 w-9 shrink-0 rounded-lg object-cover ring-1 ring-white/15"
                    />
                  ) : (
                    <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-white/[0.08] text-neutral-200 ring-1 ring-white/15">
                      <FileText className="h-4 w-4" />
                    </div>
                  )}
                  <div className="min-w-0">
                    <p className="truncate font-medium text-neutral-100">{pendingImage.name}</p>
                    <p className="text-[10px] text-emerald-400">
                      {pendingImage.kind === 'image'
                        ? 'Image ready for OCR & vision'
                        : `${formatBytesShort(pendingImage.sizeBytes)} · File ready to read & analyze`}
                    </p>
                  </div>
                </div>
                <button
                  type="button"
                  onClick={onClearImage}
                  title="Remove attachment"
                  className="rounded-lg p-1 text-neutral-400 hover:bg-white/10 hover:text-white"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              </div>
            )}
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*,.txt,.md,.py,.js,.ts,.tsx,.jsx,.json,.yaml,.yml,.toml,.ini,.csv,.tsv,.log,.html,.css,.sql,.xml,.sh,.ps1,.bat,.java,.c,.cpp,.h,.cs,.go,.rs,.docx,.odt,.xlsx,.pptx,.pdf"
              className="hidden"
              onChange={e => {
                const f = e.target.files?.[0];
                if (f) onAttachImage(f);
                e.target.value = '';
              }}
            />
            <div className="flex items-end gap-2">
              <button
                type="button"
                onClick={onToggleVoice}
                title={listening ? 'Stop mic' : 'Speak command'}
                className={`btn-interactive flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border ${
                  listening
                    ? 'border-rose-500/60 bg-rose-500/20 text-rose-200'
                    : 'border-white/[0.07] bg-[#1e1e1e] text-neutral-300 hover:text-white'
                }`}
              >
                <MicToggle active={listening} size={16} color={listening ? '#fecdd3' : '#a5a5b0'} />
              </button>

              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                title="Upload file or screenshot (or drag & drop / paste image Ctrl+V)"
                className="btn-interactive flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border border-white/[0.07] bg-[#1e1e1e] text-neutral-300 hover:text-white"
              >
                <Paperclip className="h-4 w-4" />
              </button>

              <AutoGrowTextarea
                value={input}
                onChange={onInputChange}
                onPaste={onPasteImage}
                onSubmit={() => onSend()}
                minHeight={40}
                maxHeight={240}
                className="px-2 py-2"
                placeholder={
                  dragOver
                    ? 'Drop any file or screenshot anywhere here...'
                    : pendingImage
                      ? pendingImage.kind === 'image'
                        ? 'Ask about this image or press Run for OCR...'
                        : 'Ask about this file or press Run to explain...'
                      : listening
                        ? 'Listening... speak your command'
                        : 'Message Peter Pool, paste code/image (Ctrl+V), or drop any file...'
                }
              />

              <SpecularSendButton
                running={running || voiceProcessing}
                canSend={Boolean(input.trim() || pendingImage)}
                onStop={onStopRunning}
              />
            </div>
          </form>
        </div>
      </div>

      <WorkspaceDrawer
        open={drawerOpen}
        onClose={onToggleDrawer}
        {...workspaceDrawerProps}
      />
    </div>
  );
}

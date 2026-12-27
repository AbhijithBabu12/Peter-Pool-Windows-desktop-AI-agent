import { useRef, useState, type ClipboardEvent, type DragEvent, type RefObject } from 'react';
import {
  Bell,
  Check,
  Copy,
  FileText,
  LayoutGrid,
  Mail,
  MessageCircle,
  MessageSquarePlus,
  Minus,
  Paperclip,
  RefreshCw,
  Search,
  Square,
  Volume2,
  X,
} from 'lucide-react';
import type { AppAlert, ReminderNotification } from '../api';
import { AutoGrowTextarea } from './AutoGrowTextarea';
import { MicToggle } from './MicToggle';
import { ProviderAndModelControls } from './ModelPicker';
import { SpecularSendButton } from './SpecularSendButton';
import { StepBadge } from './StepBadge';
import {
  formatBytesShort,
  getBridge,
  type PendingImageAttachment,
  type ProviderChoice,
  type UiMessage,
  type ViewMode,
  type VoicePreset,
} from '../types/app';

export interface OverlayViewProps {
  floatingTransparent: boolean;
  transparentMode: boolean;
  morphClass: string;
  hudRootRef: RefObject<HTMLDivElement | null>;
  hudInputRef: RefObject<HTMLTextAreaElement | null>;
  activeProvider: ProviderChoice;
  providerModels: string[];
  selectedModel: string;
  switchingProvider: boolean;
  onSelectProviderOrModel: (provider: ProviderChoice, modelId?: string) => void;
  onSwitchViewMode: (target: ViewMode) => void;
  activeReminderAlerts: ReminderNotification[];
  activeAppAlerts: AppAlert[];
  onDismissReminderAlert: (seq: number) => void;
  onOpenAlertSourceApp: (source: string) => void;
  onDismissAppAlertBanner: (id: number) => void;
  input: string;
  onInputChange: (val: string) => void;
  onSend: (text?: string) => void;
  onStopRunning: () => void;
  listening: boolean;
  voiceProcessing: boolean;
  voiceStageMsg: string;
  voiceError: string | null;
  running: boolean;
  onToggleVoice: () => void;
  wakeEnabled: boolean;
  onToggleWakeWord: () => void;
  onNewChat: () => void;
  liveStage: { agent: string; message: string } | null;
  liveModelUsed: string;
  liveReply: string;
  latestUserMsg?: UiMessage;
  latestAssistantMsg?: UiMessage;
  copiedId: string | null;
  onCopyText: (text: string, id: string) => void;
  speakingId: string | null;
  onSpeakText: (text: string, msgId?: string) => void;
  ttsVoice: string;
  voicePresets: VoicePreset[];
  onVoiceChange: (voiceId: string) => void;
  pendingImage: PendingImageAttachment | null;
  onAttachImage: (file: File) => void;
  onClearImage: () => void;
  onPasteImage: (e: ClipboardEvent) => void;
}

export function OverlayView({
  floatingTransparent,
  transparentMode,
  morphClass,
  hudRootRef,
  hudInputRef,
  activeProvider,
  providerModels,
  selectedModel,
  switchingProvider,
  onSelectProviderOrModel,
  onSwitchViewMode,
  activeReminderAlerts,
  activeAppAlerts,
  onDismissReminderAlert,
  onOpenAlertSourceApp,
  onDismissAppAlertBanner,
  input,
  onInputChange,
  onSend,
  onStopRunning,
  listening,
  voiceProcessing,
  voiceStageMsg,
  voiceError,
  running,
  onToggleVoice,
  wakeEnabled,
  onToggleWakeWord,
  onNewChat,
  liveStage,
  liveModelUsed,
  liveReply,
  latestUserMsg,
  latestAssistantMsg,
  copiedId,
  onCopyText,
  speakingId,
  onSpeakText,
  ttsVoice,
  voicePresets,
  onVoiceChange,
  pendingImage,
  onAttachImage,
  onClearImage,
  onPasteImage,
}: OverlayViewProps) {
  const [dragOver, setDragOver] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer?.files?.[0];
    if (file) {
      onAttachImage(file);
      hudInputRef.current?.focus();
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
      className={`relative z-10 mx-auto flex flex-col overflow-hidden ${
        floatingTransparent
          ? 'w-full gap-0 bg-[#0b0b0b] p-0'
          : 'min-h-screen max-w-xl justify-center gap-3 p-6'
      }`}
    >
      <div
        ref={hudRootRef}
        className={`overflow-visible bg-[#101012] text-[#f0f0f0] ${
          floatingTransparent
            ? 'border border-white/[0.12]'
            : 'rounded-[28px] border border-white/[0.14] shadow-[0_24px_64px_-12px_rgba(0,0,0,0.75)]'
        } ${dragOver ? 'ring-1 ring-emerald-400/70' : ''} ${morphClass}`}
      >
        {/* Top Bar inside Dark Overlay (draggable in desktop overlay) */}
        <div className="pywebview-drag-region flex cursor-move flex-nowrap items-center justify-between gap-2 border-b border-white/[0.08] px-3.5 py-2">
          <ProviderAndModelControls
            stacked={false}
            activeProvider={activeProvider}
            providerModels={providerModels}
            selectedModel={selectedModel}
            switchingProvider={switchingProvider}
            onSelectProviderOrModel={onSelectProviderOrModel}
          />
          <div className="flex shrink-0 items-center gap-1.5">
            <button
              type="button"
              onClick={() => onSwitchViewMode('mini')}
              className="btn-interactive whitespace-nowrap rounded-full border border-white/[0.08] bg-[#161616] px-2.5 py-1 text-[11px] font-medium text-neutral-300 hover:border-white/20 hover:text-white"
            >
              Island
            </button>
            <button
              type="button"
              onClick={() => onSwitchViewMode('console')}
              className="btn-interactive whitespace-nowrap rounded-full border border-white/[0.08] bg-[#161616] px-2.5 py-1 text-[11px] font-medium text-neutral-300 hover:border-white/20 hover:text-white"
            >
              Full UI
            </button>
            {transparentMode && (
              <button
                type="button"
                onClick={() => getBridge()?.minimize_window?.()}
                title="Minimize to Taskbar"
                className="btn-interactive rounded-full border border-white/[0.08] bg-[#161616] p-1 text-neutral-400 hover:border-white/25 hover:text-white"
              >
                <Minus className="h-3.5 w-3.5" />
              </button>
            )}
            {transparentMode && (
              <button
                type="button"
                onClick={() => getBridge()?.hide_to_tray?.()}
                title="Close to System Tray"
                className="btn-interactive rounded-full border border-white/[0.08] bg-[#161616] p-1 text-neutral-400 hover:border-rose-500/40 hover:text-rose-400"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            )}
          </div>
        </div>

        {(activeReminderAlerts.length > 0 || activeAppAlerts.length > 0) && (
          <div className="space-y-1.5 border-b border-emerald-500/20 bg-emerald-950/30 px-4 py-2">
            {activeReminderAlerts.map(alert => (
              <div
                key={`hud-rem-${alert.seq}`}
                className="flex items-center justify-between gap-2 text-xs"
              >
                <div className="flex min-w-0 items-center gap-2">
                  <Bell className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  <span className="font-semibold text-emerald-300">Reminder:</span>
                  <span className="truncate text-white">{alert.title}</span>
                </div>
                <button
                  type="button"
                  onClick={() => onDismissReminderAlert(alert.seq)}
                  className="btn-interactive shrink-0 rounded-full border border-white/15 px-2 py-0.5 text-[10px] text-neutral-300 hover:bg-white/10 hover:text-white"
                >
                  Dismiss
                </button>
              </div>
            ))}
            {activeAppAlerts.map(alert => (
              <div
                key={`hud-alert-${alert.id}`}
                className="flex items-center justify-between gap-2 text-xs"
              >
                <div className="flex min-w-0 items-center gap-2">
                  {alert.source === 'whatsapp' ? (
                    <MessageCircle className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                  ) : (
                    <Mail className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                  )}
                  <span className="shrink-0 font-semibold capitalize text-neutral-200">
                    {alert.source}:
                  </span>
                  <span className="truncate text-white">
                    {alert.sender ? `${alert.sender} — ${alert.title}` : alert.title}
                  </span>
                </div>
                <div className="flex shrink-0 items-center gap-1">
                  <button
                    type="button"
                    onClick={() => {
                      onOpenAlertSourceApp(alert.source);
                      onDismissAppAlertBanner(alert.id);
                    }}
                    className="btn-interactive rounded-full border border-white/15 px-2 py-0.5 text-[10px] text-neutral-200 hover:bg-white/10"
                  >
                    Open
                  </button>
                  <button
                    type="button"
                    onClick={() => onDismissAppAlertBanner(alert.id)}
                    className="btn-interactive rounded-full border border-white/15 px-2 py-0.5 text-[10px] text-neutral-300 hover:bg-white/10 hover:text-white"
                  >
                    Dismiss
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}

        <div className="px-5 pb-3 pt-3">
          {pendingImage && (
            <div className="mb-2 flex items-center justify-between gap-2 rounded-xl border border-white/[0.08] bg-[#161618] px-2.5 py-1.5 text-xs">
              <div className="flex min-w-0 items-center gap-2">
                {pendingImage.kind === 'image' && pendingImage.previewUrl ? (
                  <img
                    src={pendingImage.previewUrl}
                    alt={pendingImage.name}
                    className="h-8 w-8 shrink-0 rounded-lg object-cover ring-1 ring-white/15"
                  />
                ) : (
                  <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-lg bg-white/[0.08] text-neutral-200 ring-1 ring-white/15">
                    <FileText className="h-4 w-4" />
                  </div>
                )}
                <div className="min-w-0">
                  <p className="truncate font-medium text-neutral-100">{pendingImage.name}</p>
                  <p className="text-[10px] text-emerald-400">
                    {pendingImage.kind === 'image'
                      ? 'Ready for OCR & vision'
                      : `${formatBytesShort(pendingImage.sizeBytes)} · File ready to analyze`}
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
          <form
            onSubmit={e => {
              e.preventDefault();
              onSend();
            }}
            className="flex items-end gap-2 rounded-2xl border border-white/[0.09] bg-[#141414] px-3 py-2"
          >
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
            <button
              type="button"
              onClick={() => fileInputRef.current?.click()}
              title="Upload file or screenshot (or paste Ctrl+V / drop)"
              className="btn-interactive mb-0.5 flex h-8 w-8 shrink-0 items-center justify-center rounded-xl text-neutral-400 hover:bg-white/[0.08] hover:text-white"
            >
              <Paperclip className="h-4 w-4" />
            </button>
            <AutoGrowTextarea
              ref={hudInputRef}
              value={input}
              onChange={onInputChange}
              onPaste={onPasteImage}
              onSubmit={() => onSend()}
              minHeight={36}
              maxHeight={180}
              className="py-1.5"
              placeholder={
                dragOver
                  ? 'Drop any file or screenshot here...'
                  : pendingImage
                    ? pendingImage.kind === 'image'
                      ? 'Ask about this image or press Run for OCR...'
                      : 'Ask about this file or press Run to explain...'
                    : listening
                      ? 'Listening... stops automatically when you pause'
                      : voiceProcessing
                        ? voiceStageMsg || 'Processing voice prompt...'
                        : 'Command, paste code/screenshot (Ctrl+V), or ask...'
              }
            />
            <div className="mb-0.5 shrink-0">
              <SpecularSendButton
                compact
                running={running || voiceProcessing}
                canSend={Boolean(input.trim() || pendingImage)}
                onStop={onStopRunning}
              />
            </div>
          </form>

          {voiceError && (
            <p className="mt-2 text-center text-xs text-rose-400">{voiceError}</p>
          )}
        </div>

        {/* Hairline Divider + Bottom Monochrome Dock */}
        <div className="border-t border-white/[0.08] bg-[#101010] px-4 py-2">
          <div
            className={`grid gap-2 ${
              transparentMode && Boolean(getBridge()?.toggle_wake_word)
                ? 'grid-cols-5'
                : 'grid-cols-4'
            }`}
          >
            <button
              type="button"
              onClick={() => hudInputRef.current?.focus()}
              className="btn-interactive flex flex-col items-center gap-1 rounded-2xl py-2 text-white hover:bg-white/[0.07]"
            >
              <Search className="h-4 w-4" />
              <span className="text-[11px] font-medium">Command</span>
            </button>

            <button
              type="button"
              onClick={onToggleVoice}
              className={`btn-interactive flex flex-col items-center gap-1 rounded-2xl py-2 ${
                listening
                  ? 'bg-white text-black'
                  : 'text-neutral-400 hover:bg-white/[0.07] hover:text-white'
              }`}
            >
              <MicToggle active={listening} size={16} color={listening ? '#000000' : '#a5a5b0'} />
              <span className="text-[11px] font-medium">Voice</span>
            </button>

            {transparentMode && Boolean(getBridge()?.toggle_wake_word) && (
              <button
                type="button"
                onClick={onToggleWakeWord}
                title="Toggle hands-free wake word ('Hey Peter' / 'Hey Jarvis')"
                className={`btn-interactive flex flex-col items-center gap-1 rounded-2xl py-2 ${
                  wakeEnabled
                    ? 'text-emerald-300 hover:bg-emerald-500/10'
                    : 'text-neutral-400 hover:bg-white/[0.07] hover:text-white'
                }`}
              >
                <span className="flex h-4 w-4 items-center justify-center">
                  <span
                    className={`h-2 w-2 rounded-full ${
                      wakeEnabled ? 'bg-emerald-400' : 'bg-neutral-500'
                    }`}
                  />
                </span>
                <span className="text-[11px] font-medium">Hey Peter</span>
              </button>
            )}

            <button
              type="button"
              onClick={onNewChat}
              className="btn-interactive flex flex-col items-center gap-1 rounded-2xl py-2 text-neutral-400 hover:bg-white/[0.07] hover:text-white"
            >
              <MessageSquarePlus className="h-4 w-4" />
              <span className="text-[11px] font-medium">New Chat</span>
            </button>

            <button
              type="button"
              onClick={() => onSwitchViewMode('console')}
              className="btn-interactive flex flex-col items-center gap-1 rounded-2xl py-2 text-neutral-400 hover:bg-white/[0.07] hover:text-white"
            >
              <LayoutGrid className="h-4 w-4" />
              <span className="text-[11px] font-medium">Console</span>
            </button>
          </div>
        </div>

        {/* Unified Status / Reply Section inside exact HUD bounds */}
        {(running || voiceProcessing) && (
          <div className="max-h-[210px] overflow-y-auto border-t border-white/[0.08] bg-[#111111] px-4 py-2.5 text-xs text-neutral-200">
            <div className="flex min-w-0 items-center gap-2">
              <RefreshCw className="h-3.5 w-3.5 shrink-0 animate-spin text-emerald-400" />
              <span className="shrink-0 rounded bg-white/10 px-1.5 py-0.5 font-mono text-[10px] font-semibold uppercase text-neutral-200">
                {liveStage?.agent ?? (voiceProcessing ? 'voice' : 'agent')}
              </span>
              <span className="truncate text-neutral-300">
                {liveModelUsed || liveStage?.message || voiceStageMsg || 'Running...'}
              </span>
            </div>
            {liveReply && (
              <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed text-neutral-100">
                {liveReply}
                <span className="ml-1 inline-block h-3.5 w-1.5 animate-pulse rounded-sm bg-emerald-400 align-middle" />
              </p>
            )}
          </div>
        )}

        {latestAssistantMsg && !running && !voiceProcessing && (
          <div
            className={`max-h-[210px] overflow-y-auto border-t border-white/[0.08] bg-[#0f0f0f] px-4 py-3 text-neutral-100 ${
              latestAssistantMsg.error ? 'bg-red-950/30' : ''
            }`}
          >
            {latestUserMsg && (
              <div className="mb-2 flex items-center justify-between gap-2 rounded-lg border border-white/[0.06] bg-[#161616] px-2.5 py-1.5 text-xs text-neutral-300">
                <span className="min-w-0 flex-1 truncate">
                  <span className="mr-1.5 text-neutral-500">You:</span>
                  {latestUserMsg.content}
                </span>
                <button
                  type="button"
                  onClick={() => onCopyText(latestUserMsg.content, `hud-in-${latestUserMsg.id}`)}
                  title="Copy input message"
                  className="btn-interactive shrink-0 rounded p-1 text-neutral-400 hover:bg-white/[0.08] hover:text-white"
                >
                  {copiedId === `hud-in-${latestUserMsg.id}` ? (
                    <Check className="h-3 w-3 text-emerald-400" />
                  ) : (
                    <Copy className="h-3 w-3" />
                  )}
                </button>
              </div>
            )}

            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0 flex-1">
                <div className="mb-1 flex flex-wrap items-center gap-1.5">
                  {latestAssistantMsg.modelUsed && (
                    <span className="inline-block rounded-full bg-white/10 px-2 py-0.5 font-mono text-[10px] text-neutral-300">
                      {latestAssistantMsg.modelUsed}
                    </span>
                  )}
                  <select
                    value={ttsVoice}
                    onChange={e => onVoiceChange(e.target.value)}
                    title="Choose spoken reply voice"
                    className="rounded-full border border-white/[0.08] bg-[#161616] px-2 py-0.5 text-[10px] text-neutral-300 focus:border-white/25 focus:outline-none"
                  >
                    {voicePresets.map(v => (
                      <option key={v.id} value={v.id}>
                        {v.label.split(' — ')[0]} ({v.style})
                      </option>
                    ))}
                  </select>
                </div>
                <p className="whitespace-pre-wrap text-sm leading-relaxed text-neutral-100">
                  {latestAssistantMsg.content}
                </p>
              </div>
              <div className="flex shrink-0 items-center gap-1">
                <button
                  type="button"
                  onClick={() => onCopyText(latestAssistantMsg.content, `hud-out-${latestAssistantMsg.id}`)}
                  title="Copy response"
                  className="btn-interactive rounded-lg border border-white/[0.08] p-1.5 text-neutral-400 hover:text-white"
                >
                  {copiedId === `hud-out-${latestAssistantMsg.id}` ? (
                    <Check className="h-3.5 w-3.5 text-emerald-400" />
                  ) : (
                    <Copy className="h-3.5 w-3.5" />
                  )}
                </button>
                <button
                  type="button"
                  onClick={() => onSpeakText(latestAssistantMsg.content, `hud-${latestAssistantMsg.id}`)}
                  title={speakingId === `hud-${latestAssistantMsg.id}` ? 'Stop speaking' : 'Speak response'}
                  className={`btn-interactive rounded-lg border p-1.5 ${
                    speakingId === `hud-${latestAssistantMsg.id}`
                      ? 'border-rose-500/50 bg-rose-500/20 text-rose-300'
                      : 'border-white/[0.08] text-neutral-400 hover:text-white'
                  }`}
                >
                  {speakingId === `hud-${latestAssistantMsg.id}` ? (
                    <Square className="h-3.5 w-3.5 fill-current" />
                  ) : (
                    <Volume2 className="h-3.5 w-3.5" />
                  )}
                </button>
              </div>
            </div>

            {latestAssistantMsg.steps && latestAssistantMsg.steps.length > 0 && (
              <div className="mt-2.5 space-y-1.5 border-t border-white/[0.07] pt-2.5">
                {latestAssistantMsg.steps.map((step, idx) => (
                  <StepBadge key={`hud-step-${idx}`} step={step} />
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

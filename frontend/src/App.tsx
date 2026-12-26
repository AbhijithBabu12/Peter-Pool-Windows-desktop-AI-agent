import { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, MotionConfig, motion, useReducedMotion } from 'motion/react';
import {
  ArrowUpRight,
  Bell,
  Brain,
  Check,
  CheckCircle2,
  ChevronDown,
  Clock,
  Copy,
  LayoutGrid,
  Loader2,
  Mail,
  MessageCircle,
  MessageSquarePlus,
  Minus,
  PanelRight,
  PanelTop,
  Plus,
  RefreshCw,
  Search,
  Settings2,
  ShieldAlert,
  Smartphone,
  Square,
  Trash2,
  Volume2,
  VolumeX,
  Wrench,
  X,
  XCircle,
} from 'lucide-react';

import {
  api,
  type AgentRunResponse,
  type AlertRule,
  type AlertWatcherStatus,
  type AppAlert,
  type ConversationMessage,
  type ConversationSummary,
  type HealthResponse,
  type LlmHealthResponse,
  type MemoryItem,
  type ModelConfigStatus,
  type ReminderItem,
  type ReminderNotification,
  type StepResult,
  type TaskItem,
} from './api';
import Aurora from './components/reactbits/Aurora/Aurora';
import BlurText from './components/reactbits/BlurText/BlurText';
import { MicToggle } from './components/MicToggle';
import SpecularButton from './components/reactbits/SpecularButton';

interface UiMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  intent?: string;
  modelUsed?: string;
  steps?: StepResult[];
  savedMemory?: MemoryItem | null;
  error?: boolean;
}

type RightTab = 'alerts' | 'reminders' | 'memories' | 'tasks';
type ViewMode = 'console' | 'hud' | 'mini';
type ProviderChoice = 'local' | 'groq' | 'gemini';

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((event: SpeechRecognitionResultEventLike) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

interface SpeechRecognitionResultEventLike {
  results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }>;
}

const QUICK_COMMANDS = [
  'What time is it and how is my battery?',
  'Open YouTube',
  'Play blinding lights on Spotify',
  'Open Notepad and write a short summary of Kakarot',
];

const FALLBACK_CATALOG: Record<string, string[]> = {
  local: ['qwen2.5-1.5b-q4_k_m.gguf'],
  groq: ['qwen/qwen3.8-27b', 'openai/gpt-oss-120b', 'openai/gpt-oss-20b', 'allam-2-7b'],
  gemini: ['gemini-3.1-flash-lite', 'gemini-3.5-flash', 'gemini-2.5-flash', 'gemini-2.5-pro'],
};

const AMICRO_EASE: [number, number, number, number] = [0.16, 1, 0.3, 1];
const AMICRO_EXIT: [number, number, number, number] = [0.25, 0.46, 0.45, 0.94];

function formatTimeShort(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

function getInitialViewMode(): ViewMode {
  if (typeof window === 'undefined') return 'console';
  const mode = new URLSearchParams(window.location.search).get('mode');
  if (mode === 'hud') return 'hud';
  if (mode === 'mini') return 'mini';
  return 'console';
}

function isTransparentQuery(): boolean {
  if (typeof window === 'undefined') return false;
  return new URLSearchParams(window.location.search).get('transparent') === '1';
}

interface PyWebViewBridge {
  set_mode?: (mode: string, expandedHeight?: boolean, contentHeight?: number) => void;
  set_hud_height?: (height: number) => void;
  sync_run_state?: (running: boolean, statusText: string) => void;
  hide_to_tray?: () => void;
  minimize_window?: () => void;
  toggle_native_voice?: () => Promise<{ recording?: boolean; error?: string }>;
  speak_native?: (
    text: string,
    msgId?: string,
  ) => Promise<{ speaking?: boolean; msg_id?: string | null; error?: string }>;
  stop_speaking_native?: () => Promise<{ speaking?: boolean }>;
  set_voice_output_pref?: (enabled: boolean) => Promise<{ voice_output?: boolean }>;
  set_tts_voice?: (voice: string) => Promise<{ tts_voice?: string }>;
  toggle_wake_word?: () => Promise<{ wake_enabled?: boolean; error?: string }>;
  get_voice_prefs?: () => Promise<{
    wake_enabled?: boolean;
    tts_voice?: string;
    wake_error?: string;
  }>;
}

function getBridge(): PyWebViewBridge | null {
  if (typeof window === 'undefined') return null;
  const w = window as unknown as { pywebview?: { api?: PyWebViewBridge } };
  return w.pywebview?.api ?? null;
}

function StepBadge({ step, light = false }: { step: StepResult; light?: boolean }) {
  const [expanded, setExpanded] = useState(false);

  const icon =
    step.status === 'success' ? (
      <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0 text-emerald-500" />
    ) : step.status === 'blocked' ? (
      <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-500" />
    ) : (
      <XCircle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-rose-500" />
    );

  const containerClass = light
    ? 'border-neutral-200 bg-neutral-50 text-neutral-900'
    : 'border-white/[0.08] bg-[#121212] text-neutral-200';

  const pillClass = light
    ? 'bg-neutral-200/80 text-neutral-700'
    : 'bg-white/[0.07] text-neutral-300';

  return (
    <div className={`rounded-xl border px-3 py-2 text-xs ${containerClass}`}>
      <button
        type="button"
        onClick={() => setExpanded(v => !v)}
        className="flex w-full items-start justify-between gap-2 text-left"
      >
        <div className="flex min-w-0 flex-1 items-start gap-2">
          {icon}
          <div className="min-w-0 flex-1">
            <div className="flex flex-wrap items-center gap-1.5 font-mono">
              <span className="font-semibold">{step.tool}</span>
              {Object.entries(step.arguments).map(([k, v]) => (
                <span
                  key={k}
                  className={`max-w-full break-all rounded px-1.5 py-0.5 text-[11px] ${pillClass}`}
                >
                  {k}: {typeof v === 'string' ? v : JSON.stringify(v)}
                </span>
              ))}
            </div>
          </div>
        </div>
        <span className="shrink-0 text-[10px] font-medium uppercase tracking-wider text-neutral-500">
          {expanded ? 'hide' : step.status}
        </span>
      </button>
      {expanded && (
        <pre
          className={`mt-2 overflow-x-auto rounded-lg p-2 font-mono text-[11px] ${
            light ? 'bg-neutral-900 text-neutral-100' : 'bg-black/60 text-neutral-300'
          }`}
        >
          {JSON.stringify(step.output, null, 2)}
        </pre>
      )}
    </div>
  );
}

interface SpecularSendButtonProps {
  running: boolean;
  canSend: boolean;
  onStop: () => void;
  compact?: boolean;
}

function SpecularSendButton({ running, canSend, onStop, compact = false }: SpecularSendButtonProps) {
  const prefersReducedMotion = Boolean(useReducedMotion());

  return (
    <SpecularButton
      type={running ? 'button' : 'submit'}
      onClick={running ? onStop : undefined}
      disabled={!running && !canSend}
      size={compact ? 'xs' : 'sm'}
      radius={999}
      tint={running ? '#4ade80' : '#ffffff'}
      tintOpacity={running ? 0.14 : 0.06}
      textColor="#f5f5f5"
      lineColor="#4ade80"
      baseColor={running ? '#22c55e' : '#3f3f46'}
      intensity={1.05}
      idleIntensity={0.4}
      shineSize={12}
      shineFade={36}
      thickness={1.25}
      glow={1}
      followMouse={!prefersReducedMotion}
      autoAnimate={running && !prefersReducedMotion}
      proximity={220}
      title={running ? 'Stop running task' : 'Run command'}
      className={compact ? '!h-8 shrink-0 !px-3.5 text-xs' : '!h-10 shrink-0 !px-4 text-xs'}
    >
      <AnimatePresence mode="wait" initial={false}>
        {running ? (
          <motion.span
            key="streaming"
            initial={{ opacity: 0, scale: 0.72 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0, scale: 0.72 }}
            transition={{ duration: 0.14, ease: AMICRO_EASE }}
            className="inline-flex items-center gap-1.5"
          >
            <Loader2
              className={`h-3.5 w-3.5 text-[#4ade80] ${prefersReducedMotion ? '' : 'animate-spin'}`}
            />
            <span>Stop</span>
          </motion.span>
        ) : (
          <motion.span
            key="send"
            initial={{ opacity: 0, scale: 0.72 }}
            animate={{ opacity: 1, scale: 1 }}
            exit={{ opacity: 0, scale: 0.72 }}
            transition={{ duration: 0.14, ease: AMICRO_EASE }}
            className="inline-flex items-center gap-1.5"
          >
            <ArrowUpRight className="h-3.5 w-3.5 text-[#4ade80]" />
            <span>Run</span>
          </motion.span>
        )}
      </AnimatePresence>
    </SpecularButton>
  );
}

interface ModelPickerProps {
  models: string[];
  value: string;
  disabled?: boolean;
  openUpward?: boolean;
  fullWidth?: boolean;
  maxMenuHeight?: number;
  onSelect: (modelId: string) => void;
}

function modelTag(modelId: string): string | null {
  const low = modelId.toLowerCase();
  if (low.includes('flash-lite')) return 'Fast';
  if (low.includes('pro') || low.includes('120b')) return 'High';
  if (low.includes('qwen3.8-27b') || low.includes('flash')) return 'Balanced';
  return null;
}

function ModelPicker({
  models,
  value,
  disabled = false,
  openUpward = false,
  fullWidth = false,
  maxMenuHeight = 220,
  onSelect,
}: ModelPickerProps) {
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState('');
  const wrapRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return undefined;
    const onDown = (e: MouseEvent) => {
      if (wrapRef.current && !wrapRef.current.contains(e.target as Node)) {
        setOpen(false);
      }
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  const filtered = filter.trim()
    ? models.filter(m => m.toLowerCase().includes(filter.trim().toLowerCase()))
    : models;

  return (
    <div ref={wrapRef} className={`relative ${fullWidth ? 'w-full' : 'shrink-0'}`}>
      <button
        type="button"
        disabled={disabled}
        onClick={() => {
          setOpen(v => !v);
          setFilter('');
        }}
        title={value || 'Select active model'}
        className={`btn-interactive flex items-center justify-between gap-2 border border-white/[0.09] bg-[#141417] text-neutral-100 hover:border-white/[0.2] hover:bg-[#1a1a1f] disabled:opacity-50 ${
          fullWidth
            ? 'w-full rounded-xl px-3 py-2 text-xs'
            : 'max-w-[148px] rounded-full px-2.5 py-1 text-[11px]'
        }`}
      >
        <span className="flex min-w-0 items-center gap-1.5">
          <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-[#4ade80]" />
          <span className="truncate font-medium">{value || models[0]}</span>
        </span>
        <ChevronDown
          className={`h-3.5 w-3.5 shrink-0 text-neutral-400 transition-transform duration-150 ${
            open ? 'rotate-180 text-white' : ''
          }`}
        />
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            initial={{ opacity: 0, y: openUpward ? 6 : -6, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: openUpward ? 6 : -6, scale: 0.97 }}
            transition={{ duration: 0.14, ease: AMICRO_EASE }}
            className={`absolute left-0 z-50 rounded-2xl border border-white/[0.12] bg-[#141418]/95 p-1.5 shadow-[0_18px_48px_-10px_rgba(0,0,0,0.85)] backdrop-blur-xl ${
              openUpward ? 'bottom-full mb-2 w-full min-w-[232px]' : 'top-full mt-1.5 w-64'
            }`}
          >
            {models.length > 7 && (
              <div className="mb-1 px-1">
                <input
                  type="text"
                  value={filter}
                  onChange={e => setFilter(e.target.value)}
                  placeholder="Filter models..."
                  autoFocus
                  className="w-full rounded-lg border border-white/[0.08] bg-[#0c0c0e] px-2.5 py-1 text-[11px] text-white placeholder-neutral-500 focus:border-white/25 focus:outline-none"
                />
              </div>
            )}
            <div
              style={{ maxHeight: `${maxMenuHeight}px` }}
              className="space-y-0.5 overflow-y-auto pr-0.5"
            >
              {filtered.length === 0 ? (
                <p className="px-2.5 py-2 text-[11px] text-neutral-500">No matching models</p>
              ) : (
                filtered.map(mid => {
                  const selected = mid === value;
                  const tag = modelTag(mid);
                  return (
                    <button
                      key={mid}
                      type="button"
                      onClick={() => {
                        onSelect(mid);
                        setOpen(false);
                      }}
                      className={`flex w-full items-center justify-between gap-2 rounded-xl px-2.5 py-1.5 text-left text-xs transition-colors ${
                        selected
                          ? 'bg-white/[0.1] text-white'
                          : 'text-neutral-300 hover:bg-white/[0.06] hover:text-white'
                      }`}
                    >
                      <span className="min-w-0 flex-1 truncate font-medium">{mid}</span>
                      <span className="flex shrink-0 items-center gap-1.5">
                        {tag && (
                          <span className="rounded-md bg-white/[0.06] px-1.5 py-0.5 text-[10px] text-neutral-400">
                            {tag}
                          </span>
                        )}
                        {selected && <Check className="h-3.5 w-3.5 text-[#4ade80]" />}
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

export function App() {
  const [viewMode, setViewMode] = useState<ViewMode>(getInitialViewMode);
  const [morphClass, setMorphClass] = useState<string>('');
  const [transparentMode] = useState<boolean>(isTransparentQuery);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const morphTimerRef = useRef<number | null>(null);

  const switchViewMode = useCallback(
    (target: ViewMode) => {
      if (morphTimerRef.current !== null) {
        window.clearTimeout(morphTimerRef.current);
        morphTimerRef.current = null;
      }
      if (target === viewMode) return;

      if (target === 'mini') {
        if (transparentMode) {
          getBridge()?.set_mode?.('mini', false, 0);
          return;
        }
        setViewMode('mini');
        return;
      }

      setViewMode(target);
      setMorphClass(target === 'console' ? 'pp-morph-expand-console' : 'pp-morph-expand-hud');
    },
    [transparentMode, viewMode],
  );

  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [llmHealth, setLlmHealth] = useState<LlmHealthResponse | null>(null);
  const [checkingPhone, setCheckingPhone] = useState(false);

  const [editingPhoneUrl, setEditingPhoneUrl] = useState(false);
  const [phoneUrlDraft, setPhoneUrlDraft] = useState('');
  const [modelConfig, setModelConfig] = useState<ModelConfigStatus | null>(null);
  const [catalog, setCatalog] = useState<Record<string, string[]>>(FALLBACK_CATALOG);
  const [providerDraft, setProviderDraft] = useState<ProviderChoice>('local');
  const [selectedModel, setSelectedModel] = useState('');
  const [smartKeyDraft, setSmartKeyDraft] = useState('');
  const [switchingProvider, setSwitchingProvider] = useState(false);

  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConvId, setActiveConvId] = useState<number | null>(null);
  const [messages, setMessages] = useState<UiMessage[]>([]);
  const [input, setInput] = useState('');
  const [running, setRunning] = useState(false);
  const [voiceProcessing, setVoiceProcessing] = useState(false);
  const [voiceStageMsg, setVoiceStageMsg] = useState('');
  const [liveStage, setLiveStage] = useState<{ agent: string; message: string } | null>(null);
  const [liveReply, setLiveReply] = useState('');
  const [liveModelUsed, setLiveModelUsed] = useState('');
  const [liveSteps, setLiveSteps] = useState<StepResult[]>([]);

  const [rightTab, setRightTab] = useState<RightTab>('alerts');
  const [reminders, setReminders] = useState<ReminderItem[]>([]);
  const [activeReminderAlerts, setActiveReminderAlerts] = useState<ReminderNotification[]>([]);
  const lastReminderSeqRef = useRef<number>(0);
  const [alerts, setAlerts] = useState<AppAlert[]>([]);
  const [unreadAlertCount, setUnreadAlertCount] = useState<number>(0);
  const [activeAppAlerts, setActiveAppAlerts] = useState<AppAlert[]>([]);
  const lastAppAlertSeqRef = useRef<number>(0);
  const [alertRules, setAlertRules] = useState<AlertRule[]>([]);
  const [watcherStatus, setWatcherStatus] = useState<AlertWatcherStatus | null>(null);
  const [alertFilter, setAlertFilter] = useState<'all' | 'whatsapp' | 'gmail'>('all');
  const [gmailEmailDraft, setGmailEmailDraft] = useState('');
  const [gmailPasswordDraft, setGmailPasswordDraft] = useState('');
  const [savingWatchers, setSavingWatchers] = useState(false);
  const [checkingAlerts, setCheckingAlerts] = useState(false);
  const [ruleSource, setRuleSource] = useState<'all' | 'whatsapp' | 'gmail'>('all');
  const [ruleType, setRuleType] = useState<'vip' | 'mute' | 'keyword'>('vip');
  const [rulePattern, setRulePattern] = useState('');
  const [memories, setMemories] = useState<MemoryItem[]>([]);
  const [tasks, setTasks] = useState<TaskItem[]>([]);

  const [voiceOutput, setVoiceOutput] = useState(false);
  const [wakeEnabled, setWakeEnabled] = useState(false);
  const [voicePresets, setVoicePresets] = useState<Array<{ id: string; label: string; style: string }>>([
    { id: 'en-US-AndrewNeural', label: 'Andrew — Natural Male (US)', style: 'Natural Assistant' },
    { id: 'en-GB-OliverNeural', label: 'Oliver — British Male (UK)', style: 'Jarvis / Butler' },
    { id: 'en-US-ChristopherNeural', label: 'Christopher — Deep Male (US)', style: 'Deep Narrator' },
    { id: 'en-US-AriaNeural', label: 'Aria — Expressive Female (US)', style: 'Dynamic' },
    { id: 'en-IN-PrabhatNeural', label: 'Prabhat — Indian Male (IN)', style: 'Natural IN' },
  ]);
  const [ttsVoice, setTtsVoice] = useState<string>(() => {
    try {
      return localStorage.getItem('pp_tts_voice') || 'en-US-AndrewNeural';
    } catch {
      return 'en-US-AndrewNeural';
    }
  });
  const [speakingId, setSpeakingId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [listening, setListening] = useState(false);
  const [voiceError, setVoiceError] = useState<string | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const copyTimerRef = useRef<number | null>(null);
  const ttsAudioRef = useRef<HTMLAudioElement | null>(null);
  const ttsAudioUrlRef = useRef<string | null>(null);
  const ttsAbortRef = useRef<AbortController | null>(null);
  const hudInputRef = useRef<HTMLInputElement>(null);
  const hudRootRef = useRef<HTMLDivElement>(null);

  const [remTitle, setRemTitle] = useState('');
  const [remWhen, setRemWhen] = useState('in 15 minutes');
  const [memKey, setMemKey] = useState('');
  const [memValue, setMemValue] = useState('');
  const [memCategory, setMemCategory] = useState('preference');
  const [panelError, setPanelError] = useState<string | null>(null);

  const feedBottomRef = useRef<HTMLDivElement>(null);

  const stopSpeaking = useCallback(() => {
    ttsAbortRef.current?.abort();
    ttsAbortRef.current = null;
    if (ttsAudioRef.current) {
      try {
        ttsAudioRef.current.pause();
        ttsAudioRef.current.src = '';
      } catch {
        // ignore
      }
      ttsAudioRef.current = null;
    }
    if (ttsAudioUrlRef.current) {
      URL.revokeObjectURL(ttsAudioUrlRef.current);
      ttsAudioUrlRef.current = null;
    }
    void getBridge()?.stop_speaking_native?.();
    if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
      window.speechSynthesis.cancel();
    }
    setSpeakingId(null);
  }, []);

  const speakBrowserFallback = useCallback((text: string, msgId: string) => {
    if (typeof window === 'undefined' || !('speechSynthesis' in window)) {
      setSpeakingId(null);
      return;
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = 1.02;
    utterance.onend = () => {
      setSpeakingId(prev => (prev === msgId ? null : prev));
    };
    utterance.onerror = () => {
      setSpeakingId(prev => (prev === msgId ? null : prev));
    };
    setSpeakingId(msgId);
    window.speechSynthesis.speak(utterance);
  }, []);

  const speakText = useCallback(
    (text: string, msgId = '__tts__') => {
      if (!text.trim()) return;
      if (speakingId === msgId) {
        stopSpeaking();
        return;
      }
      stopSpeaking();

      const bridge = getBridge();
      if (bridge?.speak_native) {
        setSpeakingId(msgId);
        void bridge
          .speak_native(text, msgId)
          .then(res => {
            if (res && res.speaking === false) {
              setSpeakingId(prev => (prev === msgId ? null : prev));
            }
          })
          .catch(() => {
            setSpeakingId(prev => (prev === msgId ? null : prev));
          });
        return;
      }

      const controller = new AbortController();
      ttsAbortRef.current = controller;
      setSpeakingId(msgId);
      void fetch('/voice/speak', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ text, voice: ttsVoice }),
        signal: controller.signal,
      })
        .then(async resp => {
          if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
          return resp.blob();
        })
        .then(blob => {
          if (controller.signal.aborted) return;
          const url = URL.createObjectURL(blob);
          ttsAudioUrlRef.current = url;
          const audio = new Audio(url);
          ttsAudioRef.current = audio;
          audio.onended = () => {
            URL.revokeObjectURL(url);
            if (ttsAudioUrlRef.current === url) ttsAudioUrlRef.current = null;
            if (ttsAudioRef.current === audio) ttsAudioRef.current = null;
            setSpeakingId(prev => (prev === msgId ? null : prev));
          };
          audio.onerror = () => {
            URL.revokeObjectURL(url);
            if (ttsAudioUrlRef.current === url) ttsAudioUrlRef.current = null;
            if (ttsAudioRef.current === audio) ttsAudioRef.current = null;
            speakBrowserFallback(text, msgId);
          };
          return audio.play();
        })
        .catch(err => {
          if (err instanceof DOMException && err.name === 'AbortError') return;
          speakBrowserFallback(text, msgId);
        });
    },
    [speakBrowserFallback, speakingId, stopSpeaking, ttsVoice],
  );

  const handleVoiceChange = useCallback((nextVoice: string) => {
    setTtsVoice(nextVoice);
    try {
      localStorage.setItem('pp_tts_voice', nextVoice);
    } catch {
      // ignore storage failure
    }
    void getBridge()?.set_tts_voice?.(nextVoice);
  }, []);

  const handleToggleWakeWord = useCallback(() => {
    const bridge = getBridge();
    if (!bridge?.toggle_wake_word) return;
    setVoiceError(null);
    void bridge.toggle_wake_word().then(res => {
      if (typeof res?.wake_enabled === 'boolean') {
        setWakeEnabled(res.wake_enabled);
      }
      if (res?.error) setVoiceError(res.error);
    });
  }, []);

  const copyText = useCallback((text: string, id: string) => {
    const finish = () => {
      setCopiedId(id);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => setCopiedId(null), 1500);
    };

    if (navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(text).then(finish).catch(() => {
        const ta = document.createElement('textarea');
        ta.value = text;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
        finish();
      });
      return;
    }

    const ta = document.createElement('textarea');
    ta.value = text;
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    document.execCommand('copy');
    document.body.removeChild(ta);
    finish();
  }, []);

  const refreshSidebarData = useCallback(async () => {
    try {
      const [convRes, remRes, memRes, taskRes, alertRes, ruleRes, watcherRes] = await Promise.all([
        api.listConversations(),
        api.listReminders(),
        api.listMemories(),
        api.listTasks(),
        api.listAlerts(alertFilter, 'active'),
        api.listAlertRules(),
        api.getAlertWatchers(),
      ]);
      setConversations(convRes.conversations);
      setReminders(remRes.reminders);
      setMemories(memRes.memories);
      setTasks(taskRes.tasks);
      setAlerts(alertRes.alerts);
      setUnreadAlertCount(alertRes.unread_count);
      setAlertRules(ruleRes.rules);
      setWatcherStatus(watcherRes);
      if (watcherRes.gmail.gmail_email && !gmailEmailDraft) {
        setGmailEmailDraft(watcherRes.gmail.gmail_email);
      }
    } catch {
      // ignore offline
    }
  }, [alertFilter, gmailEmailDraft]);

  const checkConnectivity = useCallback(async () => {
    setCheckingPhone(true);
    try {
      const [h, lh, mc, avail] = await Promise.all([
        api.getHealth(),
        api.getLlmHealth(),
        api.getModelConfig(),
        api.getAvailableModels(),
      ]);
      setHealth(h);
      setLlmHealth(lh);
      setModelConfig(mc);
      setCatalog(avail);
      setPhoneUrlDraft(h.llm_url);
      const p: ProviderChoice =
        mc.provider === 'groq' || mc.provider === 'gemini' ? mc.provider : 'local';
      setProviderDraft(p);
      setSelectedModel(
        p === 'local'
          ? avail.local?.[0] ?? 'qwen2.5-1.5b'
          : mc.smart_model || avail[p]?.[0] || '',
      );
    } catch {
      setHealth(null);
      setLlmHealth(null);
    } finally {
      setCheckingPhone(false);
    }
  }, []);

  const dismissReminderAlert = useCallback((seq: number) => {
    setActiveReminderAlerts(prev => prev.filter(a => a.seq !== seq));
  }, []);

  const pushReminderAlerts = useCallback(
    (items: ReminderNotification[], playWebAudio = false) => {
      if (!items.length) return;
      setActiveReminderAlerts(prev => {
        const seen = new Set(prev.map(p => p.seq));
        const next = [...prev];
        for (const item of items) {
          if (!seen.has(item.seq)) {
            seen.add(item.seq);
            next.push(item);
          }
        }
        return next.slice(-4);
      });
      void refreshSidebarData();
      if (playWebAudio && typeof window !== 'undefined' && 'AudioContext' in window) {
        try {
          const ctx = new window.AudioContext();
          const now = ctx.currentTime;
          const osc = ctx.createOscillator();
          const gain = ctx.createGain();
          osc.type = 'sine';
          osc.frequency.setValueAtTime(660, now);
          osc.frequency.setValueAtTime(880, now + 0.11);
          gain.gain.setValueAtTime(0.08, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.35);
          osc.connect(gain);
          gain.connect(ctx.destination);
          osc.start(now);
          osc.stop(now + 0.35);
        } catch {
          // ignore autoplay restriction
        }
      }
      if (voiceOutput) {
        const latest = items[items.length - 1];
        if (latest?.title) speakText(`Reminder: ${latest.title}`, `rem-${latest.seq}`);
      }
    },
    [refreshSidebarData, speakText, voiceOutput],
  );

  useEffect(() => {
    void checkConnectivity();
    void refreshSidebarData();
    const timer = window.setInterval(() => {
      void refreshSidebarData();
    }, 15000);
    return () => window.clearInterval(timer);
  }, [checkConnectivity, refreshSidebarData]);

  const dismissAppAlertBanner = useCallback((id: number) => {
    setActiveAppAlerts(prev => prev.filter(a => a.id !== id));
    void api.markAlertRead(id).then(() => void refreshSidebarData()).catch(() => {});
  }, [refreshSidebarData]);

  const pushAppAlerts = useCallback(
    (items: AppAlert[], playWebAudio = false) => {
      if (!items.length) return;
      setActiveAppAlerts(prev => {
        const seen = new Set(prev.map(p => p.id));
        const next = [...prev];
        for (const item of items) {
          if (!seen.has(item.id)) {
            seen.add(item.id);
            next.push(item);
          }
        }
        return next.slice(-4);
      });
      void refreshSidebarData();
      if (playWebAudio && typeof window !== 'undefined' && 'AudioContext' in window) {
        try {
          const ctx = new window.AudioContext();
          const now = ctx.currentTime;
          const osc = ctx.createOscillator();
          const gain = ctx.createGain();
          osc.type = 'sine';
          osc.frequency.setValueAtTime(587.33, now);
          osc.frequency.setValueAtTime(880, now + 0.09);
          gain.gain.setValueAtTime(0.07, now);
          gain.gain.exponentialRampToValueAtTime(0.001, now + 0.32);
          osc.connect(gain);
          gain.connect(ctx.destination);
          osc.start(now);
          osc.stop(now + 0.32);
        } catch {
          // ignore autoplay restriction
        }
      }
      if (voiceOutput) {
        const latest = items[items.length - 1];
        if (latest) {
          const srcLabel = latest.source === 'whatsapp' ? 'WhatsApp' : latest.source;
          speakText(`New ${srcLabel} from ${latest.sender || srcLabel}: ${latest.title}`, `alert-${latest.id}`);
        }
      }
    },
    [refreshSidebarData, speakText, voiceOutput],
  );

  // Poll due reminder & app alerts in browser mode (native WebView2 receives instant push via bridge too)
  useEffect(() => {
    const poll = async () => {
      try {
        const [remRes, alertRes] = await Promise.all([
          api.listDueNotifications(lastReminderSeqRef.current),
          api.listAlertNotifications(lastAppAlertSeqRef.current),
        ]);
        if (remRes.latest_seq > lastReminderSeqRef.current) {
          lastReminderSeqRef.current = remRes.latest_seq;
        }
        if (remRes.notifications.length > 0) {
          pushReminderAlerts(remRes.notifications, !getBridge());
        }
        if (alertRes.latest_seq > lastAppAlertSeqRef.current) {
          lastAppAlertSeqRef.current = alertRes.latest_seq;
        }
        if (alertRes.notifications.length > 0) {
          pushAppAlerts(alertRes.notifications, !getBridge());
        }
      } catch {
        // ignore offline
      }
    };
    void poll();
    const id = window.setInterval(() => void poll(), 4000);
    return () => window.clearInterval(id);
  }, [pushAppAlerts, pushReminderAlerts]);

  useEffect(() => {
    feedBottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, running]);

  const latestAssistantMsg = [...messages].reverse().find(m => m.role === 'assistant');
  const latestUserMsg = [...messages].reverse().find(m => m.role === 'user');

  // Sync transparent HTML class + native pywebview window size when mode/result changes
  useEffect(() => {
    const floatingTransparent = transparentMode && viewMode !== 'console';
    document.documentElement.classList.toggle('transparent-window', floatingTransparent);
    const hasHudContent = Boolean(running || latestAssistantMsg);
    const measured =
      floatingTransparent && viewMode === 'hud' && hudRootRef.current
        ? Math.ceil(hudRootRef.current.getBoundingClientRect().height)
        : 0;
    getBridge()?.set_mode?.(viewMode, hasHudContent, measured);
  }, [latestAssistantMsg, running, transparentMode, viewMode]);

  // Measure exact rendered HUD card height with zero extra bottom gap
  useEffect(() => {
    if (!transparentMode || viewMode !== 'hud') return undefined;
    const el = hudRootRef.current;
    if (!el) return undefined;

    const pushHeight = () => {
      const h = Math.ceil(el.getBoundingClientRect().height);
      if (h > 0) getBridge()?.set_hud_height?.(h);
    };

    pushHeight();
    const rafId = window.requestAnimationFrame(pushHeight);
    const settleTimer = window.setTimeout(pushHeight, 220);
    const ro = new ResizeObserver(() => pushHeight());
    ro.observe(el);
    return () => {
      window.cancelAnimationFrame(rafId);
      window.clearTimeout(settleTimer);
      ro.disconnect();
    };
  }, [transparentMode, viewMode, running, voiceProcessing, latestAssistantMsg, voiceError, activeReminderAlerts.length, activeAppAlerts.length]);

  // Sync initial native voice preferences (wake word + selected TTS voice) on mount
  useEffect(() => {
    void api.listVoicePresets().then(res => {
      if (res.voices?.length) setVoicePresets(res.voices);
      let saved = '';
      try {
        saved = localStorage.getItem('pp_tts_voice') || '';
      } catch {
        saved = '';
      }
      const chosen = saved || res.default_voice;
      if (chosen) {
        setTtsVoice(chosen);
        void getBridge()?.set_tts_voice?.(chosen);
      }
    }).catch(() => {});

    const bridge = getBridge();
    if (!bridge?.get_voice_prefs) return;
    void bridge.get_voice_prefs().then(prefs => {
      if (typeof prefs?.wake_enabled === 'boolean') {
        setWakeEnabled(prefs.wake_enabled);
      }
      let saved = '';
      try {
        saved = localStorage.getItem('pp_tts_voice') || '';
      } catch {
        saved = '';
      }
      if (saved) {
        void bridge.set_tts_voice?.(saved);
      } else if (prefs?.tts_voice) {
        setTtsVoice(prefs.tts_voice);
      }
    });
  }, []);

  // Listen for native desktop_hud hooks (mode changes from tray/hotkey & native voice transcripts)
  useEffect(() => {
    const win = window as unknown as {
      __peterPoolSetMode?: (mode: ViewMode) => void;
      __peterPoolPrepareMode?: (mode: ViewMode) => void;
      __peterPoolNewChat?: () => void;
      __peterPoolLoadConv?: (cid: number) => void;
      __peterPoolVoiceTranscript?: (text: string, autoSpeak?: boolean) => void;
      __peterPoolVoicePartial?: (text: string) => void;
      __peterPoolVoiceState?: (active: boolean, err?: string) => void;
      __peterPoolVoiceProcessing?: (active: boolean, label?: string) => void;
      __peterPoolSpeakState?: (speaking: boolean, msgId?: string | null) => void;
      __peterPoolWakeState?: (enabled: boolean, err?: string) => void;
      __peterPoolReminderTriggered?: (item: ReminderNotification) => void;
      __peterPoolAlertTriggered?: (item: AppAlert) => void;
      __peterPoolAbortRun?: () => void;
    };
    win.__peterPoolPrepareMode = (mode: ViewMode) => {
      document.documentElement.classList.toggle(
        'transparent-window',
        transparentMode && mode !== 'console',
      );
      if (mode !== viewMode) {
        setViewMode(mode);
      }
      setMorphClass(mode === 'console' ? 'pp-morph-expand-console' : 'pp-morph-expand-hud');
    };
    win.__peterPoolSetMode = (mode: ViewMode) => {
      if (mode === viewMode) {
        if (morphTimerRef.current !== null) window.clearTimeout(morphTimerRef.current);
        setMorphClass('');
        window.requestAnimationFrame(() => {
          setMorphClass(mode === 'console' ? 'pp-morph-expand-console' : 'pp-morph-expand-hud');
        });
        return;
      }
      switchViewMode(mode);
    };
    win.__peterPoolNewChat = () => {
      handleNewChat();
      switchViewMode('hud');
    };
    win.__peterPoolLoadConv = (cid: number) => {
      void loadConversation(cid);
      void refreshSidebarData();
    };
    win.__peterPoolVoiceTranscript = (text: string, autoSpeak?: boolean) => {
      setListening(false);
      setInput('');
      if (text.trim()) {
        setViewMode(v => (v === 'mini' ? 'hud' : v));
        void handleSend(text.trim(), Boolean(autoSpeak));
      } else {
        setVoiceProcessing(false);
        setVoiceStageMsg('');
      }
    };
    win.__peterPoolVoicePartial = (text: string) => {
      setInput(text);
    };
    win.__peterPoolVoiceState = (active: boolean, err?: string) => {
      setListening(active);
      if (err) {
        setVoiceError(err);
        setVoiceProcessing(false);
        setVoiceStageMsg('');
      }
    };
    win.__peterPoolVoiceProcessing = (active: boolean, label?: string) => {
      setVoiceProcessing(Boolean(active));
      setVoiceStageMsg(active ? (label || 'Transcribing...') : '');
    };
    win.__peterPoolSpeakState = (speaking: boolean, msgId?: string | null) => {
      setSpeakingId(speaking ? (msgId || '__tts__') : null);
    };
    win.__peterPoolWakeState = (enabled: boolean, err?: string) => {
      setWakeEnabled(Boolean(enabled));
      if (err) setVoiceError(err);
    };
    win.__peterPoolReminderTriggered = (item: ReminderNotification) => {
      if (item && typeof item.seq === 'number') {
        if (item.seq > lastReminderSeqRef.current) {
          lastReminderSeqRef.current = item.seq;
        }
        pushReminderAlerts([item], false);
      }
    };
    win.__peterPoolAlertTriggered = (item: AppAlert) => {
      if (item && typeof item.seq === 'number') {
        if (item.seq > lastAppAlertSeqRef.current) {
          lastAppAlertSeqRef.current = item.seq;
        }
        pushAppAlerts([item], false);
      }
    };
    win.__peterPoolAbortRun = () => {
      handleStopRunning();
    };
    return () => {
      delete win.__peterPoolSetMode;
      delete win.__peterPoolPrepareMode;
      delete win.__peterPoolNewChat;
      delete win.__peterPoolLoadConv;
      delete win.__peterPoolVoiceTranscript;
      delete win.__peterPoolVoicePartial;
      delete win.__peterPoolVoiceState;
      delete win.__peterPoolVoiceProcessing;
      delete win.__peterPoolSpeakState;
      delete win.__peterPoolWakeState;
      delete win.__peterPoolReminderTriggered;
      delete win.__peterPoolAlertTriggered;
      delete win.__peterPoolAbortRun;
    };
  });

  const wasRunningSyncRef = useRef(false);
  const syncThrottleTimerRef = useRef<number | null>(null);
  useEffect(() => {
    const bridge = getBridge();
    if (!bridge?.sync_run_state) return;
    if (syncThrottleTimerRef.current !== null) {
      window.clearTimeout(syncThrottleTimerRef.current);
      syncThrottleTimerRef.current = null;
    }
    if (running) {
      wasRunningSyncRef.current = true;
      const statusText = liveReply
        ? liveReply
        : liveStage?.message
          ? `${(liveStage.agent || 'agent').toUpperCase()}: ${liveStage.message}`
          : 'Thinking...';
      if (liveReply) {
        syncThrottleTimerRef.current = window.setTimeout(() => {
          bridge.sync_run_state?.(true, statusText);
        }, 45);
      } else {
        bridge.sync_run_state(true, statusText);
      }
    } else if (wasRunningSyncRef.current) {
      wasRunningSyncRef.current = false;
      bridge.sync_run_state(false, latestAssistantMsg?.content ?? '');
    }
    return () => {
      if (syncThrottleTimerRef.current !== null) {
        window.clearTimeout(syncThrottleTimerRef.current);
        syncThrottleTimerRef.current = null;
      }
    };
  }, [running, liveStage, liveReply, latestAssistantMsg]);

  const switchProviderOrModel = async (choice: ProviderChoice, modelOverride?: string) => {
    setSwitchingProvider(true);
    setPanelError(null);
    setProviderDraft(choice);
    const chosenModel =
      choice === 'local'
        ? ''
        : modelOverride ||
          modelConfig?.presets?.[choice]?.model ||
          catalog[choice]?.[0] ||
          '';
    if (chosenModel) setSelectedModel(chosenModel);

    try {
      const res = await api.updateLlmConfig({
        provider: choice,
        smart_url: choice === 'local' ? '' : modelConfig?.presets?.[choice]?.url ?? '',
        smart_model: chosenModel,
      });
      setModelConfig(res.models);
      setSelectedModel(
        choice === 'local'
          ? catalog.local?.[0] ?? 'qwen2.5-1.5b'
          : res.models.smart_model,
      );
      setHealth(prev =>
        prev
          ? {
              ...prev,
              model_mode: res.models.mode,
              active_provider: res.models.provider,
              smart_model: res.models.smart_model,
            }
          : prev,
      );
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to switch model');
    } finally {
      setSwitchingProvider(false);
    }
  };

  const handleSaveAdvancedConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      const res = await api.updateLlmConfig({
        url: phoneUrlDraft.trim() || undefined,
        provider: providerDraft,
        smart_url:
          providerDraft === 'local' ? '' : modelConfig?.presets?.[providerDraft]?.url ?? '',
        smart_model: providerDraft === 'local' ? '' : selectedModel,
        smart_api_key: smartKeyDraft.trim() || undefined,
      });
      setLlmHealth(res.health);
      setModelConfig(res.models);
      setSmartKeyDraft('');
      setEditingPhoneUrl(false);
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to save settings');
    }
  };

  const handleStopRunning = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    stopSpeaking();
    if (listening) {
      recognitionRef.current?.stop();
      setListening(false);
    }
    setRunning(false);
    setVoiceProcessing(false);
    setVoiceStageMsg('');
    setLiveStage(null);
    setLiveReply('');
    setLiveModelUsed('');
    setLiveSteps([]);
    setMessages(prev => [
      ...prev,
      {
        id: `stop-${Date.now()}`,
        role: 'assistant',
        content: 'Stopped.',
        modelUsed: 'stopped',
      },
    ]);
  };

  const loadConversation = async (convId: number) => {
    try {
      const res = await api.getMessages(convId);
      setActiveConvId(convId);
      setMessages(
        res.messages
          .filter((m: ConversationMessage) => m.role !== 'system')
          .map((m: ConversationMessage) => ({
            id: `db-${m.id}`,
            role: m.role === 'user' ? 'user' : 'assistant',
            content: m.content,
          })),
      );
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to load conversation');
    }
  };

  const handleNewChat = () => {
    stopSpeaking();
    setActiveConvId(null);
    setMessages([]);
    setPanelError(null);
  };

  const handleSend = useCallback(
    async (promptOverride?: string, forceSpeak = false) => {
      const text = (promptOverride ?? input).trim();
      if (!text || running) return;

      if (!promptOverride) setInput('');
      setPanelError(null);

      setMessages(prev => [
        ...prev,
        { id: `u-${Date.now()}`, role: 'user', content: text },
      ]);
      setVoiceProcessing(false);
      setVoiceStageMsg('');
      setRunning(true);
      setLiveStage({ agent: 'triage', message: 'Routing...' });
      setLiveReply('');
      setLiveModelUsed('');
      setLiveSteps([]);

      const controller = new AbortController();
      abortRef.current = controller;

      try {
        const res: AgentRunResponse = await api.runAgentStream(
          text,
          activeConvId,
          evt => {
            if (evt.type === 'stage') {
              setLiveStage({ agent: evt.agent, message: evt.message });
            } else if (evt.type === 'token') {
              setLiveReply(prev => prev + evt.delta);
              if (evt.model_used) setLiveModelUsed(evt.model_used);
            } else if (evt.type === 'step') {
              setLiveSteps(prev => [...prev, evt.step]);
            }
          },
          controller.signal,
        );
        setActiveConvId(res.conversation_id);
        setMessages(prev => [
          ...prev,
          {
            id: `a-${Date.now()}`,
            role: 'assistant',
            content: res.reply,
            intent: res.intent,
            modelUsed: res.model_used,
            steps: res.steps,
            savedMemory: res.saved_memory,
          },
        ]);
        if ((voiceOutput || forceSpeak) && res.reply) {
          speakText(res.reply, `auto-${Date.now()}`);
        }
        void refreshSidebarData();
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        const message = err instanceof Error ? err.message : 'Request failed';
        setMessages(prev => [
          ...prev,
          {
            id: `err-${Date.now()}`,
            role: 'assistant',
            content: message,
            error: true,
          },
        ]);
      } finally {
        abortRef.current = null;
        setRunning(false);
        setLiveStage(null);
        setLiveReply('');
        setLiveModelUsed('');
        setLiveSteps([]);
      }
    },
    [activeConvId, input, refreshSidebarData, running, speakText, voiceOutput],
  );

  const toggleVoiceInput = () => {
    setVoiceError(null);
    stopSpeaking();
    const bridge = getBridge();
    if (listening) {
      recognitionRef.current?.stop();
      if (transparentMode && bridge?.toggle_native_voice) {
        void bridge.toggle_native_voice();
      }
      setListening(false);
      return;
    }

    const win = window as unknown as {
      SpeechRecognition?: new () => SpeechRecognitionLike;
      webkitSpeechRecognition?: new () => SpeechRecognitionLike;
    };
    const SpeechRec = win.SpeechRecognition ?? win.webkitSpeechRecognition;

    // Inside native WebView2 or browsers without Web Speech API, use native mic -> /voice/transcribe
    if ((transparentMode || !SpeechRec) && bridge?.toggle_native_voice) {
      void bridge.toggle_native_voice().then(res => {
        if (res?.error) {
          setVoiceError(res.error);
          setListening(false);
        } else {
          setListening(Boolean(res?.recording));
        }
      });
      return;
    }

    if (!SpeechRec) {
      setVoiceError('Speech recognition requires Edge or Chrome.');
      return;
    }

    const recognition = new SpeechRec();
    recognition.lang = 'en-US';
    recognition.interimResults = true;
    recognition.continuous = false;

    let finalTranscript = '';

    recognition.onresult = event => {
      let combined = '';
      for (let i = 0; i < event.results.length; i += 1) {
        const result = event.results[i];
        combined += result[0]?.transcript ?? '';
        if (result.isFinal) finalTranscript = combined;
      }
      setInput(combined);
    };

    recognition.onerror = event => {
      setVoiceError(`Mic error: ${event.error}`);
      setListening(false);
    };

    recognition.onend = () => {
      setListening(false);
      const spoken = finalTranscript.trim();
      if (spoken) void handleSend(spoken);
    };

    recognitionRef.current = recognition;
    setListening(true);
    recognition.start();
  };

  const handleCreateReminder = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!remTitle.trim() || !remWhen.trim()) return;
    setPanelError(null);
    try {
      await api.createReminder(remTitle.trim(), remWhen.trim());
      setRemTitle('');
      void refreshSidebarData();
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to create reminder');
    }
  };

  const handleCancelReminder = async (id: number) => {
    try {
      await api.cancelReminder(id);
      void refreshSidebarData();
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to cancel reminder');
    }
  };

  const handleCreateMemory = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!memKey.trim() || !memValue.trim()) return;
    setPanelError(null);
    try {
      await api.saveMemory(memCategory, memKey.trim(), memValue.trim());
      setMemKey('');
      setMemValue('');
      void refreshSidebarData();
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to save memory');
    }
  };

  const handleDeleteMemory = async (id: number) => {
    try {
      await api.deleteMemory(id);
      void refreshSidebarData();
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to delete memory');
    }
  };

  const handleToggleWatcher = async (
    field: 'whatsapp_enabled' | 'gmail_enabled' | 'gmail_primary_only',
    nextVal: boolean,
  ) => {
    setSavingWatchers(true);
    setPanelError(null);
    try {
      const updated = await api.updateAlertWatchers({ [field]: nextVal });
      setWatcherStatus(updated);
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to update watcher');
    } finally {
      setSavingWatchers(false);
    }
  };

  const handleSaveGmailConfig = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!gmailEmailDraft.trim()) return;
    setSavingWatchers(true);
    setPanelError(null);
    try {
      const payload: {
        gmail_enabled: boolean;
        gmail_email: string;
        gmail_app_password?: string;
      } = {
        gmail_enabled: true,
        gmail_email: gmailEmailDraft.trim(),
      };
      if (gmailPasswordDraft.trim()) {
        payload.gmail_app_password = gmailPasswordDraft.trim();
      }
      const updated = await api.updateAlertWatchers(payload);
      setWatcherStatus(updated);
      setGmailPasswordDraft('');
      await api.checkAlertsNow();
      void refreshSidebarData();
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to save Gmail config');
    } finally {
      setSavingWatchers(false);
    }
  };

  const handleCheckAlertsNow = async () => {
    setCheckingAlerts(true);
    setPanelError(null);
    try {
      const res = await api.checkAlertsNow();
      setWatcherStatus(res.status);
      void refreshSidebarData();
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to check alerts');
    } finally {
      setCheckingAlerts(false);
    }
  };

  const handleAddAlertRule = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!rulePattern.trim()) return;
    setPanelError(null);
    try {
      await api.addAlertRule(ruleSource, ruleType, rulePattern.trim());
      setRulePattern('');
      void refreshSidebarData();
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to add rule');
    }
  };

  const openAlertSourceApp = (source: string) => {
    const cmd = source === 'whatsapp' ? 'open whatsapp' : 'open mail.google.com';
    void handleSend(cmd);
  };

  const handleDismissAlert = async (id: number) => {
    setAlerts(prev => {
      const target = prev.find(a => a.id === id);
      if (target?.status === 'unread') {
        setUnreadAlertCount(c => Math.max(0, c - 1));
      }
      return prev.filter(a => a.id !== id);
    });
    setActiveAppAlerts(prev => prev.filter(a => a.id !== id));
    try {
      const res = await api.dismissAlert(id);
      setUnreadAlertCount(res.unread_count);
    } catch (err) {
      setPanelError(err instanceof Error ? err.message : 'Failed to remove notification');
      void refreshSidebarData();
    }
  };

  const activeProvider: ProviderChoice =
    modelConfig?.provider === 'groq' || modelConfig?.provider === 'gemini'
      ? modelConfig.provider
      : 'local';

  const providerModels = catalog[activeProvider] ?? FALLBACK_CATALOG[activeProvider] ?? [];
  const activeBrainText =
    activeProvider === 'groq'
      ? `Groq · ${modelConfig?.smart_model || providerModels[0]}`
      : activeProvider === 'gemini'
        ? `Gemini · ${modelConfig?.smart_model || providerModels[0]}`
        : 'Note 9 · Qwen 2.5 1.5B';

  const pendingRemindersCount = reminders.filter(r => r.status === 'pending').length;
  const floatingTransparent = transparentMode && viewMode !== 'console';

  const providerOptions: { value: ProviderChoice; label: string }[] = [
    { value: 'local', label: 'Note 9' },
    { value: 'groq', label: 'Groq' },
    { value: 'gemini', label: 'Gemini' },
  ];
  const providerIndex = Math.max(
    0,
    providerOptions.findIndex(o => o.value === activeProvider),
  );

  const renderProviderAndModelControls = (stacked = false) => (
    <div className={stacked ? 'flex w-full flex-col gap-2' : 'flex flex-nowrap items-center gap-1.5'}>
      <div
        role="radiogroup"
        aria-label="Active LLM provider"
        className={`relative grid grid-cols-3 rounded-full border border-white/[0.08] bg-[#101013] p-[3px] ${
          stacked ? 'w-full' : 'shrink-0'
        }`}
      >
        <div
          aria-hidden="true"
          style={{
            width: 'calc((100% - 6px) / 3)',
            transform: `translateX(${providerIndex * 100}%)`,
          }}
          className="pointer-events-none absolute bottom-[3px] left-[3px] top-[3px] rounded-full bg-[#fafafa] transition-transform duration-150 ease-out"
        />
        {providerOptions.map(opt => {
          const selected = activeProvider === opt.value;
          return (
            <button
              key={opt.value}
              type="button"
              role="radio"
              aria-checked={selected}
              disabled={switchingProvider}
              onClick={() => void switchProviderOrModel(opt.value)}
              className={`relative z-10 whitespace-nowrap rounded-full py-1 text-center text-[11px] font-medium transition-colors duration-150 disabled:opacity-50 ${
                stacked ? 'px-2' : 'px-2.5'
              } ${
                selected ? 'text-[#111113]' : 'text-neutral-300 hover:text-white'
              }`}
            >
              {opt.label}
            </button>
          );
        })}
      </div>

      {activeProvider !== 'local' && providerModels.length > 0 && (
        <ModelPicker
          models={providerModels}
          value={selectedModel}
          disabled={switchingProvider}
          openUpward={stacked}
          fullWidth={stacked}
          maxMenuHeight={stacked ? 240 : 148}
          onSelect={mid => void switchProviderOrModel(activeProvider, mid)}
        />
      )}
    </div>
  );

  return (
    <MotionConfig reducedMotion="user">
      <div
        className={`relative w-full overflow-hidden font-sans text-[#f0f0f0] ${
          floatingTransparent ? 'h-screen bg-[#0b0b0b]' : 'min-h-screen bg-[#121212]'
        }`}
      >
        {/* Subtle OpenMotion Aurora background stage (hidden in transparent floating modes) */}
        {!floatingTransparent && (
          <div className="pointer-events-none fixed inset-0 z-0">
            <Aurora
              colorStops={['#7A4DFF', '#E8459A', '#FFB547']}
              amplitude={0.55}
              blend={0.65}
              speed={0.28}
              glow={0.3}
              brightness={0.65}
              opacity={viewMode === 'console' ? 0.14 : 0.22}
              mouseInteraction={false}
              dpr={1.2}
            />
          </div>
        )}

        {/* MODE A: PURE BLACK DYNAMIC ISLAND (logo + 3 SpecularButton static glass pills) */}
        {viewMode === 'mini' && (
          <div
            className={`relative z-10 flex items-center justify-center ${
              floatingTransparent ? 'h-[44px] w-full p-0' : 'min-h-screen p-6'
            }`}
          >
            <div
              className={`flex flex-nowrap items-center justify-between gap-1.5 bg-black ${
                floatingTransparent
                  ? 'h-[44px] w-full rounded-full border border-white/[0.14] px-2.5'
                  : 'h-[44px] rounded-full border border-white/[0.14] px-2.5 shadow-[0_18px_40px_-10px_rgba(0,0,0,0.85)]'
              }`}
            >
              <div
                title={`${activeBrainText} · Drag to move`}
                className="pywebview-drag-region flex shrink-0 cursor-move items-center pl-0.5 pr-1"
              >
                <img
                  src="/logo.png"
                  alt="Peter Pool"
                  draggable={false}
                  className="h-7 w-7 shrink-0 rounded-full object-cover ring-1 ring-white/20"
                />
              </div>

              <div className="flex shrink-0 items-center gap-1.5">
                <SpecularButton
                  staticOnly
                  size="xs"
                  radius={999}
                  tint="#ffffff"
                  tintOpacity={0.05}
                  textColor="#f5f5f5"
                  lineColor="#ffffff"
                  baseColor="#525252"
                  onClick={() => {
                    handleNewChat();
                    setViewMode('hud');
                  }}
                >
                  <MessageSquarePlus className="h-3 w-3" />
                  <span>New Chat</span>
                </SpecularButton>

                <SpecularButton
                  staticOnly
                  size="xs"
                  radius={999}
                  tint={running || listening ? '#dc2626' : '#ffffff'}
                  tintOpacity={running || listening ? 0.5 : 0.05}
                  textColor="#ffffff"
                  lineColor="#ffffff"
                  baseColor={running || listening ? '#ef4444' : '#3a3a40'}
                  onClick={running ? handleStopRunning : toggleVoiceInput}
                  title={running ? 'Stop' : listening ? 'Stop Mic' : 'Voice'}
                >
                  {running ? (
                    <>
                      <Square className="h-3 w-3 fill-current" />
                      <span>Stop</span>
                    </>
                  ) : (
                    <MicToggle active={listening} size={14} color={listening ? '#ffffff' : '#a5a5b0'} />
                  )}
                </SpecularButton>

                <SpecularButton
                  staticOnly
                  size="xs"
                  radius={999}
                  tint="#ffffff"
                  tintOpacity={0.08}
                  textColor="#ffffff"
                  lineColor="#ffffff"
                  baseColor="#666666"
                  onClick={() => setViewMode('hud')}
                >
                  <PanelTop className="h-3 w-3" />
                  <span>Overlay</span>
                </SpecularButton>
              </div>

              {transparentMode && (
                <button
                  type="button"
                  onClick={() => getBridge()?.hide_to_tray?.()}
                  title="Minimize to System Tray"
                  className="btn-interactive inline-flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-neutral-400 hover:bg-white/10 hover:text-white"
                >
                  <X className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>
        )}

        {/* MODE B: DARK / BLACK FLOATING OVERLAY MATCHING FULL UI & ISLAND */}
        {viewMode === 'hud' && (
          <div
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
              } ${morphClass}`}
            >
              {/* Top Bar inside Dark Overlay (draggable in desktop overlay) */}
              <div className="pywebview-drag-region flex cursor-move flex-nowrap items-center justify-between gap-2 border-b border-white/[0.08] px-3.5 py-2">
                {renderProviderAndModelControls(false)}
                <div className="flex shrink-0 items-center gap-1.5">
                  <button
                    type="button"
                    onClick={() => switchViewMode('mini')}
                    className="btn-interactive whitespace-nowrap rounded-full border border-white/[0.08] bg-[#161616] px-2.5 py-1 text-[11px] font-medium text-neutral-300 hover:border-white/20 hover:text-white"
                  >
                    Island
                  </button>
                  <button
                    type="button"
                    onClick={() => switchViewMode('console')}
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

              {/* Hero Action SpecularButton Pill (static CSS rim, 0 lag) + Prompt Input */}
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
                        onClick={() => dismissReminderAlert(alert.seq)}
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
                            openAlertSourceApp(alert.source);
                            dismissAppAlertBanner(alert.id);
                          }}
                          className="btn-interactive rounded-full border border-white/15 px-2 py-0.5 text-[10px] text-neutral-200 hover:bg-white/10"
                        >
                          Open
                        </button>
                        <button
                          type="button"
                          onClick={() => dismissAppAlertBanner(alert.id)}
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
                <form
                  onSubmit={e => {
                    e.preventDefault();
                    void handleSend();
                  }}
                  className="flex items-center gap-2 rounded-2xl border border-white/[0.09] bg-[#141414] px-3.5 py-1.5"
                >
                  <input
                    ref={hudInputRef}
                    type="text"
                    value={input}
                    onChange={e => setInput(e.target.value)}
                    placeholder={
                      listening
                        ? 'Listening... stops automatically when you pause'
                        : voiceProcessing
                          ? voiceStageMsg || 'Processing voice prompt...'
                          : 'Command, open app, play video, or ask...'
                    }
                    className="h-9 min-w-0 flex-1 bg-transparent text-sm text-white placeholder-neutral-500 focus:outline-none"
                  />
                  <SpecularSendButton
                    compact
                    running={running || voiceProcessing}
                    canSend={Boolean(input.trim())}
                    onStop={handleStopRunning}
                  />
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
                    onClick={toggleVoiceInput}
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
                      onClick={handleToggleWakeWord}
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
                    onClick={handleNewChat}
                    className="btn-interactive flex flex-col items-center gap-1 rounded-2xl py-2 text-neutral-400 hover:bg-white/[0.07] hover:text-white"
                  >
                    <MessageSquarePlus className="h-4 w-4" />
                    <span className="text-[11px] font-medium">New Chat</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => switchViewMode('console')}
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
                        onClick={() => copyText(latestUserMsg.content, `hud-in-${latestUserMsg.id}`)}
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
                          onChange={e => handleVoiceChange(e.target.value)}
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
                        onClick={() => copyText(latestAssistantMsg.content, `hud-out-${latestAssistantMsg.id}`)}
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
                        onClick={() => speakText(latestAssistantMsg.content, `hud-${latestAssistantMsg.id}`)}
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
        )}

        {/* MODE C: CLEAN 2-ZONE AMICRO FULL-SCREEN CONSOLE */}
        {viewMode === 'console' && (
          <div
            className={`relative z-10 flex h-screen w-full overflow-hidden bg-[#121212] ${morphClass}`}
          >
            {/* Left Rail */}
            <aside className="hidden w-68 shrink-0 flex-col border-r border-white/[0.07] bg-[#141414] md:flex">
              {/* Brand */}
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

              {/* Primary New Chat button */}
              <div className="px-3 pb-3">
                <button
                  type="button"
                  onClick={handleNewChat}
                  className="btn-interactive flex w-full items-center justify-center gap-2 rounded-xl bg-white px-3 py-2 text-xs font-semibold text-black hover:bg-neutral-200"
                >
                  <MessageSquarePlus className="h-3.5 w-3.5" />
                  <span>New Chat</span>
                </button>
              </div>

              {/* Conversation History */}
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
                          onClick={() => void loadConversation(c.id)}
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

              {/* Bottom Model & Phone Controls */}
              <div className="border-t border-white/[0.07] p-3">
                <div className="rounded-2xl border border-white/[0.07] bg-[#161616] p-3 shadow-[0_4px_24px_-4px_rgba(0,0,0,0.5),inset_0_1px_0_0_rgba(255,255,255,0.06)]">
                  <div className="mb-2 flex items-center justify-between">
                    <span className="text-[11px] font-medium text-neutral-400">
                      Active Brain
                    </span>
                    <div className="flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => void checkConnectivity()}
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
                        onClick={() => setEditingPhoneUrl(v => !v)}
                        title="Endpoint & API key settings"
                        className="rounded p-1 text-neutral-400 hover:bg-white/[0.06] hover:text-white"
                      >
                        <Settings2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  {renderProviderAndModelControls(true)}
                  <div className="mt-2.5 border-t border-white/[0.06] pt-2.5">
                    <label className="mb-1 flex items-center justify-between text-[10px] font-medium text-neutral-400">
                      <span>Reply Voice</span>
                      <span className="text-[9px] text-neutral-500">
                        {voicePresets.find(v => v.id === ttsVoice)?.style ?? 'Neural'}
                      </span>
                    </label>
                    <select
                      value={ttsVoice}
                      onChange={e => handleVoiceChange(e.target.value)}
                      className="w-full rounded-xl border border-white/[0.08] bg-[#121212] px-2.5 py-1.5 text-[11px] text-neutral-200 focus:border-white/25 focus:outline-none"
                    >
                      {voicePresets.map(v => (
                        <option key={v.id} value={v.id}>
                          {v.label}
                        </option>
                      ))}
                    </select>
                  </div>
                </div>
              </div>
            </aside>

            {/* Main Chat Stage */}
            <div className="relative flex min-w-0 flex-1 flex-col bg-[#121212]/90">
              {/* Top Bar */}
              <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-white/[0.07] px-5">
                <div className="flex min-w-0 items-center gap-2.5">
                  <button
                    type="button"
                    onClick={handleNewChat}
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
                      onClick={stopSpeaking}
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
                      onClick={handleToggleWakeWord}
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
                    onChange={e => handleVoiceChange(e.target.value)}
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
                    onClick={() => {
                      const next = !voiceOutput;
                      setVoiceOutput(next);
                      void getBridge()?.set_voice_output_pref?.(next);
                      if (!next) stopSpeaking();
                    }}
                    title="Toggle spoken voice replies"
                    className={`btn-interactive flex h-8 w-8 items-center justify-center rounded-full border ${
                      voiceOutput
                        ? 'border-white/25 bg-white text-black'
                        : 'border-white/[0.07] bg-[#161616] text-neutral-400 hover:text-white'
                    }`}
                  >
                    {voiceOutput ? (
                      <Volume2 className="h-3.5 w-3.5" />
                    ) : (
                      <VolumeX className="h-3.5 w-3.5" />
                    )}
                  </button>

                  <button
                    type="button"
                    onClick={() => switchViewMode('hud')}
                    className="btn-interactive flex items-center gap-1.5 rounded-full border border-white/[0.07] bg-[#161616] px-3 py-1.5 text-xs font-medium text-neutral-300 hover:border-white/[0.18] hover:text-white"
                  >
                    <PanelTop className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Floating UI</span>
                  </button>

                  <button
                    type="button"
                    onClick={() => switchViewMode('mini')}
                    className="btn-interactive rounded-full border border-white/[0.07] bg-[#161616] px-3 py-1.5 text-xs font-medium text-neutral-300 hover:border-white/[0.18] hover:text-white"
                  >
                    Island
                  </button>

                  <button
                    type="button"
                    onClick={() => setDrawerOpen(v => !v)}
                    className={`btn-interactive flex items-center gap-1.5 rounded-full border px-3 py-1.5 text-xs font-medium ${
                      drawerOpen
                        ? 'border-white/20 bg-[#2a2a2a] text-white'
                        : 'border-white/[0.07] bg-[#161616] text-neutral-300 hover:border-white/[0.18] hover:text-white'
                    }`}
                  >
                    <PanelRight className="h-3.5 w-3.5" />
                    <span className="hidden sm:inline">Workspace</span>
                    <span className="rounded-full bg-white/10 px-1.5 text-[10px]">
                      {unreadAlertCount + pendingRemindersCount + memories.length}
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

              {/* Endpoint / API Key Popover */}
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
                        onClick={() => dismissReminderAlert(alert.seq)}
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
                            openAlertSourceApp(alert.source);
                            dismissAppAlertBanner(alert.id);
                          }}
                          className="btn-interactive rounded-full border border-white/15 px-2.5 py-0.5 text-[11px] text-neutral-200 hover:bg-white/10"
                        >
                          Open
                        </button>
                        <button
                          type="button"
                          onClick={() => dismissAppAlertBanner(alert.id)}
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
                    onSubmit={handleSaveAdvancedConfig}
                    className="absolute bottom-20 left-4 z-30 flex w-80 flex-col gap-2.5 rounded-2xl border border-white/10 bg-[#161616] p-4 shadow-2xl"
                  >
                    <div className="flex items-center justify-between">
                      <span className="text-xs font-semibold text-white">
                        Connection Settings
                      </span>
                      <button
                        type="button"
                        onClick={() => setEditingPhoneUrl(false)}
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
                        onChange={e => setPhoneUrlDraft(e.target.value)}
                        className="mt-1 w-full rounded-xl border border-white/[0.08] bg-[#0d0d0d] px-3 py-1.5 text-xs text-white focus:border-white/25 focus:outline-none"
                      />
                    </label>
                    <label className="text-[11px] text-neutral-400">
                      Override Smart API Key (optional)
                      <input
                        type="password"
                        value={smartKeyDraft}
                        onChange={e => setSmartKeyDraft(e.target.value)}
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
                            onClick={() => void handleSend(cmd)}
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
                          <div className="flex items-start gap-2.5">
                            <p className="flex-1 whitespace-pre-wrap">{msg.content}</p>
                            <div className="mt-0.5 flex shrink-0 items-center gap-1">
                              <button
                                type="button"
                                onClick={() => copyText(msg.content, `copy-${msg.id}`)}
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
                                  onClick={() => speakText(msg.content, `msg-${msg.id}`)}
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
                              Saved [{msg.savedMemory.category}]:{' '}
                              <strong>{msg.savedMemory.key}</strong> = {msg.savedMemory.value}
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
                            onClick={handleStopRunning}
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
                    void handleSend();
                  }}
                  className="mx-auto max-w-3xl rounded-2xl border border-white/[0.09] bg-[#161616] p-2.5 shadow-[0_4px_24px_-4px_rgba(0,0,0,0.5),inset_0_1px_0_0_rgba(255,255,255,0.06)]"
                >
                  {voiceError && (
                    <p className="mb-2 px-2 text-xs text-amber-300">{voiceError}</p>
                  )}
                  <div className="flex items-end gap-2">
                    <button
                      type="button"
                      onClick={toggleVoiceInput}
                      title={listening ? 'Stop mic' : 'Speak command'}
                      className={`btn-interactive flex h-10 w-10 shrink-0 items-center justify-center rounded-xl border ${
                        listening
                          ? 'border-rose-500/60 bg-rose-500/20 text-rose-200'
                          : 'border-white/[0.07] bg-[#1e1e1e] text-neutral-300 hover:text-white'
                      }`}
                    >
                      <MicToggle active={listening} size={16} color={listening ? '#fecdd3' : '#a5a5b0'} />
                    </button>

                    <textarea
                      rows={1}
                      value={input}
                      onChange={e => setInput(e.target.value)}
                      onKeyDown={e => {
                        if (e.key === 'Enter' && !e.shiftKey) {
                          e.preventDefault();
                          void handleSend();
                        }
                      }}
                      placeholder={
                        listening
                          ? 'Listening... speak your command'
                          : 'Message Peter Pool (Enter to send)...'
                      }
                      className="max-h-36 min-h-[40px] flex-1 resize-none bg-transparent px-2 py-2 text-sm text-white placeholder-neutral-500 focus:outline-none"
                    />

                    <SpecularSendButton
                      running={running || voiceProcessing}
                      canSend={Boolean(input.trim())}
                      onStop={handleStopRunning}
                    />
                  </div>
                </form>
              </div>
            </div>

            {/* Slide-Over Workspace Drawer (Reminders, Memory, Tasks — never squishes main stage) */}
            <AnimatePresence>
              {drawerOpen && (
                <motion.aside
                  initial={{ opacity: 0, x: 20 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={{ opacity: 0, x: 20 }}
                  transition={{
                    duration: 0.22,
                    ease: AMICRO_EASE,
                  }}
                  style={{ transitionTimingFunction: `cubic-bezier(${AMICRO_EXIT.join(',')})` }}
                  className="flex w-80 shrink-0 flex-col border-l border-white/[0.07] bg-[#161616] p-4"
                >
                  <div className="mb-3 flex items-center justify-between">
                    <span className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
                      Workspace
                    </span>
                    <button
                      type="button"
                      onClick={() => setDrawerOpen(false)}
                      className="rounded-lg p-1 text-neutral-400 hover:bg-white/[0.06] hover:text-white"
                    >
                      <X className="h-4 w-4" />
                    </button>
                  </div>

                  <div className="mb-3 grid grid-cols-4 gap-1 rounded-full border border-white/5 bg-[#121212] p-1 text-[11px]">
                    <button
                      type="button"
                      onClick={() => setRightTab('alerts')}
                      title="WhatsApp & Gmail Alerts"
                      className={`btn-interactive flex items-center justify-center gap-1 rounded-full py-1.5 font-medium ${
                        rightTab === 'alerts'
                          ? 'bg-[#2a2a2a] text-white'
                          : 'text-[#767676] hover:text-white'
                      }`}
                    >
                      <MessageCircle className="h-3 w-3" />
                      <span>{unreadAlertCount}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setRightTab('reminders')}
                      title="Reminders"
                      className={`btn-interactive flex items-center justify-center gap-1 rounded-full py-1.5 font-medium ${
                        rightTab === 'reminders'
                          ? 'bg-[#2a2a2a] text-white'
                          : 'text-[#767676] hover:text-white'
                      }`}
                    >
                      <Bell className="h-3 w-3" />
                      <span>{pendingRemindersCount}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setRightTab('memories')}
                      title="Memories"
                      className={`btn-interactive flex items-center justify-center gap-1 rounded-full py-1.5 font-medium ${
                        rightTab === 'memories'
                          ? 'bg-[#2a2a2a] text-white'
                          : 'text-[#767676] hover:text-white'
                      }`}
                    >
                      <Brain className="h-3 w-3" />
                      <span>{memories.length}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setRightTab('tasks')}
                      title="Tasks"
                      className={`btn-interactive flex items-center justify-center gap-1 rounded-full py-1.5 font-medium ${
                        rightTab === 'tasks'
                          ? 'bg-[#2a2a2a] text-white'
                          : 'text-[#767676] hover:text-white'
                      }`}
                    >
                      <Clock className="h-3 w-3" />
                      <span>{tasks.length}</span>
                    </button>
                  </div>

                  {panelError && (
                    <div className="mb-2 rounded-xl border border-rose-500/30 bg-rose-500/10 px-3 py-2 text-xs text-rose-200">
                      {panelError}
                    </div>
                  )}

                  {rightTab === 'alerts' && (
                    <div className="flex min-h-0 flex-1 flex-col gap-3 overflow-y-auto pr-1">
                      {/* Source filter + actions */}
                      <div className="flex items-center justify-between gap-1.5">
                        <div className="flex gap-1 rounded-full border border-white/[0.06] bg-[#121212] p-0.5 text-[10px]">
                          {(['all', 'whatsapp', 'gmail'] as const).map(src => (
                            <button
                              key={src}
                              type="button"
                              onClick={() => setAlertFilter(src)}
                              className={`rounded-full px-2 py-1 capitalize ${
                                alertFilter === src
                                  ? 'bg-[#2a2a2a] text-white'
                                  : 'text-neutral-400 hover:text-white'
                              }`}
                            >
                              {src}
                            </button>
                          ))}
                        </div>
                        <div className="flex items-center gap-1">
                          <button
                            type="button"
                            onClick={() => void handleCheckAlertsNow()}
                            disabled={checkingAlerts}
                            title="Check WhatsApp & Gmail now"
                            className="btn-interactive rounded-lg border border-white/[0.08] bg-[#121212] px-2 py-1 text-[10px] text-neutral-300 hover:text-white disabled:opacity-50"
                          >
                            {checkingAlerts ? '...' : 'Check'}
                          </button>
                          <button
                            type="button"
                            onClick={() =>
                              void api.markAllAlertsRead(alertFilter).then(() => void refreshSidebarData())
                            }
                            title="Mark all read"
                            className="btn-interactive rounded-lg border border-white/[0.08] bg-[#121212] px-2 py-1 text-[10px] text-neutral-300 hover:text-white"
                          >
                            Read All
                          </button>
                        </div>
                      </div>

                      {/* Incoming Alerts List */}
                      <div className="space-y-2">
                        {alerts.length === 0 ? (
                          <p className="rounded-xl border border-white/[0.06] bg-[#121212] py-4 text-center text-xs text-neutral-500">
                            No alerts yet. Keep WhatsApp open or connect Gmail below.
                          </p>
                        ) : (
                          alerts.slice(0, 12).map(a => (
                            <div
                              key={a.id}
                              className={`rounded-xl border p-2.5 text-xs ${
                                a.status === 'unread'
                                  ? 'border-emerald-500/30 bg-[#121212]'
                                  : 'border-white/[0.06] bg-[#121212]/60 opacity-75'
                              }`}
                            >
                              <div className="flex items-start justify-between gap-2">
                                <div className="flex min-w-0 items-center gap-1.5">
                                  {a.source === 'whatsapp' ? (
                                    <MessageCircle className="h-3.5 w-3.5 shrink-0 text-emerald-400" />
                                  ) : (
                                    <Mail className="h-3.5 w-3.5 shrink-0 text-sky-400" />
                                  )}
                                  <span className="truncate font-semibold text-white">
                                    {a.sender || a.source}
                                  </span>
                                  {a.priority === 'high' && (
                                    <span className="rounded bg-amber-500/20 px-1 text-[9px] font-semibold uppercase text-amber-300">
                                      VIP
                                    </span>
                                  )}
                                </div>
                                <button
                                  type="button"
                                  title="Remove notification"
                                  onClick={() => void handleDismissAlert(a.id)}
                                  className="rounded p-1 text-neutral-400 hover:bg-white/10 hover:text-white"
                                >
                                  <X className="h-3.5 w-3.5" />
                                </button>
                              </div>
                              <p className="mt-1 text-neutral-200">{a.title}</p>
                              {a.body && a.body !== a.title && (
                                <p className="mt-0.5 line-clamp-2 text-[11px] text-neutral-400">
                                  {a.body}
                                </p>
                              )}
                              <div className="mt-1.5 flex items-center justify-between text-[10px] text-neutral-500">
                                <span>{formatTimeShort(a.triggered_at)}</span>
                                <div className="flex gap-2">
                                  <button
                                    type="button"
                                    onClick={() => openAlertSourceApp(a.source)}
                                    className="text-neutral-300 hover:text-white"
                                  >
                                    Open
                                  </button>
                                  {a.status === 'unread' && (
                                    <button
                                      type="button"
                                      onClick={() =>
                                        void api.markAlertRead(a.id).then(() => void refreshSidebarData())
                                      }
                                      className="text-emerald-400 hover:text-emerald-300"
                                    >
                                      Mark read
                                    </button>
                                  )}
                                </div>
                              </div>
                            </div>
                          ))
                        )}
                      </div>

                      {/* Watchers Setup Card */}
                      <div className="space-y-2 rounded-xl border border-white/[0.07] bg-[#121212] p-2.5 text-xs">
                        <div className="flex items-center justify-between">
                          <span className="font-semibold text-neutral-200">Watchers</span>
                          <div className="flex gap-1">
                            <button
                              type="button"
                              onClick={() => void api.sendTestAlert('whatsapp').then(() => void refreshSidebarData())}
                              className="rounded border border-white/[0.08] px-1.5 py-0.5 text-[10px] text-neutral-400 hover:text-white"
                            >
                              Test WA
                            </button>
                            <button
                              type="button"
                              onClick={() => void api.sendTestAlert('gmail').then(() => void refreshSidebarData())}
                              className="rounded border border-white/[0.08] px-1.5 py-0.5 text-[10px] text-neutral-400 hover:text-white"
                            >
                              Test Mail
                            </button>
                          </div>
                        </div>

                        <div className="flex items-center justify-between text-[11px]">
                          <span className="text-neutral-300">
                            WhatsApp (
                            {watcherStatus?.whatsapp.app_visible
                              ? 'Window Open'
                              : watcherStatus?.whatsapp.app_running
                                ? 'In Tray'
                                : 'Waiting'}
                            )
                          </span>
                          <button
                            type="button"
                            disabled={savingWatchers}
                            onClick={() =>
                              void handleToggleWatcher(
                                'whatsapp_enabled',
                                !(watcherStatus?.whatsapp.enabled ?? true),
                              )
                            }
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              watcherStatus?.whatsapp.enabled
                                ? 'bg-emerald-500/20 text-emerald-300'
                                : 'bg-white/10 text-neutral-400'
                            }`}
                          >
                            {watcherStatus?.whatsapp.enabled ? 'On' : 'Off'}
                          </button>
                        </div>

                        {watcherStatus?.win_toast.os_notifications_enabled === false && (
                          <p className="rounded-lg border border-amber-500/25 bg-amber-500/10 px-2 py-1.5 text-[10px] leading-snug text-amber-200">
                            Windows Notifications are OFF, so WhatsApp suspends tray updates until opened. Turn ON Windows Settings → System → Notifications for instant background alerts.
                          </p>
                        )}

                        <div className="flex items-center justify-between text-[11px]">
                          <span className="text-neutral-300">
                            Gmail ({watcherStatus?.gmail.mode ?? 'unconfigured'})
                          </span>
                          <button
                            type="button"
                            disabled={savingWatchers}
                            onClick={() =>
                              void handleToggleWatcher(
                                'gmail_enabled',
                                !(watcherStatus?.gmail.enabled ?? true),
                              )
                            }
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              watcherStatus?.gmail.enabled
                                ? 'bg-sky-500/20 text-sky-300'
                                : 'bg-white/10 text-neutral-400'
                            }`}
                          >
                            {watcherStatus?.gmail.enabled ? 'On' : 'Off'}
                          </button>
                        </div>

                        <div className="flex items-center justify-between text-[11px]">
                          <span className="text-neutral-400">
                            Gmail Filter ({(watcherStatus?.gmail.primary_only ?? true) ? 'Primary only' : 'All Inbox'})
                          </span>
                          <button
                            type="button"
                            disabled={savingWatchers}
                            onClick={() =>
                              void handleToggleWatcher(
                                'gmail_primary_only',
                                !(watcherStatus?.gmail.primary_only ?? true),
                              )
                            }
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              (watcherStatus?.gmail.primary_only ?? true)
                                ? 'bg-emerald-500/20 text-emerald-300'
                                : 'bg-white/10 text-neutral-400'
                            }`}
                          >
                            {(watcherStatus?.gmail.primary_only ?? true) ? 'Primary Only' : 'All Emails'}
                          </button>
                        </div>

                        <form onSubmit={handleSaveGmailConfig} className="space-y-1.5 pt-1">
                          <input
                            type="email"
                            value={gmailEmailDraft}
                            onChange={e => setGmailEmailDraft(e.target.value)}
                            placeholder="Gmail address (you@gmail.com)"
                            className="w-full rounded-lg border border-white/[0.07] bg-[#0b0b0b] px-2.5 py-1 text-[11px] text-white placeholder-neutral-500 focus:outline-none"
                          />
                          <div className="flex gap-1">
                            <input
                              type="password"
                              value={gmailPasswordDraft}
                              onChange={e => setGmailPasswordDraft(e.target.value)}
                              placeholder={
                                watcherStatus?.gmail.gmail_password_set
                                  ? 'App Password saved (re-enter to change)'
                                  : '16-char Google App Password'
                              }
                              className="min-w-0 flex-1 rounded-lg border border-white/[0.07] bg-[#0b0b0b] px-2.5 py-1 text-[11px] text-white placeholder-neutral-500 focus:outline-none"
                            />
                            <button
                              type="submit"
                              disabled={savingWatchers || !gmailEmailDraft.trim()}
                              className="btn-interactive rounded-lg bg-[#2a2a2a] px-2.5 py-1 text-[11px] text-white hover:bg-white hover:text-black disabled:opacity-40"
                            >
                              Save
                            </button>
                          </div>
                          {watcherStatus?.gmail.last_error && (
                            <p className="text-[10px] text-rose-400">{watcherStatus.gmail.last_error}</p>
                          )}
                        </form>
                      </div>

                      {/* VIP / Mute Rules */}
                      <div className="space-y-2 rounded-xl border border-white/[0.07] bg-[#121212] p-2.5 text-xs">
                        <span className="font-semibold text-neutral-200">VIP & Mute Rules</span>
                        <form onSubmit={handleAddAlertRule} className="space-y-1.5">
                          <div className="flex gap-1">
                            <select
                              value={ruleSource}
                              onChange={e => setRuleSource(e.target.value as 'all' | 'whatsapp' | 'gmail')}
                              className="rounded-lg border border-white/[0.07] bg-[#0b0b0b] px-1.5 py-1 text-[11px] text-neutral-200"
                            >
                              <option value="all">all</option>
                              <option value="whatsapp">whatsapp</option>
                              <option value="gmail">gmail</option>
                            </select>
                            <select
                              value={ruleType}
                              onChange={e => setRuleType(e.target.value as 'vip' | 'mute' | 'keyword')}
                              className="rounded-lg border border-white/[0.07] bg-[#0b0b0b] px-1.5 py-1 text-[11px] text-neutral-200"
                            >
                              <option value="vip">vip</option>
                              <option value="mute">mute</option>
                              <option value="keyword">keyword</option>
                            </select>
                          </div>
                          <div className="flex gap-1">
                            <input
                              type="text"
                              value={rulePattern}
                              onChange={e => setRulePattern(e.target.value)}
                              placeholder="Sender or keyword (e.g. Mom, OTP)"
                              className="min-w-0 flex-1 rounded-lg border border-white/[0.07] bg-[#0b0b0b] px-2.5 py-1 text-[11px] text-white placeholder-neutral-500 focus:outline-none"
                            />
                            <button
                              type="submit"
                              className="btn-interactive rounded-lg bg-[#2a2a2a] px-2.5 py-1 text-[11px] text-white hover:bg-white hover:text-black"
                            >
                              <Plus className="h-3.5 w-3.5" />
                            </button>
                          </div>
                        </form>
                        {alertRules.length > 0 && (
                          <div className="space-y-1">
                            {alertRules.map(rule => (
                              <div
                                key={rule.id}
                                className="flex items-center justify-between rounded-lg bg-[#0b0b0b] px-2 py-1 text-[11px]"
                              >
                                <span className="truncate text-neutral-300">
                                  <span className="uppercase text-neutral-500">[{rule.source}/{rule.rule_type}]</span>{' '}
                                  {rule.pattern}
                                </span>
                                <button
                                  type="button"
                                  onClick={() =>
                                    void api.deleteAlertRule(rule.id).then(() => void refreshSidebarData())
                                  }
                                  className="text-neutral-500 hover:text-rose-400"
                                >
                                  <Trash2 className="h-3 w-3" />
                                </button>
                              </div>
                            ))}
                          </div>
                        )}
                      </div>
                    </div>
                  )}

                  {rightTab === 'reminders' && (
                    <div className="flex min-h-0 flex-1 flex-col gap-3">
                      <form onSubmit={handleCreateReminder} className="space-y-1.5">
                        <input
                          type="text"
                          value={remTitle}
                          onChange={e => setRemTitle(e.target.value)}
                          placeholder="Reminder title..."
                          className="w-full rounded-xl border border-white/[0.07] bg-[#0d0d0d] px-3 py-1.5 text-xs text-white placeholder-neutral-500 focus:border-white/20 focus:outline-none"
                        />
                        <div className="flex gap-1.5">
                          <input
                            type="text"
                            value={remWhen}
                            onChange={e => setRemWhen(e.target.value)}
                            placeholder="7 PM / in 15 minutes"
                            className="min-w-0 flex-1 rounded-xl border border-white/[0.07] bg-[#0d0d0d] px-3 py-1.5 text-xs text-white placeholder-neutral-500 focus:border-white/20 focus:outline-none"
                          />
                          <button
                            type="submit"
                            className="btn-interactive flex items-center gap-1 rounded-xl bg-[#2a2a2a] px-3 py-1.5 text-xs font-medium text-white hover:bg-white hover:text-black"
                          >
                            <Plus className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </form>

                      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
                        {reminders.length === 0 ? (
                          <p className="py-6 text-center text-xs text-neutral-500">
                            No reminders.
                          </p>
                        ) : (
                          reminders.map(r => (
                            <div
                              key={r.id}
                              className="flex items-start justify-between gap-2 rounded-xl border border-white/[0.07] bg-[#121212] p-2.5 text-xs"
                            >
                              <div className="min-w-0">
                                <p className="font-medium text-neutral-200">{r.title}</p>
                                <p className="mt-0.5 text-[11px] text-neutral-500">
                                  {formatTimeShort(r.remind_at)} · {r.status}
                                </p>
                              </div>
                              {r.status === 'pending' && (
                                <button
                                  type="button"
                                  onClick={() => void handleCancelReminder(r.id)}
                                  className="rounded p-1 text-neutral-500 hover:bg-white/[0.06] hover:text-rose-400"
                                >
                                  <Trash2 className="h-3.5 w-3.5" />
                                </button>
                              )}
                            </div>
                          ))
                        )}
                      </div>
                    </div>
                  )}

                  {rightTab === 'memories' && (
                    <div className="flex min-h-0 flex-1 flex-col gap-3">
                      <form onSubmit={handleCreateMemory} className="space-y-1.5">
                        <div className="flex gap-1.5">
                          <select
                            value={memCategory}
                            onChange={e => setMemCategory(e.target.value)}
                            className="rounded-xl border border-white/[0.07] bg-[#0d0d0d] px-2 py-1.5 text-xs text-neutral-200 focus:outline-none"
                          >
                            <option value="preference">preference</option>
                            <option value="project">project</option>
                            <option value="fact">fact</option>
                          </select>
                          <input
                            type="text"
                            value={memKey}
                            onChange={e => setMemKey(e.target.value)}
                            placeholder="Key"
                            className="min-w-0 flex-1 rounded-xl border border-white/[0.07] bg-[#0d0d0d] px-2.5 py-1.5 text-xs text-white placeholder-neutral-500 focus:border-white/20 focus:outline-none"
                          />
                        </div>
                        <div className="flex gap-1.5">
                          <input
                            type="text"
                            value={memValue}
                            onChange={e => setMemValue(e.target.value)}
                            placeholder="Value"
                            className="min-w-0 flex-1 rounded-xl border border-white/[0.07] bg-[#0d0d0d] px-2.5 py-1.5 text-xs text-white placeholder-neutral-500 focus:border-white/20 focus:outline-none"
                          />
                          <button
                            type="submit"
                            className="btn-interactive flex items-center gap-1 rounded-xl bg-[#2a2a2a] px-3 py-1.5 text-xs font-medium text-white hover:bg-white hover:text-black"
                          >
                            <Plus className="h-3.5 w-3.5" />
                          </button>
                        </div>
                      </form>

                      <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
                        {memories.length === 0 ? (
                          <p className="py-6 text-center text-xs text-neutral-500">
                            No saved memories.
                          </p>
                        ) : (
                          memories.map(m => (
                            <div
                              key={m.id}
                              className="flex items-start justify-between gap-2 rounded-xl border border-white/[0.07] bg-[#121212] p-2.5 text-xs"
                            >
                              <div className="min-w-0">
                                <span className="inline-block rounded bg-white/[0.07] px-1.5 py-0.5 text-[10px] uppercase tracking-wider text-neutral-300">
                                  {m.category}
                                </span>
                                <p className="mt-1 font-medium text-neutral-200">{m.key}</p>
                                <p className="break-words text-neutral-400">{m.value}</p>
                              </div>
                              <button
                                type="button"
                                onClick={() => void handleDeleteMemory(m.id)}
                                className="rounded p-1 text-neutral-500 hover:bg-white/[0.06] hover:text-rose-400"
                              >
                                <Trash2 className="h-3.5 w-3.5" />
                              </button>
                            </div>
                          ))
                        )}
                      </div>
                    </div>
                  )}

                  {rightTab === 'tasks' && (
                    <div className="min-h-0 flex-1 space-y-2 overflow-y-auto pr-1">
                      {tasks.length === 0 ? (
                        <p className="py-6 text-center text-xs text-neutral-500">No tasks yet.</p>
                      ) : (
                        tasks.map(t => (
                          <div
                            key={t.id}
                            className="rounded-xl border border-white/[0.07] bg-[#121212] p-2.5 text-xs"
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate font-medium text-neutral-200">
                                {t.title}
                              </span>
                              <span className="shrink-0 rounded bg-white/[0.07] px-1.5 py-0.5 text-[10px] uppercase text-neutral-400">
                                {t.status}
                              </span>
                            </div>
                            {t.result_summary && (
                              <p className="mt-1 line-clamp-3 text-[11px] text-neutral-400">
                                {t.result_summary}
                              </p>
                            )}
                          </div>
                        ))
                      )}
                    </div>
                  )}
                </motion.aside>
              )}
            </AnimatePresence>
          </div>
        )}
      </div>
    </MotionConfig>
  );
}

export default App;

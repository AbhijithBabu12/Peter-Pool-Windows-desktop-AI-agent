import type { MemoryItem, StepResult } from '../api';

export interface UiMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  imageUrl?: string;
  imageName?: string;
  fileName?: string;
  fileSize?: number;
  intent?: string;
  modelUsed?: string;
  steps?: StepResult[];
  savedMemory?: MemoryItem | null;
  error?: boolean;
}

export interface PendingAttachment {
  file: File;
  kind: 'image' | 'file';
  previewUrl?: string;
  name: string;
  sizeBytes: number;
}

export type PendingImageAttachment = PendingAttachment;

export function formatBytesShort(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 1024) return `${Math.max(0, bytes)} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export type RightTab = 'alerts' | 'reminders' | 'memories' | 'tasks';
export type ViewMode = 'console' | 'hud' | 'mini';
export type ProviderChoice = 'local' | 'groq' | 'gemini';

export interface VoicePreset {
  id: string;
  label: string;
  style: string;
}

export interface SpeechRecognitionResultEventLike {
  results: ArrayLike<ArrayLike<{ transcript: string }> & { isFinal: boolean }>;
}

export interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  continuous: boolean;
  onresult: ((event: SpeechRecognitionResultEventLike) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

export interface PyWebViewBridge {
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
  list_input_devices?: () => Promise<Array<{ id: string; label: string }>>;
  set_input_device?: (deviceName: string) => Promise<{ input_device?: string }>;
  toggle_wake_word?: () => Promise<{ wake_enabled?: boolean; error?: string }>;
  get_voice_prefs?: () => Promise<{
    wake_enabled?: boolean;
    tts_voice?: string;
    input_device?: string;
    wake_error?: string;
  }>;
}

export const QUICK_COMMANDS = [
  'What time is it and how is my battery?',
  'Open YouTube',
  'Play blinding lights on Spotify',
  'Open Notepad and write a short summary of Kakarot',
];

export const FALLBACK_CATALOG: Record<string, string[]> = {
  local: ['qwen2.5-1.5b-q4_k_m.gguf'],
  groq: ['qwen/qwen3.8-27b', 'openai/gpt-oss-120b', 'openai/gpt-oss-20b', 'allam-2-7b'],
  gemini: ['gemini-3.1-flash-lite', 'gemini-3.5-flash', 'gemini-2.5-flash', 'gemini-2.5-pro'],
};

export const AMICRO_EASE: [number, number, number, number] = [0.16, 1, 0.3, 1];
export const AMICRO_EXIT: [number, number, number, number] = [0.25, 0.46, 0.45, 0.94];

export function formatTimeShort(iso: string): string {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return date.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export function getInitialViewMode(): ViewMode {
  if (typeof window === 'undefined') return 'console';
  const mode = new URLSearchParams(window.location.search).get('mode');
  if (mode === 'hud') return 'hud';
  if (mode === 'mini') return 'mini';
  return 'console';
}

export function isTransparentQuery(): boolean {
  if (typeof window === 'undefined') return false;
  return new URLSearchParams(window.location.search).get('transparent') === '1';
}

export function getBridge(): PyWebViewBridge | null {
  if (typeof window === 'undefined') return null;
  const w = window as unknown as { pywebview?: { api?: PyWebViewBridge } };
  return w.pywebview?.api ?? null;
}

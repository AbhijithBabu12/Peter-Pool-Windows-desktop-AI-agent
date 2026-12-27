import { useEffect, useRef, type RefObject } from 'react';
import type { AppAlert, ImageAnalyzeResponse, ReminderNotification } from '../api';
import { getBridge, type UiMessage, type ViewMode } from '../types/app';

export interface UseHudBridgeSyncOptions {
  viewMode: ViewMode;
  setViewMode: (mode: ViewMode | ((prev: ViewMode) => ViewMode)) => void;
  setMorphClass: (cls: string) => void;
  morphTimerRef: RefObject<number | null>;
  transparentMode: boolean;
  switchViewMode: (mode: ViewMode) => void;
  hudRootRef: RefObject<HTMLDivElement | null>;
  running: boolean;
  voiceProcessing: boolean;
  voiceError: string | null;
  liveStage: { agent: string; message: string } | null;
  liveReply: string;
  latestAssistantMsg?: UiMessage;
  activeReminderAlertsCount: number;
  activeAppAlertsCount: number;
  lastReminderSeqRef: RefObject<number>;
  lastAppAlertSeqRef: RefObject<number>;
  onNewChat: () => void;
  onStopRunning: () => void;
  onLoadConversation: (cid: number) => void;
  onRefreshSidebarData: () => void;
  onVoiceTranscript: (text: string, autoSpeak?: boolean) => void;
  onVoicePartial: (text: string) => void;
  onVoiceState: (active: boolean, err?: string) => void;
  onVoiceProcessing: (active: boolean, label?: string) => void;
  onSpeakState: (speaking: boolean, msgId?: string | null) => void;
  onWakeState: (enabled: boolean, err?: string) => void;
  onReminderTriggered: (item: ReminderNotification) => void;
  onAlertTriggered: (item: AppAlert) => void;
  onImageAnalyzed?: (payload: ImageAnalyzeResponse) => void;
}

export function useHudBridgeSync({
  viewMode,
  setViewMode,
  setMorphClass,
  morphTimerRef,
  transparentMode,
  switchViewMode,
  hudRootRef,
  running,
  voiceProcessing,
  voiceError,
  liveStage,
  liveReply,
  latestAssistantMsg,
  activeReminderAlertsCount,
  activeAppAlertsCount,
  lastReminderSeqRef,
  lastAppAlertSeqRef,
  onNewChat,
  onStopRunning,
  onLoadConversation,
  onRefreshSidebarData,
  onVoiceTranscript,
  onVoicePartial,
  onVoiceState,
  onVoiceProcessing,
  onSpeakState,
  onWakeState,
  onReminderTriggered,
  onAlertTriggered,
  onImageAnalyzed,
}: UseHudBridgeSyncOptions) {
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
  }, [hudRootRef, latestAssistantMsg, running, transparentMode, viewMode]);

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
  }, [
    activeAppAlertsCount,
    activeReminderAlertsCount,
    hudRootRef,
    latestAssistantMsg,
    running,
    transparentMode,
    viewMode,
    voiceError,
    voiceProcessing,
  ]);

  // Listen for native desktop_hud hooks (mode changes from tray/hotkey & native voice events)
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
      __peterPoolImageAnalyzed?: (payload: ImageAnalyzeResponse) => void;
      __peterPoolAbortRun?: () => void;
    };

    win.__peterPoolPrepareMode = (mode: ViewMode) => {
      document.documentElement.classList.toggle(
        'transparent-window',
        transparentMode && mode !== 'console',
      );
      if (mode !== viewMode) setViewMode(mode);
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
      onNewChat();
      switchViewMode('hud');
    };
    win.__peterPoolLoadConv = (cid: number) => {
      onLoadConversation(cid);
      onRefreshSidebarData();
    };
    win.__peterPoolVoiceTranscript = onVoiceTranscript;
    win.__peterPoolVoicePartial = onVoicePartial;
    win.__peterPoolVoiceState = onVoiceState;
    win.__peterPoolVoiceProcessing = onVoiceProcessing;
    win.__peterPoolSpeakState = onSpeakState;
    win.__peterPoolWakeState = onWakeState;
    win.__peterPoolReminderTriggered = (item: ReminderNotification) => {
      if (item && typeof item.seq === 'number') {
        if (item.seq > lastReminderSeqRef.current) lastReminderSeqRef.current = item.seq;
        onReminderTriggered(item);
      }
    };
    win.__peterPoolAlertTriggered = (item: AppAlert) => {
      if (item && typeof item.seq === 'number') {
        if (item.seq > lastAppAlertSeqRef.current) lastAppAlertSeqRef.current = item.seq;
        onAlertTriggered(item);
      }
    };
    win.__peterPoolImageAnalyzed = (payload: ImageAnalyzeResponse) => {
      onImageAnalyzed?.(payload);
    };
    win.__peterPoolAbortRun = onStopRunning;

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
      delete win.__peterPoolImageAnalyzed;
      delete win.__peterPoolAbortRun;
    };
  });

  // Throttle streaming status sync back to native Dynamic Island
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
}

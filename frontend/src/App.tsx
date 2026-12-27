import { useCallback, useEffect, useRef, useState, type ClipboardEvent } from 'react';
import { MotionConfig } from 'motion/react';

import {
  api,
  type AgentRunResponse,
  type ConversationMessage,
  type ImageAnalyzeResponse,
  type StepResult,
} from './api';
import Aurora from './components/reactbits/Aurora/Aurora';
import { ConsoleView } from './components/ConsoleView';
import { IslandView } from './components/IslandView';
import { OverlayView } from './components/OverlayView';
import { useHudBridgeSync } from './hooks/useHudBridgeSync';
import { useVoiceAndTts } from './hooks/useVoiceAndTts';
import { useWorkspaceSync } from './hooks/useWorkspaceSync';
import {
  getBridge,
  getInitialViewMode,
  isTransparentQuery,
  type PendingImageAttachment,
  type UiMessage,
  type ViewMode,
} from './types/app';

export function App() {
  const [viewMode, setViewMode] = useState<ViewMode>(getInitialViewMode);
  const [morphClass, setMorphClass] = useState('');
  const [transparentMode] = useState<boolean>(isTransparentQuery);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const [activeConvId, setActiveConvId] = useState<number | null>(null);
  const [messages, setMessages] = useState<UiMessage[]>([]);
  const [input, setInput] = useState('');
  const [running, setRunning] = useState(false);
  const [liveStage, setLiveStage] = useState<{ agent: string; message: string } | null>(null);
  const [liveReply, setLiveReply] = useState('');
  const [liveModelUsed, setLiveModelUsed] = useState('');
  const [liveSteps, setLiveSteps] = useState<StepResult[]>([]);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [pendingImage, setPendingImage] = useState<PendingImageAttachment | null>(null);

  const morphTimerRef = useRef<number | null>(null);
  const abortRef = useRef<AbortController | null>(null);
  const copyTimerRef = useRef<number | null>(null);
  const hudInputRef = useRef<HTMLTextAreaElement>(null);
  const hudRootRef = useRef<HTMLDivElement>(null);
  const feedBottomRef = useRef<HTMLDivElement>(null);
  const sendRef = useRef<(promptOverride?: string, forceSpeak?: boolean) => void>(() => {});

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

  const voice = useVoiceAndTts({
    transparentMode,
    onSetInput: setInput,
    onSubmitVoiceText: (text, forceSpeak) => sendRef.current(text, forceSpeak),
  });

  const ws = useWorkspaceSync({
    voiceOutput: voice.voiceOutput,
    speakText: voice.speakText,
    onTriggerOpenSource: cmd => sendRef.current(cmd),
  });

  const copyText = useCallback((text: string, id: string) => {
    const finish = () => {
      setCopiedId(id);
      if (copyTimerRef.current !== null) window.clearTimeout(copyTimerRef.current);
      copyTimerRef.current = window.setTimeout(() => setCopiedId(null), 1500);
    };
    if (navigator.clipboard?.writeText) {
      void navigator.clipboard.writeText(text).then(finish).catch(() => {});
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

  const handleStopRunning = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    voice.stopSpeaking();
    if (voice.listening) {
      voice.recognitionRef.current?.stop();
      voice.setListening(false);
    }
    setRunning(false);
    voice.setVoiceProcessing(false);
    voice.setVoiceStageMsg('');
    setLiveStage(null);
    setLiveReply('');
    setLiveModelUsed('');
    setLiveSteps([]);
    setMessages(prev => [
      ...prev,
      { id: `stop-${Date.now()}`, role: 'assistant', content: 'Stopped.', modelUsed: 'stopped' },
    ]);
  }, [voice]);

  const loadConversation = useCallback(
    async (convId: number) => {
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
        ws.setPanelError(err instanceof Error ? err.message : 'Failed to load conversation');
      }
    },
    [ws],
  );

  const handleNewChat = useCallback(() => {
    voice.stopSpeaking();
    setActiveConvId(null);
    setMessages([]);
    setPendingImage(prev => {
      if (prev?.previewUrl) URL.revokeObjectURL(prev.previewUrl);
      return null;
    });
    ws.setPanelError(null);
  }, [voice, ws]);

  const handleAttachImage = useCallback((file: File) => {
    const isImg =
      file.type.startsWith('image/') ||
      /\.(png|jpe?g|webp|bmp|gif|jfif|tiff?)$/i.test(file.name || '');
    const previewUrl = isImg ? URL.createObjectURL(file) : undefined;
    setPendingImage(prev => {
      if (prev?.previewUrl) URL.revokeObjectURL(prev.previewUrl);
      return {
        file,
        kind: isImg ? 'image' : 'file',
        previewUrl,
        name: file.name || (isImg ? 'pasted-image.png' : 'uploaded-file.txt'),
        sizeBytes: file.size || 0,
      };
    });
  }, []);

  const handleClearImage = useCallback(() => {
    setPendingImage(prev => {
      if (prev?.previewUrl) URL.revokeObjectURL(prev.previewUrl);
      return null;
    });
  }, []);

  const handlePasteImage = useCallback(
    (e: ClipboardEvent) => {
      const items = e.clipboardData?.items;
      if (!items) return;
      for (let i = 0; i < items.length; i += 1) {
        const item = items[i];
        if (item.kind === 'file') {
          const file = item.getAsFile();
          if (file) {
            e.preventDefault();
            handleAttachImage(file);
            return;
          }
        }
      }
    },
    [handleAttachImage],
  );

  const handleSend = useCallback(
    async (promptOverride?: string, forceSpeak = false) => {
      const text = (promptOverride ?? input).trim();
      const attached = !promptOverride ? pendingImage : null;
      if ((!text && !attached) || running) return;
      if (!promptOverride) setInput('');
      ws.setPanelError(null);

      if (attached) {
        setPendingImage(null);
        setMessages(prev => [
          ...prev,
          {
            id: `u-${Date.now()}`,
            role: 'user',
            content:
              text ||
              (attached.kind === 'image'
                ? `Extract text (OCR): ${attached.name}`
                : `Analyze file: ${attached.name}`),
            imageUrl: attached.previewUrl,
            imageName: attached.kind === 'image' ? attached.name : undefined,
            fileName: attached.kind === 'file' ? attached.name : undefined,
            fileSize: attached.kind === 'file' ? attached.sizeBytes : undefined,
          },
        ]);
      } else {
        setMessages(prev => [...prev, { id: `u-${Date.now()}`, role: 'user', content: text }]);
      }

      voice.setVoiceProcessing(false);
      voice.setVoiceStageMsg('');
      setRunning(true);
      setLiveStage({
        agent: attached ? (attached.kind === 'image' ? 'vision' : 'reader') : 'triage',
        message: attached ? `Reading ${attached.name}...` : 'Routing...',
      });
      setLiveReply('');
      setLiveModelUsed('');
      setLiveSteps([]);

      const controller = new AbortController();
      abortRef.current = controller;
      try {
        if (attached) {
          const res =
            attached.kind === 'image'
              ? await api.analyzeImage(attached.file, text, 'auto', activeConvId, controller.signal)
              : await api.analyzeFile(attached.file, text, activeConvId, controller.signal);
          setActiveConvId(res.conversation_id);
          setMessages(prev => [
            ...prev,
            {
              id: `a-${Date.now()}`,
              role: 'assistant',
              content: res.reply,
              intent: attached.kind === 'image' ? 'vision' : 'file',
              modelUsed: res.model_used,
            },
          ]);
          if ((voice.voiceOutput || forceSpeak) && res.reply) {
            voice.speakText(res.reply, `auto-${Date.now()}`);
          }
          void ws.refreshSidebarData();
          return;
        }

        const res: AgentRunResponse = await api.runAgentStream(
          text,
          activeConvId,
          evt => {
            if (evt.type === 'stage') setLiveStage({ agent: evt.agent, message: evt.message });
            else if (evt.type === 'token') {
              setLiveReply(prev => prev + evt.delta);
              if (evt.model_used) setLiveModelUsed(evt.model_used);
            } else if (evt.type === 'step') setLiveSteps(prev => [...prev, evt.step]);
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
        if ((voice.voiceOutput || forceSpeak) && res.reply) {
          voice.speakText(res.reply, `auto-${Date.now()}`);
        }
        void ws.refreshSidebarData();
      } catch (err) {
        if (err instanceof DOMException && err.name === 'AbortError') return;
        const message = err instanceof Error ? err.message : 'Request failed';
        setMessages(prev => [
          ...prev,
          { id: `err-${Date.now()}`, role: 'assistant', content: message, error: true },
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
    [activeConvId, input, pendingImage, running, voice, ws],
  );

  sendRef.current = (text, forceSpeak) => {
    void handleSend(text, forceSpeak);
  };

  useEffect(() => {
    feedBottomRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, running]);

  const latestAssistantMsg = [...messages].reverse().find(m => m.role === 'assistant');
  const latestUserMsg = [...messages].reverse().find(m => m.role === 'user');
  const floatingTransparent = transparentMode && viewMode !== 'console';

  useHudBridgeSync({
    viewMode,
    setViewMode,
    setMorphClass,
    morphTimerRef,
    transparentMode,
    switchViewMode,
    hudRootRef,
    running,
    voiceProcessing: voice.voiceProcessing,
    voiceError: voice.voiceError,
    liveStage,
    liveReply,
    latestAssistantMsg,
    activeReminderAlertsCount: ws.activeReminderAlerts.length,
    activeAppAlertsCount: ws.activeAppAlerts.length,
    lastReminderSeqRef: ws.lastReminderSeqRef,
    lastAppAlertSeqRef: ws.lastAppAlertSeqRef,
    onNewChat: handleNewChat,
    onStopRunning: handleStopRunning,
    onLoadConversation: cid => void loadConversation(cid),
    onRefreshSidebarData: () => void ws.refreshSidebarData(),
    onVoiceTranscript: (text, autoSpeak) => {
      voice.setListening(false);
      setInput('');
      if (text.trim()) {
        setViewMode(v => (v === 'mini' ? 'hud' : v));
        void handleSend(text.trim(), Boolean(autoSpeak));
      } else {
        voice.setVoiceProcessing(false);
        voice.setVoiceStageMsg('');
      }
    },
    onVoicePartial: setInput,
    onVoiceState: (active, err) => {
      voice.setListening(active);
      if (err) {
        voice.setVoiceError(err);
        voice.setVoiceProcessing(false);
        voice.setVoiceStageMsg('');
      }
    },
    onVoiceProcessing: (active, label) => {
      voice.setVoiceProcessing(Boolean(active));
      voice.setVoiceStageMsg(active ? (label || 'Transcribing...') : '');
    },
    onSpeakState: (speaking, msgId) => voice.setSpeakingId(speaking ? (msgId || '__tts__') : null),
    onWakeState: (enabled, err) => {
      voice.setWakeEnabled(Boolean(enabled));
      if (err) voice.setVoiceError(err);
    },
    onReminderTriggered: item => ws.pushReminderAlerts([item], false),
    onAlertTriggered: item => ws.pushAppAlerts([item], false),
    onImageAnalyzed: (payload: ImageAnalyzeResponse) => {
      if (typeof payload.conversation_id === 'number') setActiveConvId(payload.conversation_id);
      const q = (payload.prompt || '').trim();
      setMessages(prev => [
        ...prev,
        {
          id: `u-ocr-${Date.now()}`,
          role: 'user',
          content: q ? `[Image: ${payload.filename}] ${q}` : `Extract text (OCR): ${payload.filename}`,
        },
        {
          id: `a-ocr-${Date.now() + 1}`,
          role: 'assistant',
          content: payload.reply,
          intent: 'vision',
          modelUsed: payload.model_used,
        },
      ]);
      void ws.refreshSidebarData();
    },
  });

  return (
    <MotionConfig reducedMotion="user">
      <div
        className={`relative w-full overflow-hidden font-sans text-[#f0f0f0] ${
          floatingTransparent ? 'h-screen bg-[#0b0b0b]' : 'min-h-screen bg-[#121212]'
        }`}
      >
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

        {viewMode === 'mini' && (
          <IslandView
            floatingTransparent={floatingTransparent}
            transparentMode={transparentMode}
            activeBrainText={ws.activeBrainText}
            running={running}
            listening={voice.listening}
            onNewChatAndOpenHud={() => {
              handleNewChat();
              setViewMode('hud');
            }}
            onStopRunning={handleStopRunning}
            onToggleVoice={voice.toggleVoiceInput}
            onOpenOverlay={() => setViewMode('hud')}
          />
        )}

        {viewMode === 'hud' && (
          <OverlayView
            floatingTransparent={floatingTransparent}
            transparentMode={transparentMode}
            morphClass={morphClass}
            hudRootRef={hudRootRef}
            hudInputRef={hudInputRef}
            activeProvider={ws.activeProvider}
            providerModels={ws.providerModels}
            selectedModel={ws.selectedModel}
            switchingProvider={ws.switchingProvider}
            onSelectProviderOrModel={(p, m) => void ws.switchProviderOrModel(p, m)}
            onSwitchViewMode={switchViewMode}
            activeReminderAlerts={ws.activeReminderAlerts}
            activeAppAlerts={ws.activeAppAlerts}
            onDismissReminderAlert={ws.dismissReminderAlert}
            onOpenAlertSourceApp={ws.openAlertSourceApp}
            onDismissAppAlertBanner={ws.dismissAppAlertBanner}
            input={input}
            onInputChange={setInput}
            onSend={text => void handleSend(text)}
            onStopRunning={handleStopRunning}
            listening={voice.listening}
            voiceProcessing={voice.voiceProcessing}
            voiceStageMsg={voice.voiceStageMsg}
            voiceError={voice.voiceError}
            running={running}
            onToggleVoice={voice.toggleVoiceInput}
            wakeEnabled={voice.wakeEnabled}
            onToggleWakeWord={voice.handleToggleWakeWord}
            onNewChat={handleNewChat}
            liveStage={liveStage}
            liveModelUsed={liveModelUsed}
            liveReply={liveReply}
            latestUserMsg={latestUserMsg}
            latestAssistantMsg={latestAssistantMsg}
            copiedId={copiedId}
            onCopyText={copyText}
            speakingId={voice.speakingId}
            onSpeakText={voice.speakText}
            ttsVoice={voice.ttsVoice}
            voicePresets={voice.voicePresets}
            onVoiceChange={voice.handleVoiceChange}
            pendingImage={pendingImage}
            onAttachImage={handleAttachImage}
            onClearImage={handleClearImage}
            onPasteImage={handlePasteImage}
          />
        )}

        {viewMode === 'console' && (
          <ConsoleView
            morphClass={morphClass}
            transparentMode={transparentMode}
            conversations={ws.conversations}
            activeConvId={activeConvId}
            onNewChat={handleNewChat}
            onLoadConversation={id => void loadConversation(id)}
            health={ws.health}
            llmHealth={ws.llmHealth}
            checkingPhone={ws.checkingPhone}
            onCheckConnectivity={() => void ws.checkConnectivity()}
            editingPhoneUrl={ws.editingPhoneUrl}
            onToggleEditingPhoneUrl={() => ws.setEditingPhoneUrl(v => !v)}
            onCloseEditingPhoneUrl={() => ws.setEditingPhoneUrl(false)}
            phoneUrlDraft={ws.phoneUrlDraft}
            onPhoneUrlDraftChange={ws.setPhoneUrlDraft}
            smartKeyDraft={ws.smartKeyDraft}
            onSmartKeyDraftChange={ws.setSmartKeyDraft}
            onSaveAdvancedConfig={ws.handleSaveAdvancedConfig}
            activeProvider={ws.activeProvider}
            providerModels={ws.providerModels}
            selectedModel={ws.selectedModel}
            switchingProvider={ws.switchingProvider}
            onSelectProviderOrModel={(p, m) => void ws.switchProviderOrModel(p, m)}
            activeBrainText={ws.activeBrainText}
            ttsVoice={voice.ttsVoice}
            voicePresets={voice.voicePresets}
            onVoiceChange={voice.handleVoiceChange}
            inputDevices={voice.inputDevices}
            inputDevice={voice.inputDevice}
            onInputDeviceChange={voice.handleInputDeviceChange}
            speakingId={voice.speakingId}
            onStopSpeaking={voice.stopSpeaking}
            wakeEnabled={voice.wakeEnabled}
            onToggleWakeWord={voice.handleToggleWakeWord}
            voiceOutput={voice.voiceOutput}
            onToggleVoiceOutput={voice.toggleVoiceOutput}
            onSwitchViewMode={switchViewMode}
            drawerOpen={drawerOpen}
            onToggleDrawer={() => setDrawerOpen(v => !v)}
            unreadAlertCount={ws.unreadAlertCount}
            pendingRemindersCount={ws.pendingRemindersCount}
            memoriesCount={ws.memories.length}
            activeReminderAlerts={ws.activeReminderAlerts}
            activeAppAlerts={ws.activeAppAlerts}
            onDismissReminderAlert={ws.dismissReminderAlert}
            onOpenAlertSourceApp={ws.openAlertSourceApp}
            onDismissAppAlertBanner={ws.dismissAppAlertBanner}
            messages={messages}
            running={running}
            voiceProcessing={voice.voiceProcessing}
            voiceStageMsg={voice.voiceStageMsg}
            liveStage={liveStage}
            liveModelUsed={liveModelUsed}
            liveReply={liveReply}
            liveSteps={liveSteps}
            feedBottomRef={feedBottomRef}
            copiedId={copiedId}
            onCopyText={copyText}
            onSpeakText={voice.speakText}
            onStopRunning={handleStopRunning}
            voiceError={voice.voiceError}
            listening={voice.listening}
            onToggleVoice={voice.toggleVoiceInput}
            input={input}
            onInputChange={setInput}
            onSend={text => void handleSend(text)}
            pendingImage={pendingImage}
            onAttachImage={handleAttachImage}
            onClearImage={handleClearImage}
            onPasteImage={handlePasteImage}
            workspaceDrawerProps={{
              rightTab: ws.rightTab,
              onRightTabChange: ws.setRightTab,
              panelError: ws.panelError,
              unreadAlertCount: ws.unreadAlertCount,
              pendingRemindersCount: ws.pendingRemindersCount,
              alerts: ws.alerts,
              alertFilter: ws.alertFilter,
              onAlertFilterChange: ws.setAlertFilter,
              checkingAlerts: ws.checkingAlerts,
              onCheckAlertsNow: () => void ws.handleCheckAlertsNow(),
              onDismissAlert: id => void ws.handleDismissAlert(id),
              onOpenAlertSourceApp: ws.openAlertSourceApp,
              onRefreshSidebarData: () => void ws.refreshSidebarData(),
              watcherStatus: ws.watcherStatus,
              savingWatchers: ws.savingWatchers,
              onToggleWatcher: (f, v) => void ws.handleToggleWatcher(f, v),
              gmailEmailDraft: ws.gmailEmailDraft,
              onGmailEmailDraftChange: ws.setGmailEmailDraft,
              gmailPasswordDraft: ws.gmailPasswordDraft,
              onGmailPasswordDraftChange: ws.setGmailPasswordDraft,
              onSaveGmailConfig: ws.handleSaveGmailConfig,
              ruleSource: ws.ruleSource,
              onRuleSourceChange: ws.setRuleSource,
              ruleType: ws.ruleType,
              onRuleTypeChange: ws.setRuleType,
              rulePattern: ws.rulePattern,
              onRulePatternChange: ws.setRulePattern,
              onAddAlertRule: ws.handleAddAlertRule,
              alertRules: ws.alertRules,
              reminders: ws.reminders,
              remTitle: ws.remTitle,
              onRemTitleChange: ws.setRemTitle,
              remWhen: ws.remWhen,
              onRemWhenChange: ws.setRemWhen,
              onCreateReminder: ws.handleCreateReminder,
              onCancelReminder: id => void ws.handleCancelReminder(id),
              memories: ws.memories,
              memCategory: ws.memCategory,
              onMemCategoryChange: ws.setMemCategory,
              memKey: ws.memKey,
              onMemKeyChange: ws.setMemKey,
              memValue: ws.memValue,
              onMemValueChange: ws.setMemValue,
              onCreateMemory: ws.handleCreateMemory,
              onDeleteMemory: id => void ws.handleDeleteMemory(id),
              tasks: ws.tasks,
            }}
          />
        )}
      </div>
    </MotionConfig>
  );
}

export default App;

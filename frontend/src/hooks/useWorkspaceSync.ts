import { useCallback, useEffect, useRef, useState } from 'react';
import {
  api,
  type AlertRule,
  type AlertWatcherStatus,
  type AppAlert,
  type ConversationSummary,
  type HealthResponse,
  type LlmHealthResponse,
  type MemoryItem,
  type ModelConfigStatus,
  type ReminderItem,
  type ReminderNotification,
  type TaskItem,
} from '../api';
import {
  FALLBACK_CATALOG,
  getBridge,
  type ProviderChoice,
  type RightTab,
} from '../types/app';

export interface UseWorkspaceSyncOptions {
  voiceOutput: boolean;
  speakText: (text: string, msgId?: string) => void;
  onTriggerOpenSource?: (cmd: string) => void;
}

export function useWorkspaceSync({
  voiceOutput,
  speakText,
  onTriggerOpenSource,
}: UseWorkspaceSyncOptions) {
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

  const [remTitle, setRemTitle] = useState('');
  const [remWhen, setRemWhen] = useState('in 15 minutes');
  const [memKey, setMemKey] = useState('');
  const [memValue, setMemValue] = useState('');
  const [memCategory, setMemCategory] = useState('preference');
  const [panelError, setPanelError] = useState<string | null>(null);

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

  const playChime = (f1: number, f2: number, vol: number, dur: number) => {
    if (typeof window === 'undefined' || !('AudioContext' in window)) return;
    try {
      const ctx = new window.AudioContext();
      const now = ctx.currentTime;
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      osc.type = 'sine';
      osc.frequency.setValueAtTime(f1, now);
      osc.frequency.setValueAtTime(f2, now + 0.1);
      gain.gain.setValueAtTime(vol, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + dur);
      osc.connect(gain);
      gain.connect(ctx.destination);
      osc.start(now);
      osc.stop(now + dur);
    } catch {
      // ignore autoplay restriction
    }
  };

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
      if (playWebAudio) playChime(660, 880, 0.08, 0.35);
      if (voiceOutput) {
        const latest = items[items.length - 1];
        if (latest?.title) speakText(`Reminder: ${latest.title}`, `rem-${latest.seq}`);
      }
    },
    [refreshSidebarData, speakText, voiceOutput],
  );

  const dismissAppAlertBanner = useCallback(
    (id: number) => {
      setActiveAppAlerts(prev => prev.filter(a => a.id !== id));
      void api.markAlertRead(id).then(() => void refreshSidebarData()).catch(() => {});
    },
    [refreshSidebarData],
  );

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
      if (playWebAudio) playChime(587.33, 880, 0.07, 0.32);
      if (voiceOutput) {
        const latest = items[items.length - 1];
        if (latest) {
          const srcLabel = latest.source === 'whatsapp' ? 'WhatsApp' : latest.source;
          speakText(
            `New ${srcLabel} from ${latest.sender || srcLabel}: ${latest.title}`,
            `alert-${latest.id}`,
          );
        }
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
    onTriggerOpenSource?.(source === 'whatsapp' ? 'open whatsapp' : 'open mail.google.com');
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

  return {
    health,
    llmHealth,
    checkingPhone,
    editingPhoneUrl,
    setEditingPhoneUrl,
    phoneUrlDraft,
    setPhoneUrlDraft,
    modelConfig,
    selectedModel,
    smartKeyDraft,
    setSmartKeyDraft,
    switchingProvider,
    conversations,
    rightTab,
    setRightTab,
    reminders,
    activeReminderAlerts,
    lastReminderSeqRef,
    alerts,
    unreadAlertCount,
    activeAppAlerts,
    lastAppAlertSeqRef,
    alertRules,
    watcherStatus,
    alertFilter,
    setAlertFilter,
    gmailEmailDraft,
    setGmailEmailDraft,
    gmailPasswordDraft,
    setGmailPasswordDraft,
    savingWatchers,
    checkingAlerts,
    ruleSource,
    setRuleSource,
    ruleType,
    setRuleType,
    rulePattern,
    setRulePattern,
    memories,
    tasks,
    remTitle,
    setRemTitle,
    remWhen,
    setRemWhen,
    memKey,
    setMemKey,
    memValue,
    setMemValue,
    memCategory,
    setMemCategory,
    panelError,
    setPanelError,
    activeProvider,
    providerModels,
    activeBrainText,
    pendingRemindersCount,
    refreshSidebarData,
    checkConnectivity,
    switchProviderOrModel,
    handleSaveAdvancedConfig,
    dismissReminderAlert,
    pushReminderAlerts,
    dismissAppAlertBanner,
    pushAppAlerts,
    handleCreateReminder,
    handleCancelReminder,
    handleCreateMemory,
    handleDeleteMemory,
    handleToggleWatcher,
    handleSaveGmailConfig,
    handleCheckAlertsNow,
    handleAddAlertRule,
    openAlertSourceApp,
    handleDismissAlert,
  };
}

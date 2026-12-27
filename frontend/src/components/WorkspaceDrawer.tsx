import { AnimatePresence, motion } from 'motion/react';
import { Bell, Brain, Clock, Mail, MessageCircle, Plus, Trash2, X } from 'lucide-react';
import {
  api,
  type AlertRule,
  type AlertWatcherStatus,
  type AppAlert,
  type MemoryItem,
  type ReminderItem,
  type TaskItem,
} from '../api';
import { AMICRO_EASE, AMICRO_EXIT, formatTimeShort, type RightTab } from '../types/app';

export interface WorkspaceDrawerProps {
  open: boolean;
  onClose: () => void;
  rightTab: RightTab;
  onRightTabChange: (tab: RightTab) => void;
  panelError: string | null;
  unreadAlertCount: number;
  pendingRemindersCount: number;
  alerts: AppAlert[];
  alertFilter: 'all' | 'whatsapp' | 'gmail';
  onAlertFilterChange: (src: 'all' | 'whatsapp' | 'gmail') => void;
  checkingAlerts: boolean;
  onCheckAlertsNow: () => void;
  onDismissAlert: (id: number) => void;
  onOpenAlertSourceApp: (source: string) => void;
  onRefreshSidebarData: () => void;
  watcherStatus: AlertWatcherStatus | null;
  savingWatchers: boolean;
  onToggleWatcher: (
    field: 'whatsapp_enabled' | 'gmail_enabled' | 'gmail_primary_only',
    nextVal: boolean,
  ) => void;
  gmailEmailDraft: string;
  onGmailEmailDraftChange: (v: string) => void;
  gmailPasswordDraft: string;
  onGmailPasswordDraftChange: (v: string) => void;
  onSaveGmailConfig: (e: React.FormEvent) => void;
  ruleSource: 'all' | 'whatsapp' | 'gmail';
  onRuleSourceChange: (src: 'all' | 'whatsapp' | 'gmail') => void;
  ruleType: 'vip' | 'mute' | 'keyword';
  onRuleTypeChange: (t: 'vip' | 'mute' | 'keyword') => void;
  rulePattern: string;
  onRulePatternChange: (v: string) => void;
  onAddAlertRule: (e: React.FormEvent) => void;
  alertRules: AlertRule[];
  reminders: ReminderItem[];
  remTitle: string;
  onRemTitleChange: (v: string) => void;
  remWhen: string;
  onRemWhenChange: (v: string) => void;
  onCreateReminder: (e: React.FormEvent) => void;
  onCancelReminder: (id: number) => void;
  memories: MemoryItem[];
  memCategory: string;
  onMemCategoryChange: (v: string) => void;
  memKey: string;
  onMemKeyChange: (v: string) => void;
  memValue: string;
  onMemValueChange: (v: string) => void;
  onCreateMemory: (e: React.FormEvent) => void;
  onDeleteMemory: (id: number) => void;
  tasks: TaskItem[];
}

export function WorkspaceDrawer({
  open,
  onClose,
  rightTab,
  onRightTabChange,
  panelError,
  unreadAlertCount,
  pendingRemindersCount,
  alerts,
  alertFilter,
  onAlertFilterChange,
  checkingAlerts,
  onCheckAlertsNow,
  onDismissAlert,
  onOpenAlertSourceApp,
  onRefreshSidebarData,
  watcherStatus,
  savingWatchers,
  onToggleWatcher,
  gmailEmailDraft,
  onGmailEmailDraftChange,
  gmailPasswordDraft,
  onGmailPasswordDraftChange,
  onSaveGmailConfig,
  ruleSource,
  onRuleSourceChange,
  ruleType,
  onRuleTypeChange,
  rulePattern,
  onRulePatternChange,
  onAddAlertRule,
  alertRules,
  reminders,
  remTitle,
  onRemTitleChange,
  remWhen,
  onRemWhenChange,
  onCreateReminder,
  onCancelReminder,
  memories,
  memCategory,
  onMemCategoryChange,
  memKey,
  onMemKeyChange,
  memValue,
  onMemValueChange,
  onCreateMemory,
  onDeleteMemory,
  tasks,
}: WorkspaceDrawerProps) {
  return (
    <AnimatePresence>
      {open && (
        <motion.aside
          initial={{ opacity: 0, x: 20 }}
          animate={{ opacity: 1, x: 0 }}
          exit={{ opacity: 0, x: 20 }}
          transition={{ duration: 0.22, ease: AMICRO_EASE }}
          style={{ transitionTimingFunction: `cubic-bezier(${AMICRO_EXIT.join(',')})` }}
          className="flex w-80 shrink-0 flex-col border-l border-white/[0.07] bg-[#161616] p-4"
        >
          <div className="mb-3 flex items-center justify-between">
            <span className="text-xs font-semibold uppercase tracking-wider text-neutral-400">
              Workspace
            </span>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1 text-neutral-400 hover:bg-white/[0.06] hover:text-white"
            >
              <X className="h-4 w-4" />
            </button>
          </div>

          <div className="mb-3 grid grid-cols-4 gap-1 rounded-full border border-white/5 bg-[#121212] p-1 text-[11px]">
            <button
              type="button"
              onClick={() => onRightTabChange('alerts')}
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
              onClick={() => onRightTabChange('reminders')}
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
              onClick={() => onRightTabChange('memories')}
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
              onClick={() => onRightTabChange('tasks')}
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
              <div className="flex items-center justify-between gap-1.5">
                <div className="flex gap-1 rounded-full border border-white/[0.06] bg-[#121212] p-0.5 text-[10px]">
                  {(['all', 'whatsapp', 'gmail'] as const).map(src => (
                    <button
                      key={src}
                      type="button"
                      onClick={() => onAlertFilterChange(src)}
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
                    onClick={onCheckAlertsNow}
                    disabled={checkingAlerts}
                    title="Check WhatsApp & Gmail now"
                    className="btn-interactive rounded-lg border border-white/[0.08] bg-[#121212] px-2 py-1 text-[10px] text-neutral-300 hover:text-white disabled:opacity-50"
                  >
                    {checkingAlerts ? '...' : 'Check'}
                  </button>
                  <button
                    type="button"
                    onClick={() =>
                      void api.markAllAlertsRead(alertFilter).then(() => onRefreshSidebarData())
                    }
                    title="Mark all read"
                    className="btn-interactive rounded-lg border border-white/[0.08] bg-[#121212] px-2 py-1 text-[10px] text-neutral-300 hover:text-white"
                  >
                    Read All
                  </button>
                </div>
              </div>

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
                          onClick={() => onDismissAlert(a.id)}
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
                            onClick={() => onOpenAlertSourceApp(a.source)}
                            className="text-neutral-300 hover:text-white"
                          >
                            Open
                          </button>
                          {a.status === 'unread' && (
                            <button
                              type="button"
                              onClick={() =>
                                void api.markAlertRead(a.id).then(() => onRefreshSidebarData())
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

              <div className="space-y-2 rounded-xl border border-white/[0.07] bg-[#121212] p-2.5 text-xs">
                <div className="flex items-center justify-between">
                  <span className="font-semibold text-neutral-200">Watchers</span>
                  <div className="flex gap-1">
                    <button
                      type="button"
                      onClick={() => void api.sendTestAlert('whatsapp').then(() => onRefreshSidebarData())}
                      className="rounded border border-white/[0.08] px-1.5 py-0.5 text-[10px] text-neutral-400 hover:text-white"
                    >
                      Test WA
                    </button>
                    <button
                      type="button"
                      onClick={() => void api.sendTestAlert('gmail').then(() => onRefreshSidebarData())}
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
                      onToggleWatcher(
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
                      onToggleWatcher(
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
                      onToggleWatcher(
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

                <form onSubmit={onSaveGmailConfig} className="space-y-1.5 pt-1">
                  <input
                    type="email"
                    value={gmailEmailDraft}
                    onChange={e => onGmailEmailDraftChange(e.target.value)}
                    placeholder="Gmail address (you@gmail.com)"
                    className="w-full rounded-lg border border-white/[0.07] bg-[#0b0b0b] px-2.5 py-1 text-[11px] text-white placeholder-neutral-500 focus:outline-none"
                  />
                  <div className="flex gap-1">
                    <input
                      type="password"
                      value={gmailPasswordDraft}
                      onChange={e => onGmailPasswordDraftChange(e.target.value)}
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

              <div className="space-y-2 rounded-xl border border-white/[0.07] bg-[#121212] p-2.5 text-xs">
                <span className="font-semibold text-neutral-200">VIP & Mute Rules</span>
                <form onSubmit={onAddAlertRule} className="space-y-1.5">
                  <div className="flex gap-1">
                    <select
                      value={ruleSource}
                      onChange={e => onRuleSourceChange(e.target.value as 'all' | 'whatsapp' | 'gmail')}
                      className="rounded-lg border border-white/[0.07] bg-[#0b0b0b] px-1.5 py-1 text-[11px] text-neutral-200"
                    >
                      <option value="all">all</option>
                      <option value="whatsapp">whatsapp</option>
                      <option value="gmail">gmail</option>
                    </select>
                    <select
                      value={ruleType}
                      onChange={e => onRuleTypeChange(e.target.value as 'vip' | 'mute' | 'keyword')}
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
                      onChange={e => onRulePatternChange(e.target.value)}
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
                            void api.deleteAlertRule(rule.id).then(() => onRefreshSidebarData())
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
              <form onSubmit={onCreateReminder} className="space-y-1.5">
                <input
                  type="text"
                  value={remTitle}
                  onChange={e => onRemTitleChange(e.target.value)}
                  placeholder="Reminder title..."
                  className="w-full rounded-xl border border-white/[0.07] bg-[#0d0d0d] px-3 py-1.5 text-xs text-white placeholder-neutral-500 focus:border-white/20 focus:outline-none"
                />
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={remWhen}
                    onChange={e => onRemWhenChange(e.target.value)}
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
                  <p className="py-6 text-center text-xs text-neutral-500">No reminders.</p>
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
                          onClick={() => onCancelReminder(r.id)}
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
              <form onSubmit={onCreateMemory} className="space-y-1.5">
                <div className="flex gap-1.5">
                  <select
                    value={memCategory}
                    onChange={e => onMemCategoryChange(e.target.value)}
                    className="rounded-xl border border-white/[0.07] bg-[#0d0d0d] px-2 py-1.5 text-xs text-neutral-200 focus:outline-none"
                  >
                    <option value="preference">preference</option>
                    <option value="project">project</option>
                    <option value="fact">fact</option>
                  </select>
                  <input
                    type="text"
                    value={memKey}
                    onChange={e => onMemKeyChange(e.target.value)}
                    placeholder="Key"
                    className="min-w-0 flex-1 rounded-xl border border-white/[0.07] bg-[#0d0d0d] px-2.5 py-1.5 text-xs text-white placeholder-neutral-500 focus:border-white/20 focus:outline-none"
                  />
                </div>
                <div className="flex gap-1.5">
                  <input
                    type="text"
                    value={memValue}
                    onChange={e => onMemValueChange(e.target.value)}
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
                  <p className="py-6 text-center text-xs text-neutral-500">No saved memories.</p>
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
                        onClick={() => onDeleteMemory(m.id)}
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
                      <span className="truncate font-medium text-neutral-200">{t.title}</span>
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
  );
}

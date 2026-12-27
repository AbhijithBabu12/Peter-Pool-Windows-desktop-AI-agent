import { MessageSquarePlus, PanelTop, Square, X } from 'lucide-react';
import { MicToggle } from './MicToggle';
import SpecularButton from './reactbits/SpecularButton';
import { getBridge } from '../types/app';

export interface IslandViewProps {
  floatingTransparent: boolean;
  transparentMode: boolean;
  activeBrainText: string;
  running: boolean;
  listening: boolean;
  onNewChatAndOpenHud: () => void;
  onStopRunning: () => void;
  onToggleVoice: () => void;
  onOpenOverlay: () => void;
}

export function IslandView({
  floatingTransparent,
  transparentMode,
  activeBrainText,
  running,
  listening,
  onNewChatAndOpenHud,
  onStopRunning,
  onToggleVoice,
  onOpenOverlay,
}: IslandViewProps) {
  return (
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
            onClick={onNewChatAndOpenHud}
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
            onClick={running ? onStopRunning : onToggleVoice}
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
            onClick={onOpenOverlay}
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
  );
}

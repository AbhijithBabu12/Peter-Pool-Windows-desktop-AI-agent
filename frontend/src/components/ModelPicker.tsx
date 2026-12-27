import { useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { Check, ChevronDown } from 'lucide-react';
import { AMICRO_EASE, type ProviderChoice } from '../types/app';

export interface ModelPickerProps {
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

export function ModelPicker({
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

const PROVIDER_OPTIONS: { value: ProviderChoice; label: string }[] = [
  { value: 'local', label: 'Note 9' },
  { value: 'groq', label: 'Groq' },
  { value: 'gemini', label: 'Gemini' },
];

export interface ProviderAndModelControlsProps {
  stacked?: boolean;
  activeProvider: ProviderChoice;
  providerModels: string[];
  selectedModel: string;
  switchingProvider: boolean;
  onSelectProviderOrModel: (provider: ProviderChoice, modelId?: string) => void;
}

export function ProviderAndModelControls({
  stacked = false,
  activeProvider,
  providerModels,
  selectedModel,
  switchingProvider,
  onSelectProviderOrModel,
}: ProviderAndModelControlsProps) {
  const providerIndex = Math.max(
    0,
    PROVIDER_OPTIONS.findIndex(o => o.value === activeProvider),
  );

  return (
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
        {PROVIDER_OPTIONS.map(opt => {
          const selected = activeProvider === opt.value;
          return (
            <button
              key={opt.value}
              type="button"
              role="radio"
              aria-checked={selected}
              disabled={switchingProvider}
              onClick={() => onSelectProviderOrModel(opt.value)}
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
          onSelect={mid => onSelectProviderOrModel(activeProvider, mid)}
        />
      )}
    </div>
  );
}

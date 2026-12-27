import { useState } from 'react';
import { CheckCircle2, ShieldAlert, XCircle } from 'lucide-react';
import type { StepResult } from '../api';

export function StepBadge({ step, light = false }: { step: StepResult; light?: boolean }) {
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

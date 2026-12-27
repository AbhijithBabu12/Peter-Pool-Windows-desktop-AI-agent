import {
  forwardRef,
  useLayoutEffect,
  useRef,
  type ClipboardEventHandler,
  type KeyboardEvent,
} from 'react';

export interface AutoGrowTextareaProps {
  value: string;
  onChange: (value: string) => void;
  onSubmit: () => void;
  onPaste?: ClipboardEventHandler<HTMLTextAreaElement>;
  placeholder?: string;
  maxHeight?: number;
  minHeight?: number;
  className?: string;
}

/** Smoothly expands vertically with multi-line input/pasted code up to maxHeight. */
export const AutoGrowTextarea = forwardRef<HTMLTextAreaElement, AutoGrowTextareaProps>(
  function AutoGrowTextarea(
    {
      value,
      onChange,
      onSubmit,
      onPaste,
      placeholder = '',
      maxHeight = 200,
      minHeight = 38,
      className = '',
    },
    forwardedRef,
  ) {
    const innerRef = useRef<HTMLTextAreaElement | null>(null);

    const setRefs = (el: HTMLTextAreaElement | null) => {
      innerRef.current = el;
      if (typeof forwardedRef === 'function') forwardedRef(el);
      else if (forwardedRef) forwardedRef.current = el;
    };

    useLayoutEffect(() => {
      const el = innerRef.current;
      if (!el) return;
      el.style.height = 'auto';
      const next = Math.max(minHeight, Math.min(el.scrollHeight, maxHeight));
      el.style.height = `${next}px`;
      el.style.overflowY = el.scrollHeight > maxHeight ? 'auto' : 'hidden';
    }, [value, maxHeight, minHeight]);

    const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === 'Enter' && !e.shiftKey) {
        e.preventDefault();
        onSubmit();
      }
    };

    return (
      <textarea
        ref={setRefs}
        rows={1}
        value={value}
        onChange={e => onChange(e.target.value)}
        onPaste={onPaste}
        onKeyDown={handleKeyDown}
        placeholder={placeholder}
        style={{ minHeight: `${minHeight}px`, maxHeight: `${maxHeight}px` }}
        className={`w-full flex-1 resize-none bg-transparent text-sm leading-relaxed text-white placeholder-neutral-500 focus:outline-none ${className}`}
      />
    );
  },
);

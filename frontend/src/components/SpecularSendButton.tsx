import { AnimatePresence, motion, useReducedMotion } from 'motion/react';
import { ArrowUpRight, Loader2 } from 'lucide-react';
import SpecularButton from './reactbits/SpecularButton';
import { AMICRO_EASE } from '../types/app';

export interface SpecularSendButtonProps {
  running: boolean;
  canSend: boolean;
  onStop: () => void;
  compact?: boolean;
}

export function SpecularSendButton({
  running,
  canSend,
  onStop,
  compact = false,
}: SpecularSendButtonProps) {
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

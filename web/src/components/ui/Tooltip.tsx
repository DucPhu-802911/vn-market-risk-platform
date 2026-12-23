import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { Info } from 'lucide-react';

interface AnchorProps {
  ref: React.RefObject<HTMLButtonElement>;
  'aria-describedby': string | undefined;
  onMouseEnter: () => void;
  onMouseLeave: () => void;
  onFocus: () => void;
  onBlur: () => void;
  onClick: (e: React.MouseEvent) => void;
}

/** Hover, focus or tap; Escape closes. Drawn in a portal so no panel can clip it. */
function useTooltip(content: React.ReactNode): { anchor: AnchorProps; tip: React.ReactNode } {
  const id = useId();
  const ref = useRef<HTMLButtonElement>(null);
  const tipRef = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [side, setSide] = useState<'top' | 'bottom'>('bottom');
  const show = useCallback(() => setOpen(true), []);
  const hide = useCallback(() => setOpen(false), []);

  useLayoutEffect(() => {
    const a = ref.current?.getBoundingClientRect();
    const t = tipRef.current;
    if (!open || !a || !t) return;
    const w = t.offsetWidth;
    const h = t.offsetHeight;
    const mid = a.left + a.width / 2;
    const left = Math.max(8, Math.min(mid - w / 2, window.innerWidth - w - 8));
    const below = a.bottom + 10 + h < window.innerHeight;
    t.style.left = `${left}px`;
    t.style.top = `${below ? a.bottom + 10 : a.top - h - 10}px`;
    t.style.setProperty('--arrow', `${Math.max(8, Math.min(mid - left - 5, w - 18))}px`);
    setSide(below ? 'bottom' : 'top');
  }, [open, content]);

  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      hide();
    };
    window.addEventListener('keydown', onKey, true);
    window.addEventListener('scroll', hide, true);
    return () => {
      window.removeEventListener('keydown', onKey, true);
      window.removeEventListener('scroll', hide, true);
    };
  }, [open, hide]);

  return {
    anchor: {
      ref,
      'aria-describedby': open ? id : undefined,
      onMouseEnter: show,
      onMouseLeave: hide,
      onFocus: show,
      onBlur: hide,
      onClick: (e) => {
        e.stopPropagation();
        show();
      },
    },
    tip: open
      ? createPortal(
          <div ref={tipRef} id={id} role="tooltip" className="tooltip" data-side={side}>
            {content}
          </div>,
          document.body
        )
      : null,
  };
}

/** The (i) next to a title or figure. */
export const InfoTip: React.FC<{ label: string; children: React.ReactNode }> = ({ label, children }) => {
  const { anchor, tip } = useTooltip(children);
  return (
    <>
      <button type="button" className="info-tip" aria-label={label} {...anchor}>
        <Info size={18} strokeWidth={1.7} />
      </button>
      {tip}
    </>
  );
};

/** A word a newcomer may not know, with a one-sentence meaning. `plain` drops the dotted underline. */
export const Term: React.FC<{ tip: React.ReactNode; plain?: boolean; className?: string; children: React.ReactNode }> = ({
  tip: content, plain = false, className = '', children,
}) => {
  const { anchor, tip } = useTooltip(content);
  return (
    <>
      <span className={`${plain ? '' : 'term'} ${className}`} tabIndex={0} {...(anchor as unknown as React.HTMLAttributes<HTMLSpanElement>)}>
        {children}
      </span>
      {tip}
    </>
  );
};

import React, { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { IconButton } from '../ui';
import { useFocusTrap } from '../ui/hooks';
import { PHONE, useMediaQuery } from '../../utils/useMediaQuery';

/**
 * Side sheet for one proposal or batch. Unlike `Drawer` it stays inside its panel, so a maximised panel
 * keeps it. Wide windows dock it beside the list (screens/desk.css); phones show it full screen.
 */
export const ReviewPane: React.FC<{
  title: string;
  onClose: () => void;
  /** Result of the last action; stays in view next to the buttons. */
  message?: React.ReactNode;
  footer?: React.ReactNode;
  children: React.ReactNode;
}> = ({ title, onClose, message, footer, children }) => {
  const ref = useRef<HTMLElement>(null);
  const phone = useMediaQuery(PHONE);
  useFocusTrap(ref, phone);

  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      // In a maximised panel Escape restores the panel first.
      if (e.key !== 'Escape' || e.defaultPrevented || ref.current?.closest('.panel-maximized-frame')) return;
      e.preventDefault();
      closeRef.current();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  return (
    <aside
      ref={ref}
      className="drawer desk-pane"
      data-modal={false}
      role={phone ? 'dialog' : 'region'}
      aria-modal={phone || undefined}
      aria-label={title}
    >
      <div className="drawer-header">
        <h2>{title}</h2>
        <IconButton label={`Close ${title.toLowerCase()}`} onClick={onClose}><X size={24} /></IconButton>
      </div>
      <div className="drawer-body">{children}</div>
      {message && <div className="desk-pane-message">{message}</div>}
      {footer && <div className="drawer-footer">{footer}</div>}
    </aside>
  );
};

import React, { useId, useRef } from 'react';
import { ChevronDown, LoaderCircle, Search } from 'lucide-react';

type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'secondary' | 'danger' | 'ghost' | 'link';
  size?: 's' | 'm';
  icon?: React.ReactNode;
  iconEnd?: React.ReactNode;
  busy?: boolean;
  block?: boolean;
};

export const Button: React.FC<ButtonProps> = ({
  variant = 'secondary', size = 'm', icon, iconEnd, busy = false, block = false, disabled, children, ...rest
}) => (
  <button
    type="button"
    className="button"
    data-variant={variant}
    data-size={size}
    data-block={block || undefined}
    aria-busy={busy || undefined}
    disabled={disabled || busy}
    {...rest}
  >
    {busy ? <LoaderCircle size={16} className="is-busy" /> : icon}
    {children}
    {iconEnd}
  </button>
);

export const IconButton: React.FC<React.ButtonHTMLAttributes<HTMLButtonElement> & { label: string }> = ({
  label, children, ...rest
}) => (
  <button type="button" className="icon-btn" aria-label={label} title={label} {...rest}>
    {children}
  </button>
);

export interface Option<T extends string> {
  value: T;
  label: React.ReactNode;
  disabled?: boolean;
}

/** Two to five short choices that change what is shown right away. */
export function Segmented<T extends string>({ label, options, value, onChange, block = false }: {
  label: string;
  options: Option<T>[];
  value: T;
  onChange: (value: T) => void;
  /** Full width with taller buttons. */
  block?: boolean;
}): React.ReactElement {
  return (
    <div className="segment" role="group" aria-label={label} data-block={block || undefined}>
      {options.map((o) => (
        <button key={o.value} type="button" aria-pressed={o.value === value} disabled={o.disabled} onClick={() => onChange(o.value)}>
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** Tab strip. Give the content `role="tabpanel" id={`${id}-panel`} aria-labelledby={`${id}-${value}`}`. */
export function Tabs<T extends string>({ id, label, tabs, value, onChange }: {
  id: string;
  label: string;
  tabs: Option<T>[];
  value: T;
  onChange: (value: T) => void;
}): React.ReactElement {
  const ref = useRef<HTMLDivElement>(null);
  const move = (e: React.KeyboardEvent) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    const at = tabs.findIndex((t) => t.value === value);
    const next = step ? (at + step + tabs.length) % tabs.length : e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1 : -1;
    if (next < 0) return;
    e.preventDefault();
    onChange(tabs[next].value);
    ref.current?.querySelectorAll<HTMLElement>('[role="tab"]')[next]?.focus();
  };
  return (
    <div ref={ref} className="tabs" role="tablist" aria-label={label} onKeyDown={move}>
      {tabs.map((t) => (
        <button
          key={t.value}
          type="button"
          role="tab"
          id={`${id}-${t.value}`}
          aria-controls={`${id}-panel`}
          aria-selected={t.value === value}
          tabIndex={t.value === value ? 0 : -1}
          onClick={() => onChange(t.value)}
        >
          {t.label}
        </button>
      ))}
    </div>
  );
}

/** Label, control, hint and error, wired together. `children` receives the props for the control. */
export const Field: React.FC<{
  label: string;
  hint?: React.ReactNode;
  error?: React.ReactNode;
  children: (control: { id: string; 'aria-describedby'?: string; 'aria-invalid'?: boolean }) => React.ReactNode;
}> = ({ label, hint, error, children }) => {
  const id = useId();
  const note = error || hint;
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children({ id, 'aria-describedby': note ? `${id}-note` : undefined, 'aria-invalid': error ? true : undefined })}
      {note && (
        <div id={`${id}-note`} className={error ? 'field-error' : 'field-hint'} role={error ? 'alert' : undefined}>
          {note}
        </div>
      )}
    </div>
  );
};

export const Input = React.forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>((props, ref) => (
  <input ref={ref} className="input" {...props} />
));
Input.displayName = 'Input';

export const Textarea = React.forwardRef<HTMLTextAreaElement, React.TextareaHTMLAttributes<HTMLTextAreaElement>>((props, ref) => (
  <textarea ref={ref} className="input" {...props} />
));
Textarea.displayName = 'Textarea';

export const SearchInput: React.FC<React.InputHTMLAttributes<HTMLInputElement> & { label: string }> = ({ label, ...rest }) => (
  <span className="input-search">
    <Search size={20} strokeWidth={1.8} />
    <input type="search" className="input" aria-label={label} placeholder={label} {...rest} />
  </span>
);

/** Native select in the house style. Pass `<option>`s as children. */
export const Select: React.FC<React.SelectHTMLAttributes<HTMLSelectElement>> = ({ children, ...rest }) => (
  <span className="select-wrap">
    <select className="input" {...rest}>{children}</select>
    <ChevronDown size={18} />
  </span>
);

/** Radio button or checkbox with its label. */
export const Choice: React.FC<React.InputHTMLAttributes<HTMLInputElement> & { type: 'radio' | 'checkbox'; label: React.ReactNode }> = ({
  label, ...rest
}) => (
  <label className="choice">
    <input {...rest} />
    <span>{label}</span>
  </label>
);

export const Slider: React.FC<{
  label: React.ReactNode;
  value: number;
  min: number;
  max: number;
  step?: number;
  format?: (value: number) => string;
  onChange: (value: number) => void;
  disabled?: boolean;
}> = ({ label, value, min, max, step = 1, format = String, onChange, disabled }) => {
  const id = useId();
  const fill = { '--fill': `${((value - min) / (max - min)) * 100}%` } as React.CSSProperties;
  return (
    <div className="slider">
      <div className="slider-top">
        <label htmlFor={id}>{label}</label>
        <output htmlFor={id}>{format(value)}</output>
      </div>
      <input
        id={id} type="range" min={min} max={max} step={step} value={value} disabled={disabled} style={fill}
        aria-valuetext={format(value)} onChange={(e) => onChange(Number(e.target.value))}
      />
    </div>
  );
};

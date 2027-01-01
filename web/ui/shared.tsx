import React from 'react';
import { Button as CossButton, type ButtonProps } from './coss/button';
import { DialogSurface } from './coss/dialog';
import { Input } from './coss/input';

export const buttonBase =
  'inline-flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-lg font-sans text-sm font-medium normal-case tracking-normal transition duration-200 ease-damped focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring disabled:opacity-60 motion-safe:active:scale-98 motion-reduce:transition-none';

export const variants = {
  primary: '',
  outline: '',
  quiet: '',
  link: 'text-primary hover:bg-transparent',
  demo: 'border-teal-950/35 bg-white/70 text-teal-950 shadow-xs/5 backdrop-blur-xs hover:bg-white/90 dark:border-teal-950/35 dark:bg-white/70 dark:hover:bg-white/90',
  destructive: '',
  destructiveOutline: '',
};

const tones = {
  primary: 'default',
  outline: 'outline',
  quiet: 'ghost',
  link: 'link',
  demo: 'outline',
  destructive: 'destructive',
  destructiveOutline: 'destructive-outline',
} as const;

export function Button({
  tone = 'primary',
  className = '',
  href,
  fullWidth,
  size: sizeProp,
  ...props
}: Omit<ButtonProps, 'className'> & {
  tone?: keyof typeof variants;
  className?: string;
  href?: string;
  fullWidth?: boolean;
}) {
  const padding = tone === 'link' ? 'p-0' : sizeProp === 'sm' ? 'min-h-9 px-3 py-1.5 text-xs' : 'px-4 py-2';
  return (
    <CossButton
      variant={tones[tone]}
      size={sizeProp}
      render={href ? <a href={href} /> : undefined}
      {...props}
      className={`${buttonBase} h-auto sm:h-auto whitespace-normal ${variants[tone]} ${padding} ${fullWidth ? 'w-full' : ''} ${className}`}
    />
  );
}

export function Field({
  icon,
  endAdornment,
  ...props
}: React.InputHTMLAttributes<HTMLInputElement> & {
  icon?: React.ReactNode;
  endAdornment?: React.ReactNode;
}) {
  // Static server owns form submission and validation.
  const input = (
    <Input
      nativeInput
      size="lg"
      {...props}
      unstyled={!!(icon || endAdornment)}
      className={icon || endAdornment ? 'min-w-0 flex-1' : 'items-center'}
    />
  );
  if (!icon && !endAdornment) return input;
  return (
    <span className="flex min-h-11 w-full items-center gap-2 rounded-lg border border-input bg-background not-dark:bg-clip-padding px-3 text-foreground shadow-xs/5 ring-ring/24 transition-shadow focus-within:border-ring focus-within:ring-[3px] dark:bg-input/32">
      {icon}
      {input}
      {endAdornment}
    </span>
  );
}

export function Brand({ adaptive = false } = {}) {
  return (
    <div
      className={`flex items-center gap-2.5 text-xl font-bold tracking-tight text-teal-950 ${adaptive ? 'dark:text-white' : ''}`}
    >
      <img width="40" height="40" className="size-9 sm:size-10" src="/static/images/mark.svg" alt="" />
      <span>
        TallyBridge{' '}
        <span className={`font-medium text-teal-700 ${adaptive ? 'dark:text-teal-300' : ''}`}>AI</span>
      </span>
    </div>
  );
}

export function Dialog({
  id,
  label,
  className = '',
  children,
}: {
  id: string;
  className?: string;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <DialogSurface id={id} aria-labelledby={label} className={className}>
      {children}
    </DialogSurface>
  );
}

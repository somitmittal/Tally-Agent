import React from 'react';
import { Button as CossButton, type ButtonProps } from './coss/button';
import { Input } from './coss/input';

export const buttonBase = 'inline-flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-lg font-sans text-sm font-semibold normal-case tracking-normal shadow-none transition duration-300 ease-damped hover:shadow-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-600 disabled:opacity-60 motion-safe:active:scale-98 motion-reduce:transition-none';
export const variants = {
  primary: 'bg-teal-800 text-white hover:bg-teal-900 dark:bg-teal-300 dark:text-teal-950 dark:hover:bg-teal-200',
  outline: 'border border-zinc-300 bg-transparent text-zinc-800 hover:bg-zinc-50 dark:border-zinc-600 dark:text-zinc-100 dark:hover:bg-zinc-800',
  quiet: 'bg-transparent text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800',
  link: 'bg-transparent text-teal-800 hover:bg-transparent hover:underline dark:text-teal-300',
  demo: 'border border-teal-950/40 bg-transparent text-teal-950 hover:bg-teal-900/10',
};

const tones = {primary:'default', outline:'outline', quiet:'ghost', link:'link', demo:'outline'} as const;

export function Button({tone = 'primary', className = '', href, fullWidth, ...props}:
  Omit<ButtonProps, 'className'> & {tone?: keyof typeof variants; className?: string; href?: string; fullWidth?: boolean}) {
  const size = tone === 'link' ? 'p-0' : 'px-4 py-2';
  return <CossButton variant={tones[tone]} render={href ? <a href={href}/> : undefined} {...props}
    className={`${buttonBase} h-auto sm:h-auto whitespace-normal ${variants[tone]} ${size} ${fullWidth ? 'w-full' : ''} ${className}`}/>;
}

export function Field({icon, endAdornment, ...props}: React.InputHTMLAttributes<HTMLInputElement> & {
  icon?: React.ReactNode; endAdornment?: React.ReactNode;
}) {
  // The static server owns form submission and validation.
  const input = <Input nativeInput size="lg" {...props} unstyled={!!(icon || endAdornment)}
    className={icon || endAdornment ? 'min-w-0 flex-1' : 'items-center'}/>;
  if (!icon && !endAdornment) return input;
  return <span className="flex min-h-12 w-full items-center gap-2 rounded-lg border border-input bg-background px-3 text-foreground shadow-xs transition-colors duration-300 ease-damped focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/20">
    {icon}{input}{endAdornment}
  </span>;
}

export function Brand({adaptive = false} = {}) {
  return <div className={`flex items-center gap-2.5 text-xl font-bold tracking-tight text-teal-950 ${adaptive ? 'dark:text-white' : ''}`}>
    <img width="40" height="40" className="size-9 sm:size-10" src="/static/images/mark.svg" alt=""/>
    <span>TallyBridge <span className={`font-medium text-teal-700 ${adaptive ? 'dark:text-teal-300' : ''}`}>AI</span></span>
  </div>;
}

export function Dialog({id, label, className = '', children}: {id:string; className?:string; label:string; children:React.ReactNode}) {
  return <dialog id={id} aria-labelledby={label} className={`${className} m-auto w-11/12 max-w-xl rounded-2xl bg-white p-5 text-zinc-900 shadow-xl backdrop:bg-zinc-950/40 backdrop:backdrop-blur-xs sm:p-7 dark:bg-zinc-900 dark:text-zinc-100 motion-safe:transition motion-safe:duration-300 motion-safe:ease-damped motion-safe:starting:translate-y-3 motion-safe:starting:opacity-0`}>{children}</dialog>;
}

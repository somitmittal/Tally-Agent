import React from 'react';
import { InputBase } from '@mui/material';
import { Button as CrossButton, type ButtonProps } from './cross-ui/Button';

// Cross UI Kit 3d58055, https://github.com/crossuikit/crossuikit
// InputBase is the same Material primitive layer used by the kit.
export const buttonBase = 'inline-flex min-h-11 min-w-11 items-center justify-center gap-2 rounded-lg font-sans text-sm font-semibold normal-case tracking-normal shadow-none transition duration-300 ease-damped hover:shadow-none focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-600 disabled:opacity-60 motion-safe:active:scale-98 motion-reduce:transition-none';
export const variants = {
  primary: 'bg-teal-800 text-white hover:bg-teal-900 dark:bg-teal-300 dark:text-teal-950 dark:hover:bg-teal-200',
  outline: 'border border-zinc-300 bg-transparent text-zinc-800 hover:bg-zinc-50 dark:border-zinc-600 dark:text-zinc-100 dark:hover:bg-zinc-800',
  quiet: 'bg-transparent text-zinc-600 hover:bg-zinc-100 dark:text-zinc-300 dark:hover:bg-zinc-800',
  link: 'bg-transparent text-teal-800 hover:bg-transparent hover:underline dark:text-teal-300',
  demo: 'border border-teal-950/40 bg-transparent text-teal-950 hover:bg-teal-900/10',
};

export function Button({tone = 'primary', className = '', ...props}: ButtonProps & {tone?: keyof typeof variants; href?: string}) {
  const size = tone === 'link' ? 'p-0' : 'px-4 py-2';
  return <CrossButton disableElevation disableRipple type="button" {...props}
    className={`${buttonBase} ${variants[tone]} ${size} ${className}`} />;
}

export function Field({icon, endAdornment, ...props}: React.InputHTMLAttributes<HTMLInputElement> & {
  icon?: React.ReactNode; endAdornment?: React.ReactNode;
}) {
  return <InputBase inputProps={props} startAdornment={icon} endAdornment={endAdornment}
    className="flex h-12 w-full gap-3 rounded-lg border border-zinc-300 bg-white px-3.5 font-sans text-base text-zinc-900 shadow-xs transition-colors duration-300 ease-damped focus-within:border-teal-700 focus-within:ring-2 focus-within:ring-teal-700/15 motion-reduce:transition-none dark:border-zinc-600 dark:bg-zinc-900 dark:text-zinc-100"
    classes={{input:'min-w-0 flex-1 p-0 text-base placeholder:text-zinc-500 placeholder:opacity-100 dark:placeholder:text-zinc-400'}}/>;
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

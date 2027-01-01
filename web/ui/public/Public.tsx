import React from 'react';
import { ArrowUpRight, Moon, Sun } from 'lucide-react';
import { Card } from '../coss';
import { Brand, Button, Field } from '../shared';

const pages = {
  connector: 'Connect Tally',
  support: 'Support',
  privacy: 'Privacy',
  terms: 'Terms',
};

export function PublicHeader({ page }: { page: string }) {
  return (
    <header className="border-b border-border bg-card/95 backdrop-blur-xs">
      <a href="#main" className="sr-only focus:not-sr-only">
        Skip to content
      </a>
      <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-x-4 px-4 pt-3 sm:px-8 lg:py-4">
        <a href="/" aria-label="TallyBridge AI home">
          <Brand adaptive />
        </a>
        <nav
          aria-label="Primary"
          className="order-last flex w-full flex-wrap justify-between gap-x-3 text-sm font-medium sm:justify-start sm:gap-x-7 lg:order-none lg:ml-auto lg:w-auto"
        >
          {Object.entries(pages).map(([slug, label]) => (
            <a
              key={slug}
              href={'/' + slug}
              aria-current={page === slug ? 'page' : undefined}
              className="inline-flex min-h-11 items-center border-b-2 border-transparent text-muted-foreground transition-colors duration-200 ease-damped hover:text-foreground aria-[current=page]:border-primary aria-[current=page]:font-semibold aria-[current=page]:text-primary"
            >
              {label}
            </a>
          ))}
        </nav>
        <div className="flex items-center gap-2">
          <Button id="publicTheme" tone="quiet" aria-label="Switch theme" className="px-2!">
            <Moon size={18} className="dark:hidden" />
            <Sun size={18} className="not-dark:hidden" />
          </Button>
          <Button href="/" tone="outline" className="max-sm:hidden!">
            Open workspace <ArrowUpRight size={16} />
          </Button>
        </div>
      </div>
    </header>
  );
}

export function PublicFooter() {
  return (
    <footer className="mx-auto flex w-full max-w-6xl flex-wrap items-center justify-between gap-3 border-t border-border px-4 py-6 text-sm text-muted-foreground sm:px-8">
      <a href="/" className="font-semibold text-foreground hover:underline">
        TallyBridge AI
      </a>
      <Button tone="link" href="/">
        Open workspace <ArrowUpRight size={16} />
      </Button>
    </footer>
  );
}

export function AdminLogin() {
  return (
    <Card id="loginBox" className="mx-auto my-8 max-w-md p-5 sm:my-16 sm:p-8">
      <h2 className="text-xl font-semibold tracking-tight">Admin sign-in</h2>
      <p className="my-4 text-sm leading-relaxed text-muted-foreground">
        Use the <code>PLATFORM_ADMIN_TOKEN</code> from your server environment. It stays in this
        tab’s session storage and is sent only in request headers.
      </p>
      <form id="loginForm" className="grid gap-3">
        <label htmlFor="tokenInput" className="text-sm font-semibold">
          Admin token
        </label>
        <Field id="tokenInput" type="password" autoComplete="current-password" required />
        <p id="loginError" role="alert" className="text-sm text-destructive-foreground empty:hidden" />
        <Button type="submit">Unlock console</Button>
      </form>
    </Card>
  );
}

export function SignedIn() {
  return (
    <main className="w-full max-w-md">
      <Card className="space-y-5 p-6 sm:p-9">
        <Brand adaptive />
        <h1 className="font-display text-4xl tracking-tight">You’re signed in</h1>
        <p className="wrap-anywhere">
          Google confirmed your account <strong>__ACCOUNT_EMAIL__</strong>.
        </p>
        <p className="text-muted-foreground">
          Close this tab and return to the TallyBridge AI desktop app.
        </p>
      </Card>
    </main>
  );
}

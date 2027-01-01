import React from 'react';
import { AlertCircle, ArrowRight, ArrowUpRight, CirclePlay, Eye, EyeOff, LockKeyhole, Mail, Moon, Sun, X } from 'lucide-react';
import { Alert, AlertDescription, Input, Separator } from '../coss';
import { Brand, Button, Dialog, Field } from '../shared';

const link = 'inline-flex min-h-11 items-center font-semibold text-primary hover:underline';
const muted = 'text-muted-foreground';
const heading = 'text-3xl font-semibold tracking-tight text-foreground sm:text-4xl';

function Status({ id }: { id: string }) {
  return <p id={id} role="status" className="mt-3 text-sm text-primary empty:hidden" />;
}

function SignIn() {
  return (
    <section id="signin" aria-labelledby="signinTitle">
      <h2 className={heading} id="signinTitle">
        Welcome back
      </h2>
      <p className={`mt-2 ${muted}`}>Sign in to your TallyBridge workspace.</p>
      <form id="signinForm" className="mt-6">
        <label htmlFor="signinEmail" className="mb-2 block text-sm font-medium">
          Email address
        </label>
        <Field
          id="signinEmail"
          name="email"
          type="email"
          autoComplete="email"
          placeholder="you@company.com"
          required
          icon={<Mail size={18} className="text-muted-foreground" />}
        />
        <div className="mt-3 flex items-center justify-between gap-1 text-sm">
          <label htmlFor="signinPassword" className="font-medium">
            Password
          </label>
          <Button id="btnForgot" tone="link">
            Forgot password?
          </Button>
        </div>
        <Field
          id="signinPassword"
          name="password"
          type="password"
          autoComplete="current-password"
          placeholder="Enter your password"
          required
          icon={<LockKeyhole size={18} className="text-muted-foreground" />}
          endAdornment={
            <Button
              tone="quiet"
              id="showPassword"
              aria-label="Show password"
              aria-controls="signinPassword"
              className="-mr-3 size-11 px-0!"
            >
              <Eye size={18} />
              <EyeOff size={18} className="hidden" />
            </Button>
          }
        />
        <Button type="submit" fullWidth id="btnEmailSignIn" className="mt-6 h-12">
          Sign in <ArrowRight size={18} />
        </Button>
        <Status id="signinStatus" />
      </form>
      <div id="googleOption">
        <div className={`my-5 flex items-center gap-4 text-sm ${muted}`}>
          <Separator className="flex-1" />
          or
          <Separator className="flex-1" />
        </div>
        <Button
          tone="outline"
          fullWidth
          id="btnGoogleSignIn"
          href="/api/auth/google/login"
          className="h-12"
        >
          <img src="/static/images/google.svg" width="19" height="19" alt="" />
          Continue with Google
        </Button>
      </div>
      <p className={`mt-5 text-center text-sm ${muted}`}>
        New to TallyBridge?{' '}
        <a href="#signup" className={link}>
          Create a workspace
        </a>
      </p>
    </section>
  );
}

function SignUp() {
  return (
    <section className="hidden" id="signup" aria-labelledby="signupTitle">
      <h2 id="signupTitle" className={heading}>
        Create your workspace
      </h2>
      <p className={`mt-2 text-sm ${muted}`}>
        Get 100 free starter credits. Review is included, and each voucher you post costs one
        credit.
      </p>
      <form id="signupForm" className="mt-5 flex flex-col gap-4">
        <label className="grid gap-1.5 text-sm font-medium">
          Firm or workspace name (optional)
          <Field id="signupWorkspace" name="workspace_name" autoComplete="organization" />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Your name (optional)
          <Field id="signupName" name="display_name" autoComplete="name" />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Work email
          <Field id="signupEmail" type="email" name="email" autoComplete="email" required />
        </label>
        <label className="grid gap-1.5 text-sm font-medium">
          Password
          <Field
            id="signupPassword"
            type="password"
            name="password"
            minLength={10}
            placeholder="At least 10 characters"
            autoComplete="new-password"
            required
          />
        </label>
        <Input
          nativeInput
          id="signupWebsite"
          name="website"
          type="text"
          tabIndex={-1}
          autoComplete="off"
          aria-hidden="true"
          unstyled
          className="sr-only"
        />
        <Button type="submit" id="btnSignup" fullWidth className="h-12">
          Create workspace <ArrowRight size={18} />
        </Button>
        <Status id="signupStatus" />
      </form>
      <p className={`mt-2 text-center text-sm ${muted}`}>
        Already have an account?{' '}
        <a id="frontSignInLink" href="#signin" className={link}>
          Sign in
        </a>
      </p>
    </section>
  );
}

function About() {
  return (
    <Dialog id="aboutTally" label="aboutTitle">
      <div className="flex items-center justify-between">
        <h2 id="aboutTitle" className="text-xl font-semibold text-inherit">
          Why TallyBridge?
        </h2>
        <form method="dialog">
          <Button tone="quiet" type="submit" aria-label="Close">
            <X size={18} />
          </Button>
        </form>
      </div>
      <div className="mt-3 grid gap-4 text-sm leading-relaxed">
        <p>
          Draft entries from statements, invoices or a sentence. Review each voucher before it goes
          to Tally. Your first workspace includes 100 starter credits.
        </p>
        <p id="localityWedge">
          Hosted workspace processing keeps Tally on your PC. Cloud AI requires your consent.
        </p>
        <p>The demo uses sample clients and amounts. Nothing is filed, sent or posted.</p>
        <details id="demoStory">
          <summary className="cursor-pointer font-semibold">See a sample workspace</summary>
          <img
            className="mt-3 rounded-xl border border-border"
            data-src="/static/demo/demo-storyboard.gif"
            alt="Demo workspace with sample clients and a money recovery queue"
          />
        </details>
        <h3 className="font-semibold text-inherit">Connect TallyPrime</h3>
        <p>
          Install the connector on the Windows PC running TallyPrime.{' '}
          <strong>Tally on cloud?</strong> Install it in the same Windows session as Tally. The
          developer bundle is unsigned. Verify its checksum in the guide.
        </p>
        <div className="flex flex-wrap gap-3">
          <a className={link} href="/api/connector/download">
            Download Tally connector
          </a>
          <a className={link} href="/connector">
            Pairing guide <ArrowUpRight size={16} />
          </a>
        </div>
        <Button tone="outline" id="btnResendVerify">
          Resend verification email
        </Button>
      </div>
    </Dialog>
  );
}

export function Welcome() {
  return (
    <main id="viewAuth" className="grid min-h-dvh bg-background font-sans text-foreground lg:grid-cols-2">
      <section className="relative isolate flex flex-col overflow-hidden bg-stone-100 px-6 py-5 text-teal-950 sm:px-12 lg:min-h-180 lg:px-14 lg:py-8 xl:px-20 2xl:px-24">
        <img
          src="/static/images/bridge.jpg"
          alt=""
          width="1122"
          height="1402"
          className="absolute inset-0 -z-10 size-full object-fill max-lg:object-cover max-lg:object-center max-lg:opacity-30"
        />
        <Brand />
        <div className="mt-5 lg:mt-9 xl:mt-10">
          <h1 className="font-display text-4xl leading-none font-medium tracking-tight text-teal-950 sm:text-5xl lg:text-6xl xl:text-7xl">
            Your AI agent
            <br className="max-lg:hidden" /> for <em className="font-normal text-teal-800">Tally.</em>
          </h1>
          <p className="mt-4 max-w-lg text-base leading-relaxed text-teal-950/80 max-lg:hidden xl:text-lg">
            Turn statements and invoices into Tally vouchers. Track overdue payments and review
            every draft.
          </p>
          <div id="demoEntry" className="mt-4 flex flex-wrap items-center gap-x-3 gap-y-2 lg:mt-6">
            <Button tone="demo" id="btnDemoEntry" className="h-12 rounded-full!">
              <CirclePlay size={20} />
              <span>Explore demo</span>
            </Button>
            <span className="text-sm text-teal-950/75 max-sm:hidden">No sign-in required</span>
          </div>
        </div>
      </section>
      <div className="flex min-w-0 flex-col bg-card px-6 sm:px-12">
        <nav className="flex items-center justify-end gap-4 py-3 lg:py-5" aria-label="Product">
          <a
            href="/connector"
            className={`flex min-h-11 items-center gap-1.5 text-sm font-medium hover:underline ${muted}`}
          >
            Connect Tally <ArrowUpRight size={16} />
          </a>
          <Separator orientation="vertical" className="h-5" />
          <Button
            tone="quiet"
            className="size-11 px-0!"
            id="authTheme"
            aria-label="Toggle light or dark mode"
          >
            <Moon size={19} className="dark:hidden" />
            <Sun size={19} className="not-dark:hidden" />
          </Button>
        </nav>
        <div className="mx-auto flex w-full max-w-100 flex-1 flex-col justify-center py-3 lg:pb-6">
          <Alert id="authErrorBanner" variant="error" className="mb-4 hidden">
            <AlertCircle aria-hidden="true" />
            <AlertDescription />
          </Alert>
          <Status id="verifyStatus" />
          <SignIn />
          <SignUp />
          <form id="resetForm" className="hidden">
            <h2 className={heading}>Set a new password</h2>
            <p className="my-5 text-muted-foreground">Your other sessions will be signed out.</p>
            <label className="grid gap-2 text-sm font-medium">
              New password
              <Field
                id="resetPassword"
                type="password"
                minLength={10}
                placeholder="At least 10 characters"
                autoComplete="new-password"
                required
              />
            </label>
            <Button fullWidth type="submit" id="btnResetPassword" className="mt-6 h-12">
              Update password
            </Button>
            <Status id="resetStatus" />
          </form>
        </div>
        <footer className={`flex flex-wrap items-center justify-center gap-x-5 py-3 text-sm ${muted}`}>
          <Button tone="quiet" id="btnAbout" className="px-0! font-normal!">
            About
          </Button>
          <a href="/privacy" className="inline-flex min-h-11 items-center text-inherit hover:underline">
            Privacy
          </a>
          <a href="/terms" className="inline-flex min-h-11 items-center text-inherit hover:underline">
            Terms
          </a>
          <a href="/support" className="inline-flex min-h-11 items-center text-inherit hover:underline">
            Support
          </a>
        </footer>
      </div>
      <About />
    </main>
  );
}

import React from 'react';
import { ChevronDown, Download, FolderOpen, KeyRound, Monitor, ShieldCheck } from 'lucide-react';
import { Badge, Card } from '../coss';
import { Button } from '../shared';

const steps = [
  [
    Monitor,
    'Enable connectivity',
    <>
      Open your company in TallyPrime. Go to <strong>F1 → Settings → Connectivity</strong>. Set
      TallyPrime to <strong>Server</strong> on port <strong>9000</strong>.
    </>,
  ],
  [
    FolderOpen,
    'Install the connector',
    <span id="installSteps">
      Open the download on the PC or cloud VM running TallyPrime. Follow the instructions for your
      package.
    </span>,
  ],
  [
    KeyRound,
    'Pair your company',
    <>
      In the workspace, open <strong>Account → Connect Tally</strong>. Paste the code into the
      connector within 15 minutes. The first masters sync runs automatically.
    </>,
  ],
] as const;

export function Connector() {
  return (
    <main
      id="main"
      className="mx-auto w-full max-w-6xl space-y-10 px-4 py-6 wrap-anywhere sm:px-8 sm:py-10"
    >
      <section className="grid overflow-hidden rounded-3xl border border-border bg-stone-100 text-teal-950 shadow-xs/5 md:grid-cols-2 dark:bg-teal-950 dark:text-white">
        <div className="flex flex-col items-start justify-center gap-4 p-6 lg:p-10">
          <Badge variant="outline" className="border-teal-800/25 bg-white/60 text-teal-900 dark:border-teal-200/25 dark:bg-white/10 dark:text-teal-100">
            <Monitor size={14} /> Windows connector
          </Badge>
          <h1 className="font-display text-4xl leading-tight font-medium tracking-tight lg:text-5xl">
            Connect TallyPrime
          </h1>
          <p id="bundleSummary" className="max-w-md leading-relaxed text-zinc-700 dark:text-teal-50">
            Link your workspace to the computer running TallyPrime. Your books stay on that
            computer, with no changes to your router or firewall.
          </p>
          <div className="mt-2 flex flex-wrap items-center gap-3">
            <Button id="downloadBtn" href="/api/connector/download">
              <Download size={18} />
              <span id="downloadLabel">Download connector</span>
            </Button>
            <Badge variant="secondary" id="bundleBadge" aria-live="polite">
              Checking package…
            </Badge>
          </div>
          <p id="bundleNote" className="text-sm leading-relaxed text-zinc-600 dark:text-zinc-200">
            Check the package details below before installing.
          </p>
        </div>
        <img
          src="/static/images/bridge.jpg"
          alt=""
          width="1122"
          height="1402"
          className="h-40 w-full object-cover object-bottom sm:h-56 md:h-full md:min-h-0 md:max-h-112 md:self-end"
        />
      </section>
      <section aria-labelledby="setup">
        <h2 id="setup" className="mb-5 text-2xl font-semibold tracking-tight">
          Set up your connection
        </h2>
        <ol className="grid gap-4 md:grid-cols-3">
          {steps.map(([Icon, title, body], i) => (
            <li key={title}>
              <Card className="h-full p-5 lg:p-6">
                <div className="flex items-center justify-between text-primary">
                  <Icon size={22} />
                  <Badge variant="outline" size="sm" className="uppercase tracking-wider">
                    Step {i + 1}
                  </Badge>
                </div>
                <h3 className="mt-5 mb-2 text-lg font-semibold tracking-tight">{title}</h3>
                <p className="text-sm leading-6 text-muted-foreground">{body}</p>
              </Card>
            </li>
          ))}
        </ol>
      </section>
      <section className="grid gap-6 pb-4 lg:grid-cols-2 lg:gap-12">
        <div className="space-y-3">
          <h2 className="flex items-center gap-2 text-lg font-semibold">
            <ShieldCheck size={21} className="text-primary" /> Control over your books
          </h2>
          <p className="text-sm leading-6 text-muted-foreground">
            The connector makes encrypted outbound requests for the company you approve. Vouchers
            arrive as optional drafts by default for review in Tally. Disconnecting the PC cancels
            queued vouchers and refunds their credits.
          </p>
        </div>
        <details className="group self-start rounded-2xl border border-border bg-card px-5 text-card-foreground shadow-xs/5">
          <summary className="flex cursor-pointer list-none items-center justify-between gap-3 py-4 font-semibold">
            Package verification &amp; manual setup
            <ChevronDown
              className="shrink-0 transition-transform duration-200 ease-damped group-open:rotate-180"
              size={18}
            />
          </summary>
          <div className="space-y-4 pb-5 text-sm leading-6">
            <p id="bundleInfo" className="wrap-anywhere font-mono text-xs leading-5">
              Loading package details…
            </p>
            <p>
              <strong>Tally on cloud?</strong> Run the connector in the same Windows session as
              TallyPrime.
            </p>
            <p>
              Check the SHA-256 checksum before running an unsigned download. For a ZIP, extract to
              a permanent folder such as <code>C:\BridgeAI\Connector</code>.
            </p>
            <p>
              IT administrators and Mac or Linux users can run these commands from the extracted
              folder.
            </p>
            <pre
              id="pairCommands"
              className="rounded-xl border border-border bg-muted/60 p-3 font-mono text-xs leading-5 whitespace-pre-wrap"
            />
            <p>
              Pairing tokens stay in <code>~/.bridge-ai/agent-state.json</code> on this computer.
            </p>
          </div>
        </details>
      </section>
    </main>
  );
}

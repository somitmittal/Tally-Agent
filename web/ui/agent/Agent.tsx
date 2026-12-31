import React from 'react';
import { ArrowRight, ArrowUp, Check, ChevronDown, Copy, Inbox, RefreshCw, Sparkles, Upload, X } from 'lucide-react';
import { Button, Dialog, Field } from '../shared';

const surface = 'rounded-2xl border border-zinc-200 bg-white dark:border-zinc-700 dark:bg-zinc-900';
const muted = 'text-sm text-zinc-600 dark:text-zinc-400';

export function Overview() {
  return <>
    <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 id="homeTitle" className="text-3xl font-semibold tracking-tight">Today, across your clients</h1>
        <p id="homeGreeting" className={`mt-1 ${muted}`}/>
        <p id="homeActiveClient" className="mt-1 hidden text-sm font-medium"/>
      </div>
      <div className="flex items-center gap-2">
        <Button id="btnHomeRefresh" tone="quiet" aria-label="Refresh dashboard" className="size-11 px-0!"><RefreshCw size={17}/></Button>
        <Button data-goto="importcentre" tone="outline"><Upload size={17}/>Import client files</Button>
      </div>
    </div>
    <section id="homeAgentBrief" aria-live="polite" className="mb-5 flex hidden flex-wrap items-center gap-4 rounded-2xl bg-teal-950 p-5 text-white sm:p-6">
      <div className="min-w-0 basis-80 grow">
        <h2 className="mb-2 flex items-center gap-2 text-lg font-semibold text-white"><Sparkles size={20} className="text-teal-200"/>Agent brief</h2>
        <p id="homeBriefText" className="text-sm leading-relaxed text-teal-50"/>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button data-goto="agentinbox" className="bg-white! text-teal-950! hover:bg-teal-50!">Review decisions <ArrowRight size={16}/></Button>
        <Button tone="outline" id="btnBriefAsk" className="border-teal-200/40! text-white! hover:bg-teal-900!">Ask AI</Button>
      </div>
    </section>
    <div id="homeHero" className="mb-5 flex flex-wrap gap-5">
      <section className={`${surface} flex min-w-0 grow basis-80 flex-col items-start p-5 sm:p-6`}>
        <p id="homeHeroEyebrow" className={`font-medium ${muted}`}/>
        <p id="homeHeroAmount" aria-live="polite" className="my-3 text-3xl font-semibold tracking-tight text-zinc-950 tabular-nums sm:text-4xl dark:text-white">—</p>
        <p id="homeHeroScope" className="hidden text-sm font-medium">Totals across all clients</p>
        <p id="homeHeroSub" className={`mb-3 leading-relaxed ${muted}`}/>
        <Button tone="link" className="mt-auto" data-goto="stuckmoney">Review money to recover <ArrowRight size={16}/></Button>
      </section>
      <section className={`${surface} min-w-0 grow basis-96 p-5 sm:p-6 has-[.hidden]:hidden`}>
        <h2 className="mb-2 text-lg font-semibold">Desk readiness</h2>
        <div id="homeRings" className="hidden" aria-live="polite"/>
      </section>
    </div>
    <template id="readinessRow">
      <Button tone="quiet" fullWidth className="grid! grid-cols-3 gap-3! px-1! text-left">
        <span data-label=""/><progress className="col-span-1 h-2 w-full appearance-auto overflow-hidden rounded-full accent-teal-700 dark:accent-teal-300" max="100" aria-hidden="true"/>
        <span data-score="" className="text-right tabular-nums"/>
      </Button>
    </template>
  </>;
}

export function AgentInbox() {
  return <section className="view-panel hidden" id="viewAgentInbox" aria-labelledby="agentInboxTitle">
    <div className="flex flex-wrap items-center justify-between gap-3">
      <h1 id="agentInboxTitle" className="flex items-center gap-3 text-3xl font-semibold tracking-tight"><Inbox className="text-teal-700 dark:text-teal-300"/>Agent inbox</h1>
      <Button id="btnResetDecisions" tone="outline" className="hidden"><RefreshCw size={16}/>Reset demo decisions</Button>
    </div>
    <p id="agentBriefLine" className={`mt-3 max-w-3xl leading-relaxed ${muted}`}>Review proposed actions before anything is sent or posted.</p>
    <div id="agentCards" role="group" aria-label="Filter by agent" className="my-5 flex flex-wrap gap-2"/>
    <template id="agentFilter">
      <Button tone="outline" aria-pressed="false" className="rounded-full! px-3! aria-pressed:border-teal-700 aria-pressed:bg-teal-50 aria-pressed:text-teal-900 dark:aria-pressed:bg-teal-950 dark:aria-pressed:text-teal-100">
        <span data-label=""/><span data-count="" className="rounded-full bg-zinc-500/10 px-2 py-0.5 text-xs tabular-nums"/>
      </Button>
    </template>
    <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
      <h2 id="agentPendingLabel" className="text-lg font-semibold"/>
      <Button id="btnBulkApprove" tone="outline" className="hidden">Approve selected decisions</Button>
    </div>
    <p id="bulkNote" className={`mb-4 empty:hidden ${muted}`}/>
    <div id="agentActionList" className="grid min-w-0 gap-4" aria-live="polite"/>
    <template id="undoLearned"><Button tone="outline" data-ai-unlearn="">Undo</Button></template>
    <template id="decision">
      <article tabIndex={0} className={`${surface} min-w-0 p-5 wrap-anywhere transition-shadow duration-300 ease-damped focus:ring-2 focus:ring-teal-600 motion-reduce:transition-none sm:p-6`}>
        <div className="flex flex-wrap items-center gap-2">
          <span data-agent-label="" className="text-sm font-semibold text-teal-800 dark:text-teal-300"/>
          <span data-priority="" className="rounded-full px-2.5 py-1 text-xs font-medium capitalize"/>
          <span data-confidence="" className={muted}/>
          <strong data-amount="" className="ml-auto text-lg tabular-nums"/>
        </div>
        <h3 data-title="" className="mt-3 text-lg font-semibold"/>
        <p data-client="" className="mt-1 text-sm font-medium empty:hidden"/>
        <p data-reason="" className={`mt-1 leading-relaxed ${muted}`}/>
        <details className="group mt-2 text-sm">
          <summary className="w-fit cursor-pointer gap-2 py-3 font-medium"><ChevronDown size={16} className="transition-transform duration-300 ease-damped group-open:rotate-180 motion-reduce:transition-none"/>Evidence and confidence</summary>
          <p data-why="" className={muted}/><p data-basis="" className={`mt-1 ${muted}`}/>
        </details>
        <details className="group" data-draft="">
          <summary className="w-fit cursor-pointer gap-2 py-3 text-sm font-medium"><ChevronDown size={16} className="transition-transform duration-300 ease-damped group-open:rotate-180 motion-reduce:transition-none"/>Review draft</summary>
          <textarea rows={4} aria-label="Chase draft" className="w-full rounded-xl border border-zinc-300 p-3 text-base focus:outline-teal-700 dark:border-zinc-600"/>
        </details>
        <p data-status="" className="mt-3 text-sm empty:hidden"/>
        <div data-actions="" className="mt-3 flex flex-wrap items-center gap-2">
          <Button data-ai-decide="approved"><Check size={17}/><span>Approve</span></Button>
          <Button tone="outline" data-ai-copy=""><Copy size={16}/>Copy draft</Button>
          <Button tone="quiet" data-ai-decide="rejected">Reject</Button>
          <Button tone="link" href="#/" data-desk="" className="ml-auto">Open desk <ArrowRight size={16}/></Button>
        </div>
      </article>
    </template>
    <details className={`mt-5 p-5 ${surface}`}><summary className="cursor-pointer font-semibold">Audit trail and learned rules</summary>
      <div id="agentLearned" className="mt-4"/><div id="agentAudit" className="mt-4"/>
    </details>
    <div className={`mt-5 flex flex-wrap justify-between gap-3 ${muted}`}>
      <span id="agentModeNote"/><span>J / K to move · A to approve · R to reject</span>
    </div>
  </section>;
}

export function Copilot() {
  return <Dialog id="copilotBackdrop" label="copilotTitle">
    <div className="mb-4 flex items-center justify-between">
      <h2 id="copilotTitle" className="flex items-center gap-2 text-xl font-semibold text-inherit"><Sparkles size={22} className="text-teal-700 dark:text-teal-300"/>Ask TallyBridge</h2>
      <Button tone="quiet" id="btnCopilotClose" aria-label="Close Ask AI" className="size-11 px-0!"><X size={19}/></Button>
    </div>
    <form id="copilotForm" className="flex gap-2">
      <Field type="text" id="copilotInput" autoComplete="off" placeholder="Ask a question or draft an entry" aria-label="Ask TallyBridge" required/>
      <Button type="submit" aria-label="Send question" className="size-12 shrink-0 px-0!"><ArrowUp size={21}/></Button>
    </form>
    <div id="copilotSuggestions" className="mt-4 grid gap-1"/>
    <template id="suggestion"><Button tone="quiet" fullWidth className="justify-between! px-2! text-left"><span/><ArrowRight size={16}/></Button></template>
    <template id="copilotProgress">
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
        <span>Checking your data… <span data-ai-elapsed="">0s</span></span>
        <Button tone="outline" data-ai-cancel="">Cancel</Button>
      </div>
    </template>
    <template id="copilotRow">
      <Button tone="outline" fullWidth className="mt-2 flex-wrap justify-between! gap-2! px-3! py-3! text-left">
        <span className="min-w-0 grow basis-48"><strong className="font-semibold"/><small className="mt-1 block text-xs font-normal text-zinc-600 dark:text-zinc-400"/></span>
        <span data-amount="" className="tabular-nums"/>
      </Button>
    </template>
    <template id="copilotRoute"><Button tone="link" className="mt-2">Open in workspace <ArrowRight size={16}/></Button></template>
    <div id="copilotAnswer" aria-live="polite" className="mt-4 max-h-96 overflow-auto wrap-anywhere"/>
    <p className={`mt-4 border-t border-zinc-200 pt-4 dark:border-zinc-700 ${muted}`} id="copilotMode">Answers use your workspace data. You review each draft before posting.</p>
  </Dialog>;
}

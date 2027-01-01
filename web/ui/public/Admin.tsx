import React from 'react';
import {
  Badge,
  Card,
  CardDescription,
  CardHeader,
  CardPanel,
  CardTitle,
  Checkbox,
  Input,
  Select,
  Table,
  TableBody,
  TableHead,
  TableHeader,
  TableRow,
} from '../coss';
import { Button } from '../shared';

export function AdminHeaderActions() {
  return (
    <div className="row">
      <Badge variant="info" id="health" className="pill info">
        checking…
      </Badge>
      <Button tone="outline" id="refreshBtn" className="hidden">
        Refresh
      </Button>
      <Button tone="outline" id="logoutBtn" className="hidden">
        Lock
      </Button>
    </div>
  );
}

export function AdminConsole() {
  return (
    <div id="app" hidden>
      <div className="stats">
        <Card className="stat">
          <b id="statUsers">–</b>
          <span>Users</span>
        </Card>
        <Card className="stat">
          <b id="statWorkspaces">–</b>
          <span>Workspaces</span>
        </Card>
        <Card className="stat">
          <b id="statActive">–</b>
          <span>Active workspaces</span>
        </Card>
        <Card className="stat">
          <b id="statCredits">–</b>
          <span>Credits outstanding</span>
        </Card>
        <Card className="stat">
          <b id="statAgents">–</b>
          <span>Connector agents</span>
        </Card>
        <Card className="stat">
          <b id="statPending">–</b>
          <span>Suspended</span>
        </Card>
      </div>

      <Card className="card">
        <CardHeader className="p-0 pb-2 sm:p-0 sm:pb-2">
          <CardTitle>Workspaces</CardTitle>
        </CardHeader>
        <CardPanel className="p-0 sm:p-0">
          <CardDescription className="sub">
            Workspaces are created by self-serve signup and are active immediately with starter
            credits — there is no approval step and no trial. Grant credits, suspend/reactivate,
            register companies, add members and mint connector pairing codes here.
          </CardDescription>
          <Table containerClassName="scroll">
            <TableHeader>
              <TableRow>
                <TableHead>Workspace</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Created</TableHead>
                <TableHead>Credits</TableHead>
                <TableHead>Members / companies</TableHead>
                <TableHead>Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="wsRows" />
          </Table>
          <div id="wsDetail" />
        </CardPanel>
      </Card>

      <div className="grid2">
        <Card className="card">
          <CardHeader className="p-0 pb-2 sm:p-0 sm:pb-2">
            <CardTitle>Users</CardTitle>
          </CardHeader>
          <CardPanel className="p-0 sm:p-0">
            <CardDescription className="sub">
              Users sign themselves up and can sign in immediately. Admins view, suspend and
              reactivate here; password resets go through the email reset flow.
            </CardDescription>
            <Table containerClassName="scroll">
              <TableHeader>
                <TableRow>
                  <TableHead>User</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Email verified</TableHead>
                  <TableHead>Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody id="userRows" />
            </Table>
          </CardPanel>
        </Card>

        <Card className="card">
          <CardHeader className="p-0 pb-2 sm:p-0 sm:pb-2">
            <CardTitle>Cloud AI key slot</CardTitle>
          </CardHeader>
          <CardPanel className="p-0 sm:p-0">
            <CardDescription className="sub">
              Admin only. The key is write-only here — only a masked form is ever shown. Users only
              ever see “Local / Cloud”.
            </CardDescription>
            <div id="llmStatus" className="small muted">
              Loading…
            </div>
            <form id="llmForm" className="row mt-3">
              <Select id="llmProvider" aria-label="AI provider" containerClassName="w-auto min-w-36">
                <option value="openrouter">OpenRouter</option>
                <option value="gemini">Gemini</option>
                <option value="openai">OpenAI</option>
                <option value="anthropic">Anthropic</option>
                <option value="generic">Generic</option>
              </Select>
              <Input
                nativeInput
                id="llmKey"
                aria-label="API key"
                type="password"
                className="grow"
                placeholder="API key (saved encrypted, never shown again)"
                autoComplete="off"
              />
              <Input
                nativeInput
                id="llmModel"
                aria-label="Optional model"
                className="w-auto min-w-36"
                placeholder="Model (optional)"
              />
              <Button className="primary" type="submit">
                Save key
              </Button>
            </form>
            <div className="row mt-3">
              <Button tone="outline" id="llmTestStub">
                Test (no spend)
              </Button>
              <Button tone="outline" id="llmTestLive">
                Test live (models list)
              </Button>
              <Button tone="destructiveOutline" id="llmClear" className="danger">
                Clear saved key
              </Button>
            </div>
            <pre id="llmResult" hidden />
          </CardPanel>
        </Card>
      </div>

      <Card className="card" id="consentCard">
        <CardHeader className="p-0 pb-2 sm:p-0 sm:pb-2">
          <CardTitle>Cloud AI consent</CardTitle>
        </CardHeader>
        <CardPanel className="p-0 sm:p-0">
          <CardDescription className="sub">
            Consent is bound to the exact provider and destination below — consent for one provider
            never authorises another, and demo data never goes to the cloud. Cloud egress still also
            needs the server consent setting and the user&apos;s Cloud tick. Revoking takes effect on
            the next request.
          </CardDescription>
          <div className="row">
            <Select id="consentWs" containerClassName="grow" aria-label="Workspace" />
            <Select
              id="consentProvider"
              containerClassName="w-auto min-w-64"
              aria-label="Provider"
            >
              <option value="openrouter">OpenRouter — openrouter.ai</option>
              <option value="gemini">Gemini — generativelanguage.googleapis.com</option>
              <option value="openai">OpenAI — api.openai.com</option>
              <option value="anthropic">Anthropic — api.anthropic.com</option>
            </Select>
          </div>
          <div className="checkrow my-3">
            <span className="muted small">Purposes:</span>
            <label>
              <Checkbox className="consentPurpose" value="document_parse" defaultChecked /> Document
              parse
            </label>
            <label>
              <Checkbox className="consentPurpose" value="ai_entry" defaultChecked /> AI entry /
              copilot
            </label>
          </div>
          <div className="row">
            <Button className="primary" id="consentGrantBtn">
              Grant consent for this provider
            </Button>
            <Button tone="outline" id="consentRefreshBtn">
              Refresh grants
            </Button>
          </div>
          <div id="consentList" className="mt-4" />
        </CardPanel>
      </Card>

      <Card className="card" id="pairingCard">
        <CardHeader className="p-0 pb-2 sm:p-0 sm:pb-2">
          <CardTitle>Connect Tally — pairing wizard</CardTitle>
        </CardHeader>
        <CardPanel className="p-0 sm:p-0">
          <CardDescription className="sub">
            Mint a one-time code here; the customer downloads the connector bundle on the Tally PC
            and pairs with the code (command line today — signed tray installer not shipped yet).
            Customers can also self-serve this from their account menu.
          </CardDescription>
          <div className="row">
            <Select id="pairWs" containerClassName="grow" aria-label="Workspace to pair" />
            <Button className="primary" id="pairMintBtn">
              Start pairing — get code
            </Button>
          </div>
          <div id="pairWizard" className="mt-4" />
        </CardPanel>
      </Card>

      <Card className="card">
        <CardHeader className="p-0 pb-2 sm:p-0 sm:pb-2">
          <CardTitle>Connectors</CardTitle>
        </CardHeader>
        <CardPanel className="p-0 sm:p-0">
          <CardDescription className="sub">
            Honest status: live-capable adapters need the customer&apos;s own credentials and a first
            real-account smoke test; file-import connectors have no public API and export/import
            files instead. Tally runs through the outbound connector agent next to TallyPrime.
          </CardDescription>
          <Table containerClassName="scroll">
            <TableHeader>
              <TableRow>
                <TableHead>Connector</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>How it connects</TableHead>
                <TableHead>Credential slots</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="connectorRows" />
          </Table>
          <h3 className="mt-5 mb-2 text-sm font-semibold">Paired Tally agents</h3>
          <Table containerClassName="scroll">
            <TableHeader>
              <TableRow>
                <TableHead>Agent</TableHead>
                <TableHead>Workspace</TableHead>
                <TableHead>Companies</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Last heartbeat</TableHead>
                <TableHead>Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="agentRows" />
          </Table>
        </CardPanel>
      </Card>

      <Card className="card">
        <CardHeader className="p-0 pb-2 sm:p-0 sm:pb-2">
          <CardTitle>Audit log</CardTitle>
        </CardHeader>
        <CardPanel className="p-0 sm:p-0">
          <CardDescription className="sub">
            Append-only. Latest 100 events across all workspaces.
          </CardDescription>
          <Table containerClassName="scroll">
            <TableHeader>
              <TableRow>
                <TableHead>When</TableHead>
                <TableHead>Actor</TableHead>
                <TableHead>Action</TableHead>
                <TableHead>Workspace</TableHead>
                <TableHead>Details</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody id="auditRows" />
          </Table>
        </CardPanel>
      </Card>
    </div>
  );
}

export function AdminModal() {
  return (
    <div
      id="modalBackdrop"
      className="admin fixed inset-0 z-50 place-items-center bg-black/32 p-4 backdrop-blur-xs"
      hidden
    >
      <Card className="modal" role="dialog" aria-modal="true" aria-labelledby="modalTitle">
        <h2 id="modalTitle" />
        <p className="sub" id="modalBody" />
        <form id="modalForm">
          <div id="modalFields" />
          <p id="modalError" className="small text-destructive-foreground" />
          <div className="row mt-3">
            <Button tone="outline" type="button" id="modalCancel">
              Cancel
            </Button>
            <Button type="submit" className="primary grow" id="modalSubmit">
              Confirm
            </Button>
          </div>
        </form>
      </Card>
    </div>
  );
}

import React from 'react';
import { AlertTriangle } from 'lucide-react';
import { Alert, AlertDescription, AlertTitle } from '../coss';

export function SupportNotice() {
  return (
    <Alert variant="warning" role="note" className="warn my-4">
      <AlertTriangle aria-hidden="true" />
      <AlertTitle>
        <h2 id="contact-read-this-first">Contact — read this first</h2>
      </AlertTitle>
      <AlertDescription className="text-foreground">
        <p id="supportContact">Support contact loading…</p>
        <p id="operatorContact">Operator details loading…</p>
        <p>
          <strong>
            Until a support address is published above, there is no{'\n'}human support channel
          </strong>{' '}
          — no email, phone or chat to reach. That is a pre-launch placeholder, stated plainly
          rather than hidden: a real support address and the operator&apos;s legal name/address must
          be published before paid launch.{' '}
          <span id="paymentsStatus">
            Payments are not live yet, so nobody can take payment or sell you credits today —{' '}
            <strong>do not pay anyone</strong> (UPI, link or otherwise) who claims they can.
          </span>{' '}
          If your balance is zero, parsing and review still work; posting needs credits granted by
          your workspace administrator until checkout launches. The self-help fixes below cover the
          common cases.
        </p>
      </AlertDescription>
    </Alert>
  );
}

export function TermsNotice() {
  return (
    <Alert variant="warning" role="note" className="warn my-4">
      <AlertTriangle aria-hidden="true" />
      <AlertTitle>
        <h2 id="honest-status">Honest status</h2>
      </AlertTitle>
      <AlertDescription className="text-foreground">
        <p>
          Launch draft. Operator legal name, registered address, governing law and grievance contact
          are <strong>placeholders to be published before paid launch</strong> — the exact missing
          items are listed below. <strong>Payments are not live yet</strong>: checkout cannot take
          money and nobody can sell you credits today, whatever anyone claims. The Firm allowance
          shown (24,000 credits/year upfront proposed at ~₹7,000/year) is the concrete proposed
          launch allowance, to be confirmed in writing before any charge.
        </p>
        <p id="operatorContact">Operator details loading…</p>
        <p id="supportContact">Support contact loading…</p>
      </AlertDescription>
    </Alert>
  );
}

export function PrivacyNotice() {
  return (
    <Alert variant="warning" role="note" className="warn my-4">
      <AlertTriangle aria-hidden="true" />
      <AlertTitle>
        <h2 id="honest-status">Honest status</h2>
      </AlertTitle>
      <AlertDescription className="text-foreground">
        <p>
          This is a launch draft. The legal operator name, registered address and grievance contact
          are <strong>placeholders to be published before paid launch</strong> — they are not
          invented here, and the exact missing items are listed below. Payments are not live yet.{' '}
          <strong>
            No{'\n'}SOC 1, SOC 2 or ISO 27001 certification is held or claimed
          </strong>
          , and no data-residency guarantee is made until the operator details are published.
        </p>
        <p id="operatorContact">Operator details loading…</p>
        <p id="supportContact">Support contact loading…</p>
      </AlertDescription>
    </Alert>
  );
}

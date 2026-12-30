# Launch checklist — what code cannot do for you

Everything below needs the operator (keys, registration, money, or a
real machine). The code slots are built and mock-tested; each item
names the exact env/config that flips it live. Run
`python3 scripts/check_launch_readiness.py` any time for the current
configured/missing state (it never prints secret values).

## Payments (Razorpay / Stripe) — NOT live until all done

- [ ] Business registration + bank account for provider KYC
      (Razorpay/Stripe India onboarding; GST treatment of prices
      confirmed with a CA — catalog prices are indicative until then).
- [ ] Create provider account; get keys. Set in `.env`:
      `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` (or
      `STRIPE_SECRET_KEY` + `PLATFORM_PUBLIC_BASE_URL`).
- [ ] Register webhook `POST https://<host>/api/platform/payments/razorpay/webhook`
      (events: `order.paid`, `payment.captured`) or
      `.../payments/stripe/webhook` (`checkout.session.completed`);
      set `RAZORPAY_WEBHOOK_SECRET` / `STRIPE_WEBHOOK_SECRET`.
- [ ] Test-mode end-to-end: checkout → webhook → credits granted
      once; replay the webhook → no double grant; wrong amount →
      refused. (Mock versions: `test_gap_slots.py`.)
- [ ] Publish refund/cancellation policy + operator identity
      (below), then set `PAYMENTS_LIVE=1`. Until then checkout is
      the honest `payments_not_live` placeholder.

## Email (SMTP) — verification/reset delivery

- [ ] Mail provider account (any SMTP: SES, Zoho, Google Workspace…);
      set `PLATFORM_MAIL_MODE=smtp`, `SMTP_HOST/PORT/USER/PASSWORD/FROM`.
- [ ] SPF/DKIM/DMARC DNS records for the sending domain.
- [ ] Send a real verification + reset mail to an external inbox;
      check spam folder. Without SMTP the app honestly reports
      no email sent (dev sink) — do not host real users that way.

## WhatsApp capture (official Cloud API only — no Baileys/QR)

- [ ] Meta Business verification + WhatsApp Business number
      (registration; a dedicated number, not a personal one).
- [ ] Create Meta app; set `WHATSAPP_VERIFY_TOKEN` (you invent it),
      `WHATSAPP_APP_SECRET`, `WHATSAPP_ACCESS_TOKEN`,
      `WHATSAPP_PHONE_NUMBER_ID`; register webhook
      `https://<host>/api/platform/capture/whatsapp/webhook`.
- [ ] Route captures: `WHATSAPP_WORKSPACE_ID` (single firm) or
      `WHATSAPP_WORKSPACE_MAP_JSON` (phone_number_id → workspace).
- [ ] Outbound messaging (reminders etc.) is NOT built: it needs
      approved templates + opt-in consent handling. Receiving
      invoice photos/PDFs is the capture slot that exists.

## Email capture (IMAP)

- [ ] Dedicated mailbox (e.g. invoices@yourdomain); set
      `IMAP_HOST/USER/PASSWORD`, `CAPTURE_WORKSPACE_ID`.
- [ ] Poll via admin `POST /api/platform/capture/email/poll` or cron;
      attachments land in the capture inbox for parse/review.

## Hosting (Oracle Always Free + Cloudflare)

- [ ] Oracle + Cloudflare accounts, domain; tunnel token in `.env`.
- [ ] `bash deploy/oracle-cloudflare/bootstrap.sh`, health check,
      backup + restore drill, off-VM backup copy, cron backup.
      See `deploy/oracle-cloudflare/README.md`.

## Connector installer (Windows)

- [ ] Code-signing certificate (OV/EV) — unsigned bundle trips
      SmartScreen; signing steps in
      `connector_agent/installer/README.md`.
- [ ] Windows PC with real TallyPrime: build exe, pair, masters
      sync, optional-voucher post, duplicate replay, uninstall.
- [ ] Tray UI (pairing/status/logs) — scaffolding only today.

## Support / operator identity (generic placeholders until set)

- [ ] `SUPPORT_EMAIL` (a mailbox someone actually reads),
      `OPERATOR_NAME`, `OPERATOR_ADDRESS`, `GRIEVANCE_EMAIL`.
      Privacy/terms/support pages list exactly what is missing
      until all are set; never invent these.
- [ ] Support hours/SLA you can actually honour, refund policy,
      data-retention + deletion process, incident contact.

## Trust / compliance (before charging strangers)

- [ ] Real-account smoke tests for connector adapters
      (Odoo/Zoho/QuickBooks/Xero are mock-tested only).
- [ ] Security review / pen test; SOC 2 / ISO 27001 only if and
      when actually certified — the app claims neither today.
- [ ] Terms/privacy reviewed by a lawyer for the operating entity.

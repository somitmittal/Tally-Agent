import React from 'react';
import { Camera, FilePlus2, Mic, Sparkles, Upload } from 'lucide-react';
import { Badge, Card } from '../coss';
import { Button, Field } from '../shared';

export function Entry() {
  return (
    <>
      <h1 className="mb-5 flex items-center gap-3 text-2xl font-semibold tracking-tight sm:text-3xl">
        <FilePlus2 className="text-primary" />
        Create entries
      </h1>
      <Card id="nlIntakeCard" className="p-4 sm:p-6">
        <h2 className="mb-1 flex items-center gap-2 text-lg font-semibold">
          <Sparkles size={18} className="text-primary" />
          Describe an entry
        </h2>
        <p className="mb-4 text-sm text-muted-foreground">
          Include the amount, date and ledger. You’ll review the voucher before posting.
        </p>
        <div className="flex flex-wrap items-center gap-2">
          <div className="min-w-0 grow basis-80">
            <Field
              type="text"
              id="nlEntryInput"
              placeholder="Paid rent 45000 from HDFC yesterday"
              aria-label="Describe an accounting entry in one line"
              autoComplete="off"
            />
          </div>
          <Button
            id="btnNlVoice"
            tone="outline"
            title="Voice input where your browser supports it"
          >
            <Mic size={16} />
            Voice
          </Button>
          <Button id="btnNlDraft" className="max-sm:grow">
            Draft voucher
          </Button>
        </div>
        <details className="mt-2">
          <summary className="w-fit cursor-pointer py-3 text-sm font-medium text-primary">
            Try an example
          </summary>
          <div className="flex flex-wrap gap-2" id="nlExamples" />
        </details>
        <div id="nlEntryResult" aria-live="polite" />
      </Card>
      <Card className="mt-5 p-4 sm:p-6">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-lg font-semibold">Upload documents</h2>
          <div
            role="group"
            aria-label="Processing mode"
            className="flex flex-wrap gap-1 rounded-lg bg-muted p-1"
          >
            <Button
              tone="quiet"
              id="engineBtnLocal"
              data-engine="local"
              aria-pressed="true"
              className="active min-h-9 px-3! py-1.5"
            >
              Local{' '}
              <Badge variant="success" size="sm" id="engineLocalBadge">
                NO CLOUD AI
              </Badge>
            </Button>
            <Button
              tone="quiet"
              id="engineBtnLlm"
              data-engine="llm"
              aria-pressed="false"
              aria-controls="aiEngineCard"
              className="min-h-9 px-3! py-1.5"
              title="Cloud AI processing requires consent"
            >
              Cloud AI
            </Button>
          </div>
        </div>
        <div
          id="dropZone"
          className="flex cursor-pointer flex-col items-center gap-3 rounded-xl border-2 border-dashed border-primary/30 bg-primary/4 px-3 py-6 text-center transition-colors duration-200 ease-damped hover:border-primary/60 sm:py-9 dark:bg-primary/6"
        >
          <input
            type="file"
            id="fileInput"
            hidden
            multiple
            accept=".pdf,.xlsx,.xls,.csv,.tsv,.png,.jpg,.jpeg,.webp,.bmp,.tiff,.txt,.json"
          />
          <Upload className="text-primary" size={26} />
          <h3 className="text-base font-semibold">Drop statements, invoices or receipts here</h3>
          <p className="text-sm text-muted-foreground">
            PDF, Excel, CSV, TSV, images, text or JSON
          </p>
          <div className="flex flex-wrap justify-center gap-2">
            <Button id="browseDocuments">Choose files</Button>
            <Button id="btnCameraSnap" tone="outline">
              <Camera size={16} />
              Scan receipt
            </Button>
          </div>
          <p className="text-sm empty:hidden" id="uploadCostPreview" />
        </div>
        <input type="file" id="cameraInput" hidden accept="image/*" capture="environment" />
        <details className="mt-2">
          <summary className="cursor-pointer py-3 text-sm font-medium">
            Password-protected files
          </summary>
          <label className="grid gap-2 text-sm">
            PDF or Excel password
            <Field type="password" id="pdfPassword" autoComplete="off" />
          </label>
        </details>
      </Card>
    </>
  );
}

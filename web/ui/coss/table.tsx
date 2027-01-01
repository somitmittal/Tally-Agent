import * as React from "react";
import { cn } from "./utils";

export function Table({
  className,
  containerClassName,
  ...props
}: React.ComponentProps<"table"> & { containerClassName?: string }): React.ReactElement {
  return (
    <div
      className={cn(
        "relative w-full max-w-full overflow-x-auto rounded-xl border border-border bg-card",
        containerClassName,
      )}
      data-slot="table-container"
    >
      <table
        className={cn(
          "w-full caption-bottom border-collapse text-sm tabular-nums",
          className,
        )}
        data-slot="table"
        {...props}
      />
    </div>
  );
}

export function TableHeader({
  className,
  ...props
}: React.ComponentProps<"thead">): React.ReactElement {
  return (
    <thead
      className={cn("border-border border-b bg-muted/60 [&_tr]:border-b-0", className)}
      data-slot="table-header"
      {...props}
    />
  );
}

export function TableBody({
  className,
  ...props
}: React.ComponentProps<"tbody">): React.ReactElement {
  return (
    <tbody
      className={cn("[&_tr:last-child]:border-0", className)}
      data-slot="table-body"
      {...props}
    />
  );
}

export function TableFooter({
  className,
  ...props
}: React.ComponentProps<"tfoot">): React.ReactElement {
  return (
    <tfoot
      className={cn("border-border border-t bg-muted/50 font-medium", className)}
      data-slot="table-footer"
      {...props}
    />
  );
}

export function TableRow({
  className,
  ...props
}: React.ComponentProps<"tr">): React.ReactElement {
  return (
    <tr
      className={cn(
        "border-border border-b transition-colors hover:bg-muted/40 data-[state=selected]:bg-accent",
        className,
      )}
      data-slot="table-row"
      {...props}
    />
  );
}

export function TableHead({
  className,
  ...props
}: React.ComponentProps<"th">): React.ReactElement {
  return (
    <th
      className={cn(
        "h-10 px-3 text-left align-middle font-semibold text-muted-foreground text-xs tracking-normal whitespace-nowrap",
        className,
      )}
      data-slot="table-head"
      {...props}
    />
  );
}

export function TableCell({
  className,
  ...props
}: React.ComponentProps<"td">): React.ReactElement {
  return (
    <td
      className={cn("px-3 py-2.5 align-middle text-foreground", className)}
      data-slot="table-cell"
      {...props}
    />
  );
}

export function TableCaption({
  className,
  ...props
}: React.ComponentProps<"caption">): React.ReactElement {
  return (
    <caption
      className={cn("sr-only", className)}
      data-slot="table-caption"
      {...props}
    />
  );
}

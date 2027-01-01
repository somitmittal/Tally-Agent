import * as React from "react";
import { cn } from "./utils";

export function Card({
  className,
  ...props
}: React.ComponentProps<"div">): React.ReactElement {
  return (
    <div
      className={cn(
        "relative flex min-w-0 flex-col rounded-2xl border border-border bg-card not-dark:bg-clip-padding text-card-foreground shadow-xs/5 before:pointer-events-none before:absolute before:inset-0 before:rounded-[calc(var(--radius-2xl)-1px)] before:shadow-[0_1px_--theme(--color-black/4%)] dark:before:shadow-[0_-1px_--theme(--color-white/6%)]",
        className,
      )}
      data-slot="card"
      {...props}
    />
  );
}

export function CardFrame({
  className,
  ...props
}: React.ComponentProps<"div">): React.ReactElement {
  return (
    <div
      className={cn(
        "relative flex min-w-0 flex-col rounded-2xl border border-border bg-card/72 not-dark:bg-clip-padding p-1 text-card-foreground shadow-xs/5",
        className,
      )}
      data-slot="card-frame"
      {...props}
    />
  );
}

export function CardHeader({
  className,
  ...props
}: React.ComponentProps<"div">): React.ReactElement {
  return (
    <div
      className={cn(
        "flex flex-wrap items-start justify-between gap-2 px-5 pt-5 pb-3 sm:px-6 sm:pt-6",
        className,
      )}
      data-slot="card-header"
      {...props}
    />
  );
}

export function CardTitle({
  className,
  ...props
}: React.ComponentProps<"h2">): React.ReactElement {
  return (
    <h2
      className={cn("font-semibold text-lg leading-snug tracking-tight", className)}
      data-slot="card-title"
      {...props}
    />
  );
}

export function CardDescription({
  className,
  ...props
}: React.ComponentProps<"p">): React.ReactElement {
  return (
    <p
      className={cn("text-muted-foreground text-sm leading-relaxed", className)}
      data-slot="card-description"
      {...props}
    />
  );
}

export function CardPanel({
  className,
  ...props
}: React.ComponentProps<"div">): React.ReactElement {
  return (
    <div
      className={cn("flex-1 px-5 pb-5 sm:px-6 sm:pb-6 [[data-slot=card-header]+&]:pt-0", className)}
      data-slot="card-panel"
      {...props}
    />
  );
}

export function CardFooter({
  className,
  ...props
}: React.ComponentProps<"div">): React.ReactElement {
  return (
    <div
      className={cn(
        "flex flex-wrap items-center gap-2 border-border border-t px-5 py-4 sm:px-6",
        className,
      )}
      data-slot="card-footer"
      {...props}
    />
  );
}

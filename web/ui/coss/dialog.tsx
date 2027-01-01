import * as React from "react";
import { cn } from "./utils";

export function DialogSurface({
  className,
  ...props
}: React.ComponentProps<"dialog">): React.ReactElement {
  return (
    <dialog
      className={cn(
        "m-auto w-[min(calc(100%-2rem),36rem)] rounded-2xl border border-border bg-popover not-dark:bg-clip-padding p-5 text-popover-foreground shadow-lg/5 outline-none backdrop:bg-black/32 backdrop:backdrop-blur-xs sm:p-6 motion-safe:transition motion-safe:duration-200 motion-safe:ease-damped motion-safe:starting:scale-98 motion-safe:starting:opacity-0",
        className,
      )}
      data-slot="dialog-popup"
      {...props}
    />
  );
}

export function DialogHeader({
  className,
  ...props
}: React.ComponentProps<"div">): React.ReactElement {
  return (
    <div
      className={cn("mb-4 flex items-start justify-between gap-3", className)}
      data-slot="dialog-header"
      {...props}
    />
  );
}

export function DialogTitle({
  className,
  ...props
}: React.ComponentProps<"h2">): React.ReactElement {
  return (
    <h2
      className={cn("font-semibold text-lg leading-snug tracking-tight text-foreground", className)}
      data-slot="dialog-title"
      {...props}
    />
  );
}

export function DialogFooter({
  className,
  ...props
}: React.ComponentProps<"div">): React.ReactElement {
  return (
    <div
      className={cn(
        "mt-5 flex flex-wrap items-center justify-end gap-2 border-border border-t pt-4",
        className,
      )}
      data-slot="dialog-footer"
      {...props}
    />
  );
}

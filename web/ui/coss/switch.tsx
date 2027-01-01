import * as React from "react";
import { cn } from "./utils";

export type SwitchProps = Omit<React.ComponentProps<"input">, "type"> & {
  trackClassName?: string;
};

/**
 * Coss UI styled switch backed by a native checkbox so static HTML + vanilla JS
 * `.checked` reads and `change` listeners keep working without a client runtime.
 */
export function Switch({
  className,
  trackClassName,
  ...props
}: SwitchProps): React.ReactElement {
  return (
    <>
      <input
        type="checkbox"
        className={cn("peer sr-only", className)}
        data-slot="switch-input"
        {...props}
      />
      <span
        aria-hidden="true"
        data-slot="switch"
        className={cn(
          "toggle-slider relative inline-flex h-5.5 w-10 shrink-0 cursor-pointer items-center rounded-full border border-input bg-muted p-0.5 transition-colors peer-checked:border-primary peer-checked:bg-primary peer-focus-visible:ring-2 peer-focus-visible:ring-ring peer-focus-visible:ring-offset-1 peer-focus-visible:ring-offset-background",
          trackClassName,
        )}
      />
    </>
  );
}

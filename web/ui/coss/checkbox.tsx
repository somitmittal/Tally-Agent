import * as React from "react";
import { cn } from "./utils";

export function Checkbox({
  className,
  ...props
}: React.ComponentProps<"input">): React.ReactElement {
  return (
    <input
      type="checkbox"
      className={cn(
        "relative inline-flex size-4.5 shrink-0 cursor-pointer appearance-none items-center justify-center rounded-[4px] border border-input bg-background shadow-xs/5 outline-none transition-colors checked:border-primary checked:bg-primary focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background disabled:cursor-not-allowed disabled:opacity-64 sm:size-4 dark:bg-input/32 dark:checked:bg-primary",
        className,
      )}
      data-slot="checkbox"
      {...props}
    />
  );
}

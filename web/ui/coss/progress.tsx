import * as React from "react";
import { cn } from "./utils";

export function Progress({
  className,
  max = 100,
  value,
  ...props
}: React.ComponentProps<"progress">): React.ReactElement {
  return (
    <progress
      className={cn(
        "h-2 w-full appearance-none overflow-hidden rounded-full bg-muted accent-primary",
        className,
      )}
      data-slot="progress"
      max={max}
      value={value}
      {...props}
    />
  );
}

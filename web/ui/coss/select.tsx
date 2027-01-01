import { ChevronsUpDownIcon } from "lucide-react";
import * as React from "react";
import { cn } from "./utils";

export type SelectProps = Omit<React.ComponentProps<"select">, "size"> & {
  size?: "sm" | "default" | "lg";
  containerClassName?: string;
};

/**
 * Coss UI styled native select trigger.
 * Keeps standard <select> semantics so static HTML + vanilla JS handlers work directly.
 */
export function Select({
  className,
  containerClassName,
  size = "default",
  children,
  ...props
}: SelectProps): React.ReactElement {
  return (
    <span
      className={cn(
        "relative inline-flex w-full min-w-0 items-center rounded-lg border border-input bg-background not-dark:bg-clip-padding text-base text-foreground shadow-xs/5 ring-ring/24 transition-shadow before:pointer-events-none before:absolute before:inset-0 before:rounded-[calc(var(--radius-lg)-1px)] not-has-disabled:not-has-focus-visible:not-has-aria-invalid:before:shadow-[0_1px_--theme(--color-black/4%)] has-focus-visible:border-ring has-focus-visible:ring-[3px] has-disabled:opacity-64 has-[:disabled,:focus-visible,[aria-invalid]]:shadow-none sm:text-sm dark:bg-input/32 dark:not-has-disabled:not-has-focus-visible:not-has-aria-invalid:before:shadow-[0_-1px_--theme(--color-white/6%)]",
        containerClassName,
      )}
      data-size={size}
      data-slot="select-control"
    >
      <select
        className={cn(
          "h-9 w-full min-w-0 appearance-none rounded-[inherit] bg-transparent pr-8 pl-[calc(--spacing(3)-1px)] text-foreground outline-none sm:h-8",
          size === "sm" && "h-8 pl-[calc(--spacing(2.5)-1px)] sm:h-7",
          size === "lg" && "h-10 sm:h-9",
          className,
        )}
        data-slot="select"
        {...props}
      >
        {children}
      </select>
      <ChevronsUpDownIcon
        aria-hidden="true"
        className="pointer-events-none absolute right-2.5 size-4 shrink-0 text-muted-foreground opacity-80 sm:size-3.5"
      />
    </span>
  );
}

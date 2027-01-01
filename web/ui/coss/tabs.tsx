import { cva, type VariantProps } from "class-variance-authority";
import * as React from "react";
import { cn } from "./utils";

const tabsListVariants = cva(
  "relative z-0 flex w-fit max-w-full items-center gap-x-0.5 overflow-x-auto text-muted-foreground",
  {
    defaultVariants: {
      variant: "default",
    },
    variants: {
      variant: {
        default: "rounded-lg bg-muted p-0.5 text-muted-foreground/80",
        underline: "w-full gap-x-1 rounded-none border-border border-b bg-transparent p-0",
      },
    },
  },
);

export function TabsList({
  className,
  variant = "underline",
  ...props
}: React.ComponentProps<"div"> & VariantProps<typeof tabsListVariants>): React.ReactElement {
  return (
    <div
      className={cn(tabsListVariants({ variant }), className)}
      data-slot="tabs-list"
      data-variant={variant}
      role="tablist"
      {...props}
    />
  );
}

export function TabsTab({
  className,
  active = false,
  ...props
}: React.ComponentProps<"button"> & { active?: boolean }): React.ReactElement {
  return (
    <button
      aria-selected={active}
      className={cn(
        "relative inline-flex min-h-10 shrink-0 cursor-pointer items-center justify-center gap-1.5 whitespace-nowrap px-3 py-1.5 font-medium text-sm outline-none transition-colors focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-1 focus-visible:ring-offset-background disabled:pointer-events-none disabled:opacity-64",
        className,
      )}
      data-slot="tabs-tab"
      role="tab"
      type="button"
      {...props}
    />
  );
}

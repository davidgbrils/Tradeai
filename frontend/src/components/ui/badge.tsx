import * as React from "react";
import { cn } from "@/lib/utils";

export type BadgeVariant =
  | "default"
  | "teal"
  | "blue"
  | "emerald"
  | "amber"
  | "crimson"
  | "wood"
  | "outline";

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  variant?: BadgeVariant;
}

const BADGE_CLASSES: Record<BadgeVariant, string> = {
  default: "bg-[#172133] text-[#e5edf8] border-[#25334a]",
  teal: "bg-[#14b8a6]/15 text-[#5eead4] border-[#14b8a6]/35",
  blue: "bg-[#3b82f6]/15 text-[#93c5fd] border-[#3b82f6]/35",
  emerald: "bg-[#10b981]/15 text-[#6ee7b7] border-[#10b981]/35",
  amber: "bg-[#f59e0b]/15 text-[#fcd34d] border-[#f59e0b]/35",
  crimson: "bg-[#ef4444]/15 text-[#fca5a5] border-[#ef4444]/35",
  wood: "bg-[#8b6240]/20 text-[#e0c0a0] border-[#8b6240]/45",
  outline: "bg-transparent text-[#8fa1bb] border-[#25334a]",
};

export function Badge({
  className,
  variant = "default",
  ...props
}: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded border px-2 py-0.5 text-[11px] font-medium tracking-wide whitespace-nowrap",
        BADGE_CLASSES[variant],
        className
      )}
      {...props}
    />
  );
}

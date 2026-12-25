import * as React from "react";
import { cn } from "@/lib/utils";

export interface ProgressProps extends React.HTMLAttributes<HTMLDivElement> {
  value: number;
  max?: number;
  tone?: "teal" | "blue" | "emerald" | "amber" | "crimson";
}

const TONE_CLASSES: Record<NonNullable<ProgressProps["tone"]>, string> = {
  teal: "bg-[#14b8a6]",
  blue: "bg-[#3b82f6]",
  emerald: "bg-[#10b981]",
  amber: "bg-[#f59e0b]",
  crimson: "bg-[#ef4444]",
};

export function Progress({
  value,
  max = 100,
  tone = "teal",
  className,
  ...props
}: ProgressProps) {
  const safeMax = max > 0 ? max : 100;
  const pct = Math.max(0, Math.min(100, (value / safeMax) * 100));
  return (
    <div
      role="progressbar"
      aria-valuenow={Math.round(pct)}
      aria-valuemin={0}
      aria-valuemax={100}
      className={cn(
        "h-2 w-full overflow-hidden rounded-full border border-[#25334a] bg-[#0b111c]",
        className
      )}
      {...props}
    >
      <div
        className={cn("h-full transition-all duration-300", TONE_CLASSES[tone])}
        style={{ width: `${pct}%` }}
      />
    </div>
  );
}

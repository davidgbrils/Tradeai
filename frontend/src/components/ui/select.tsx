import * as React from "react";
import { ChevronDown } from "lucide-react";
import { cn } from "@/lib/utils";

export interface SelectProps
  extends React.SelectHTMLAttributes<HTMLSelectElement> {}

export const Select = React.forwardRef<HTMLSelectElement, SelectProps>(
  ({ className, children, ...props }, ref) => (
    <div className="relative w-full">
      <select
        ref={ref}
        className={cn(
          "flex h-9 w-full appearance-none rounded-md border border-[#25334a] bg-[#0b111c] px-3 py-1.5 pr-8 text-sm text-[#e5edf8]",
          "transition-colors focus-visible:outline-none focus-visible:border-[#14b8a6] focus-visible:ring-1 focus-visible:ring-[#14b8a6]",
          "disabled:cursor-not-allowed disabled:opacity-50",
          className
        )}
        {...props}
      >
        {children}
      </select>
      <ChevronDown
        className="pointer-events-none absolute right-2.5 top-1/2 h-4 w-4 -translate-y-1/2 text-[#8fa1bb]"
        aria-hidden="true"
      />
    </div>
  )
);
Select.displayName = "Select";

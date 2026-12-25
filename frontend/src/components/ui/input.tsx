import * as React from "react";
import { cn } from "@/lib/utils";

export interface InputProps
  extends React.InputHTMLAttributes<HTMLInputElement> {}

export const Input = React.forwardRef<HTMLInputElement, InputProps>(
  ({ className, type = "text", ...props }, ref) => (
    <input
      ref={ref}
      type={type}
      className={cn(
        "flex h-9 w-full rounded-md border border-[#25334a] bg-[#0b111c] px-3 py-1.5 text-sm text-[#e5edf8] placeholder:text-[#8fa1bb]/60",
        "transition-colors focus-visible:outline-none focus-visible:border-[#14b8a6] focus-visible:ring-1 focus-visible:ring-[#14b8a6]",
        "disabled:cursor-not-allowed disabled:opacity-50",
        className
      )}
      {...props}
    />
  )
);
Input.displayName = "Input";

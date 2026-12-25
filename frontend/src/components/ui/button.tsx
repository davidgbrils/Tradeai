import * as React from "react";
import { cn } from "@/lib/utils";

export type ButtonVariant =
  | "default"
  | "secondary"
  | "outline"
  | "ghost"
  | "danger"
  | "success";

export type ButtonSize = "sm" | "md" | "lg" | "icon";

export interface ButtonProps
  extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
}

const VARIANT_CLASSES: Record<ButtonVariant, string> = {
  default:
    "bg-[#14b8a6] text-[#071116] hover:bg-[#0ea596] border border-[#14b8a6]/40 font-semibold",
  secondary:
    "bg-[#172133] text-[#e5edf8] hover:bg-[#1e2c44] border border-[#25334a]",
  outline:
    "bg-transparent text-[#e5edf8] hover:bg-[#172133] border border-[#25334a]",
  ghost:
    "bg-transparent text-[#8fa1bb] hover:text-[#e5edf8] hover:bg-[#172133]/80 border border-transparent",
  danger:
    "bg-[#ef4444]/15 text-[#fca5a5] hover:bg-[#ef4444]/25 border border-[#ef4444]/40",
  success:
    "bg-[#10b981]/15 text-[#6ee7b7] hover:bg-[#10b981]/25 border border-[#10b981]/40",
};

const SIZE_CLASSES: Record<ButtonSize, string> = {
  sm: "h-8 px-3 text-xs rounded-md gap-1.5",
  md: "h-9 px-4 text-sm rounded-md gap-2",
  lg: "h-10 px-5 text-sm rounded-md gap-2",
  icon: "h-9 w-9 p-0 rounded-md",
};

export const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant = "default", size = "md", type = "button", ...props }, ref) => (
    <button
      ref={ref}
      type={type}
      className={cn(
        "inline-flex items-center justify-center whitespace-nowrap font-medium transition-colors",
        "disabled:pointer-events-none disabled:opacity-45",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14b8a6] focus-visible:ring-offset-2 focus-visible:ring-offset-[#0b111c]",
        VARIANT_CLASSES[variant],
        SIZE_CLASSES[size],
        className
      )}
      {...props}
    />
  )
);
Button.displayName = "Button";

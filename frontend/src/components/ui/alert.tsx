import * as React from "react";
import { AlertCircle, CheckCircle2, Info, TriangleAlert } from "lucide-react";
import { cn } from "@/lib/utils";

export type AlertVariant = "info" | "success" | "warning" | "danger";

export interface AlertProps extends React.HTMLAttributes<HTMLDivElement> {
  variant?: AlertVariant;
  title?: string;
}

const ALERT_STYLES: Record<
  AlertVariant,
  { container: string; icon: React.ComponentType<{ className?: string }> }
> = {
  info: {
    container: "border-[#3b82f6]/35 bg-[#3b82f6]/10 text-[#bfdbfe]",
    icon: Info,
  },
  success: {
    container: "border-[#10b981]/35 bg-[#10b981]/10 text-[#a7f3d0]",
    icon: CheckCircle2,
  },
  warning: {
    container: "border-[#f59e0b]/35 bg-[#f59e0b]/10 text-[#fde68a]",
    icon: TriangleAlert,
  },
  danger: {
    container: "border-[#ef4444]/40 bg-[#ef4444]/10 text-[#fecaca]",
    icon: AlertCircle,
  },
};

export function Alert({
  variant = "info",
  title,
  className,
  children,
  ...props
}: AlertProps) {
  const style = ALERT_STYLES[variant];
  const Icon = style.icon;
  return (
    <div
      role="alert"
      className={cn(
        "flex gap-3 rounded-md border px-3.5 py-3 text-xs",
        style.container,
        className
      )}
      {...props}
    >
      <Icon className="mt-0.5 h-4 w-4 shrink-0" aria-hidden="true" />
      <div className="min-w-0 flex-1 space-y-1">
        {title && <p className="font-semibold text-[#e5edf8]">{title}</p>}
        <div className="leading-relaxed">{children}</div>
      </div>
    </div>
  );
}

"use client";

import * as React from "react";
import Link from "next/link";
import { usePathname } from "next/navigation";
import {
  Activity,
  Bell,
  BookOpenText,
  Bot,
  BrainCircuit,
  Building2,
  CalendarClock,
  CandlestickChart,
  ChevronLeft,
  ChevronRight,
  ClipboardCheck,
  Cpu,
  Crosshair,
  FlaskConical,
  History,
  KanbanSquare,
  Layers,
  LayoutDashboard,
  LineChart,
  MessagesSquare,
  Newspaper,
  OctagonX,
  ScanSearch,
  SearchCode,
  Settings,
  ShieldAlert,
  SlidersHorizontal,
  Terminal,
  Wallet,
  Workflow,
} from "lucide-react";
import { NAV_GROUPS, type NavIconName, type NavItem } from "@/lib/nav";
import { cn } from "@/lib/utils";
import { useSystemStore } from "@/store/systemStore";
import { Sheet, SheetBody, SheetHeader, SheetTitle } from "@/components/ui/sheet";

const ICON_MAP: Record<NavIconName, React.ComponentType<{ className?: string }>> = {
  LayoutDashboard,
  CandlestickChart,
  ScanSearch,
  Crosshair,
  Building2,
  Terminal,
  Bot,
  SearchCode,
  MessagesSquare,
  KanbanSquare,
  Workflow,
  FlaskConical,
  History,
  SlidersHorizontal,
  BrainCircuit,
  CalendarClock,
  Newspaper,
  ShieldAlert,
  Wallet,
  Layers,
  BookOpenText,
  LineChart,
  OctagonX,
  Cpu,
  Activity,
  ClipboardCheck,
  Bell,
  Settings,
};

function isRouteActive(pathname: string, href: string): boolean {
  if (href === "/") return pathname === "/";
  return pathname === href || pathname.startsWith(`${href}/`);
}

function BrandMark({ collapsed }: { collapsed: boolean }) {
  return (
    <Link
      href="/"
      className={cn(
        "flex items-center gap-2.5 overflow-hidden px-3 py-3 text-[#e5edf8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14b8a6]",
        collapsed && "justify-center px-0"
      )}
      aria-label="NEXUS AI Quantitative Trading Terminal"
    >
      <span className="flex h-7 w-7 shrink-0 items-center justify-center rounded border border-[#14b8a6]/45 bg-[#14b8a6]/15 font-mono-num text-xs font-bold text-[#5eead4]">
        NX
      </span>
      {!collapsed && (
        <div className="min-w-0 leading-tight">
          <div className="truncate text-sm font-semibold tracking-wide text-[#e5edf8]">
            NEXUS
          </div>
          <div className="truncate text-[10px] uppercase tracking-widest text-[#8fa1bb]">
            Quant Terminal
          </div>
        </div>
      )}
    </Link>
  );
}

function NavLinkItem({
  item,
  active,
  collapsed,
  onNavigate,
}: {
  item: NavItem;
  active: boolean;
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const Icon = ICON_MAP[item.icon];
  return (
    <Link
      href={item.href}
      onClick={onNavigate}
      aria-current={active ? "page" : undefined}
      title={collapsed ? item.label : item.description}
      className={cn(
        "group flex items-center gap-2.5 rounded-md border px-2.5 py-1.5 text-xs font-medium transition-colors",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#14b8a6]",
        collapsed && "justify-center px-0 py-2",
        active
          ? item.danger
            ? "border-[#ef4444]/45 bg-[#ef4444]/15 text-[#fecaca]"
            : "border-[#14b8a6]/35 bg-[#172133] text-[#e5edf8]"
          : item.danger
            ? "border-transparent text-[#fca5a5]/90 hover:border-[#ef4444]/30 hover:bg-[#ef4444]/10 hover:text-[#fecaca]"
            : "border-transparent text-[#8fa1bb] hover:bg-[#172133]/70 hover:text-[#e5edf8]"
      )}
    >
      <Icon
        className={cn(
          "h-4 w-4 shrink-0",
          active
            ? item.danger
              ? "text-[#ef4444]"
              : "text-[#14b8a6]"
            : item.danger
              ? "text-[#ef4444]/80"
              : "text-[#8fa1bb] group-hover:text-[#e5edf8]"
        )}
        aria-hidden="true"
      />
      {!collapsed && <span className="truncate">{item.label}</span>}
    </Link>
  );
}

function SidebarNavContent({
  collapsed,
  onNavigate,
}: {
  collapsed: boolean;
  onNavigate?: () => void;
}) {
  const pathname = usePathname() || "/";
  return (
    <nav aria-label="Primary navigation" className="space-y-4 px-2 py-3">
      {NAV_GROUPS.map((group) => (
        <div key={group.id} className="space-y-1">
          {!collapsed ? (
            <div className="px-2.5 pb-0.5 text-[10px] font-semibold uppercase tracking-widest text-[#8fa1bb]/75">
              {group.label}
            </div>
          ) : (
            <div className="mx-2 border-t border-[#25334a]/70 pb-1" aria-hidden="true" />
          )}
          {group.items.map((item) => (
            <NavLinkItem
              key={item.id}
              item={item}
              active={isRouteActive(pathname, item.href)}
              collapsed={collapsed}
              onNavigate={onNavigate}
            />
          ))}
        </div>
      ))}
    </nav>
  );
}

export function Sidebar() {
  const collapsed = useSystemStore((s) => s.sidebarCollapsed);
  const toggleCollapsed = useSystemStore((s) => s.toggleSidebarCollapsed);
  const mobileOpen = useSystemStore((s) => s.mobileSidebarOpen);
  const setMobileOpen = useSystemStore((s) => s.setMobileSidebarOpen);

  return (
    <>
      {/* Desktop collapsible sidebar */}
      <aside
        className={cn(
          "hidden shrink-0 flex-col border-r border-[#25334a] bg-[#0e1522] transition-[width] duration-200 md:flex",
          collapsed ? "w-16" : "w-60"
        )}
      >
        <div className="flex h-14 items-center justify-between border-b border-[#25334a]">
          <BrandMark collapsed={collapsed} />
          {!collapsed && (
            <button
              type="button"
              onClick={toggleCollapsed}
              aria-label="Collapse sidebar"
              className="mr-2 rounded p-1 text-[#8fa1bb] transition-colors hover:bg-[#172133] hover:text-[#e5edf8]"
            >
              <ChevronLeft className="h-4 w-4" />
            </button>
          )}
        </div>
        <div className="flex-1 overflow-y-auto">
          <SidebarNavContent collapsed={collapsed} />
        </div>
        <div className="border-t border-[#25334a] p-2">
          {collapsed ? (
            <button
              type="button"
              onClick={toggleCollapsed}
              aria-label="Expand sidebar"
              className="flex w-full items-center justify-center rounded-md p-2 text-[#8fa1bb] transition-colors hover:bg-[#172133] hover:text-[#e5edf8]"
            >
              <ChevronRight className="h-4 w-4" />
            </button>
          ) : (
            <div className="flex items-center justify-between px-2 py-1 text-[10px] text-[#8fa1bb]">
              <span>All 28 Modules</span>
              <span className="font-mono-num text-[#8fa1bb]/80">v0.1.0</span>
            </div>
          )}
        </div>
      </aside>

      {/* Mobile slide-over drawer */}
      <Sheet open={mobileOpen} onOpenChange={setMobileOpen} side="left">
        <SheetHeader onClose={() => setMobileOpen(false)}>
          <SheetTitle>NEXUS Quant Terminal</SheetTitle>
        </SheetHeader>
        <SheetBody className="p-0">
          <SidebarNavContent
            collapsed={false}
            onNavigate={() => setMobileOpen(false)}
          />
        </SheetBody>
      </Sheet>
    </>
  );
}

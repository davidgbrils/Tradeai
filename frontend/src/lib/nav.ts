export type NavIconName =
  | "LayoutDashboard"
  | "CandlestickChart"
  | "ScanSearch"
  | "Crosshair"
  | "Building2"
  | "Terminal"
  | "Bot"
  | "SearchCode"
  | "MessagesSquare"
  | "KanbanSquare"
  | "Workflow"
  | "FlaskConical"
  | "History"
  | "SlidersHorizontal"
  | "BrainCircuit"
  | "CalendarClock"
  | "Newspaper"
  | "ShieldAlert"
  | "Wallet"
  | "Layers"
  | "BookOpenText"
  | "LineChart"
  | "OctagonX"
  | "Cpu"
  | "Activity"
  | "ClipboardCheck"
  | "Bell"
  | "Settings";

export interface NavItem {
  id: string;
  label: string;
  href: string;
  icon: NavIconName;
  description: string;
  badge?: string;
  danger?: boolean;
}

export interface NavGroup {
  id: string;
  label: string;
  items: NavItem[];
}

/**
 * Full navigation manifest covering all 28 NEXUS pages across 5 operational groups.
 */
export const NAV_GROUPS: NavGroup[] = [
  {
    id: "terminal",
    label: "Terminal",
    items: [
      {
        id: "overview",
        label: "Overview",
        href: "/",
        icon: "LayoutDashboard",
        description: "Account summary, active status, risk budget, and system telemetry",
      },
      {
        id: "trading-terminal",
        label: "Trading Terminal",
        href: "/terminal",
        icon: "CandlestickChart",
        description: "Multi-timeframe charts, overlays, proposals, and order tickets",
      },
      {
        id: "market-scanner",
        label: "Market Scanner",
        href: "/scanner/market",
        icon: "ScanSearch",
        description: "Cross-symbol volatility, spread, momentum, and regime scanner",
      },
      {
        id: "ict-smc-scanner",
        label: "ICT/SMC Scanner",
        href: "/scanner/ict-smc",
        icon: "Crosshair",
        description: "Order blocks, fair value gaps, liquidity sweeps, and BOS/CHoCH detection",
      },
    ],
  },
  {
    id: "virtual-hq",
    label: "Virtual HQ & AI",
    items: [
      {
        id: "virtual-office",
        label: "Virtual Office",
        href: "/office",
        icon: "Building2",
        description: "Live PixiJS command floor visualizing ATLAS and 30 runtime agents",
      },
      {
        id: "ai-command",
        label: "AI Command",
        href: "/command",
        icon: "Terminal",
        description: "Direct operator console for ATLAS orchestration and structured queries",
      },
      {
        id: "agent-studio",
        label: "Agent Studio",
        href: "/agents/studio",
        icon: "Bot",
        description: "Configure agent roles, model assignments, prompts, and run limits",
      },
      {
        id: "agent-inspector",
        label: "Agent Inspector",
        href: "/agents/inspector",
        icon: "SearchCode",
        description: "Inspect agent runs, latency, token usage, inputs, and outputs",
      },
      {
        id: "agent-comms",
        label: "Agent Comms",
        href: "/agents/comms",
        icon: "MessagesSquare",
        description: "Real-time inter-agent message log and correlation traces",
      },
      {
        id: "task-board",
        label: "Task Board",
        href: "/agents/tasks",
        icon: "KanbanSquare",
        description: "Queued, running, blocked, and completed multi-agent tasks",
      },
      {
        id: "workflow-editor",
        label: "Workflow Editor",
        href: "/workflows",
        icon: "Workflow",
        description: "React Flow graph editor for validated LangGraph agent pipelines",
      },
    ],
  },
  {
    id: "quant-labs",
    label: "Quant & Labs",
    items: [
      {
        id: "strategy-lab",
        label: "Strategy Lab",
        href: "/strategies",
        icon: "FlaskConical",
        description: "Strategy registry, versioning, parameters, and validation status",
      },
      {
        id: "backtesting-lab",
        label: "Backtesting Lab",
        href: "/backtesting",
        icon: "History",
        description: "Zero-lookahead event-driven simulation with spreads and slippage",
      },
      {
        id: "optimization-lab",
        label: "Optimization Lab",
        href: "/optimization",
        icon: "SlidersHorizontal",
        description: "Walk-forward optimization, sensitivity heatmaps, and Monte Carlo",
      },
      {
        id: "ml-lab",
        label: "ML Lab",
        href: "/ml",
        icon: "BrainCircuit",
        description: "Model training, registry, feature importances, and drift reports",
      },
      {
        id: "economic-calendar",
        label: "Economic Calendar",
        href: "/calendar",
        icon: "CalendarClock",
        description: "Scheduled macro releases and news blackout windows",
      },
      {
        id: "market-intelligence",
        label: "Market Intelligence",
        href: "/intelligence",
        icon: "Newspaper",
        description: "Session analysis, macro context, and sentiment syntheses",
      },
    ],
  },
  {
    id: "risk-ops",
    label: "Risk & Ops",
    items: [
      {
        id: "risk-management",
        label: "Risk Management",
        href: "/risk",
        icon: "ShieldAlert",
        description: "AEGIS risk gates, drawdown limits, daily caps, and veto audit log",
      },
      {
        id: "account-manager",
        label: "Account Manager",
        href: "/accounts",
        icon: "Wallet",
        description: "Mode isolation for BACKTEST, DEMO, and locked CENT/STANDARD accounts",
      },
      {
        id: "position-manager",
        label: "Position Manager",
        href: "/positions",
        icon: "Layers",
        description: "Open positions, SL/TP protection verification, and live deals",
      },
      {
        id: "trading-journal",
        label: "Trading Journal",
        href: "/journal",
        icon: "BookOpenText",
        description: "Annotated trades, evidence snapshots, and post-trade reviews",
      },
      {
        id: "performance-analytics",
        label: "Performance Analytics",
        href: "/analytics",
        icon: "LineChart",
        description: "Equity curve, drawdown, expectancy, Sharpe, and regime breakdown",
      },
      {
        id: "emergency-control",
        label: "Emergency Control",
        href: "/emergency",
        icon: "OctagonX",
        description: "Global trading pause, kill switch, and safe flatten controls",
        danger: true,
      },
    ],
  },
  {
    id: "system",
    label: "System",
    items: [
      {
        id: "llm-provider-center",
        label: "LLM Provider Center",
        href: "/llm",
        icon: "Cpu",
        description: "NineRouter endpoint configuration, model routing, and usage logs",
      },
      {
        id: "system-health",
        label: "System Health",
        href: "/health",
        icon: "Activity",
        description: "Backend, SQLite, DuckDB, MT5 bridge, WS bus, and scheduler status",
      },
      {
        id: "qa-audit",
        label: "QA & Audit",
        href: "/qa",
        icon: "ClipboardCheck",
        description: "Automated QA checks, immutable audit trail, and integrity reports",
      },
      {
        id: "notifications",
        label: "Notifications",
        href: "/notifications",
        icon: "Bell",
        description: "System alerts, risk vetoes, protection events, and escalations",
      },
      {
        id: "settings",
        label: "Settings",
        href: "/settings",
        icon: "Settings",
        description: "API connection, appearance, performance toggles, and backup tools",
      },
    ],
  },
];

export const ALL_NAV_ITEMS: NavItem[] = NAV_GROUPS.flatMap((group) => group.items);

export function findNavItemByPath(pathname: string): NavItem | undefined {
  if (pathname === "/") {
    return ALL_NAV_ITEMS.find((item) => item.href === "/");
  }
  const exact = ALL_NAV_ITEMS.find((item) => item.href === pathname);
  if (exact) return exact;
  // Longest non-root prefix match for nested routes
  return ALL_NAV_ITEMS.filter(
    (item) => item.href !== "/" && pathname.startsWith(`${item.href}/`)
  ).sort((a, b) => b.href.length - a.href.length)[0];
}

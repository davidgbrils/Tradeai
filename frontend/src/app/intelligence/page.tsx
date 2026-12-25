"use client";

import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import {
  Activity,
  BarChart3,
  Clock,
  Globe,
  Newspaper,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiRequest } from "@/lib/api";
import { cn, formatUTC } from "@/lib/utils";
import { Alert } from "@/components/ui/alert";
import { Badge, type BadgeVariant } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { EmptyState } from "@/components/ui/empty-state";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";

interface CalendarFreshness {
  data_fresh: boolean;
  last_updated_utc: string | null;
  checked_at_utc?: string;
  age_hours: number | null;
  max_age_hours?: number;
  event_count: number;
  reason: string;
}

interface SessionContext {
  timestamp_utc: string;
  session: {
    name: string;
    is_active: boolean;
    open_utc: string;
    close_utc: string;
    minutes_to_next_change: number | null;
    liquidity_regime: string;
  };
  market_open: boolean;
  is_weekend: boolean;
  holiday_name: string | null;
  active_kill_zones: string[];
  silver_bullet_window: string | null;
  ny_time_iso: string;
  london_time_iso: string;
  tokyo_time_iso: string;
  ny_is_dst: boolean;
  london_is_dst: boolean;
}

interface MacroSummaryPayload {
  currency: string;
  rate_bias: "HAWKISH" | "DOVISH" | "NEUTRAL" | "UNKNOWN";
  inflation_signal: "HEATING" | "COOLING" | "IN_LINE" | "UNKNOWN";
  growth_employment_signal: "STRENGTHENING" | "WEAKENING" | "MIXED" | "UNKNOWN";
  central_bank_stance: string;
  macro_summary: string;
  key_drivers: string[];
  evidence_event_ids: string[];
  data_limitations: string[];
}

interface FundamentalResult {
  agent_id: string;
  symbol: string;
  currencies: string[];
  status: "OK" | "DEGRADED" | "INSUFFICIENT_DATA";
  degraded: boolean;
  used_llm: boolean;
  model_id: string | null;
  prompt_version: string;
  events_analyzed: number;
  source_summary: Record<string, number>;
  has_synthetic_data: boolean;
  injection_detected: boolean;
  injection_patterns: string[];
  deterministic_metrics: {
    total_events?: number;
    high_impact_count?: number;
    medium_impact_count?: number;
    low_impact_count?: number;
    released_count?: number;
    upcoming_count?: number;
    by_currency?: Record<string, number>;
    by_topic?: Record<string, number>;
  };
  summary: MacroSummaryPayload | null;
  error_code: string | null;
  error_message: string | null;
  generated_at_utc: string;
}

interface SentimentPayload {
  symbol: string;
  sentiment_label: "BULLISH" | "BEARISH" | "NEUTRAL" | "MIXED" | "UNCERTAIN";
  risk_regime: "RISK_ON" | "RISK_OFF" | "NEUTRAL" | "UNKNOWN";
  sentiment_score: number;
  headline_count: number;
  rationale: string;
  key_themes: string[];
  evidence_headline_ids: string[];
  data_limitations: string[];
}

interface SentimentResult {
  agent_id: string;
  symbol: string;
  status: "OK" | "DEGRADED" | "INSUFFICIENT_DATA";
  degraded: boolean;
  used_llm: boolean;
  model_id: string | null;
  prompt_version: string;
  headlines_analyzed: number;
  quarantined_headlines: number;
  injection_detected: boolean;
  injection_patterns: string[];
  flagged_headline_ids: string[];
  assessment: SentimentPayload | null;
  error_code: string | null;
  error_message: string | null;
  generated_at_utc: string;
}

interface MarketIntelligenceResponse {
  symbol: string;
  generated_at_utc: string;
  data_warning?: string;
  calendar_freshness?: CalendarFreshness;
  session?: SessionContext;
  fundamental?: FundamentalResult;
  sentiment?: SentimentResult;
}

const SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "XAUUSD"] as const;

function statusVariant(status?: string): BadgeVariant {
  if (status === "OK") return "emerald";
  if (status === "DEGRADED") return "amber";
  return "outline";
}

function sentimentLabelVariant(label?: string): BadgeVariant {
  if (label === "BULLISH") return "emerald";
  if (label === "BEARISH") return "crimson";
  if (label === "MIXED" || label === "UNCERTAIN") return "amber";
  return "blue";
}

export default function IntelligencePage() {
  const [symbol, setSymbol] = React.useState<string>("EURUSD");

  const intelQuery = useQuery({
    queryKey: ["market", "intelligence", symbol],
    queryFn: () =>
      apiRequest<MarketIntelligenceResponse>("/market/intelligence", {
        query: { symbol },
      }),
    refetchInterval: 60_000,
  });

  const data = intelQuery.data;
  const macro = data?.fundamental;
  const sentiment = data?.sentiment;
  const session = data?.session;
  const freshness = data?.calendar_freshness;

  const anyDegraded =
    (macro && macro.status !== "OK") || (sentiment && sentiment.status !== "OK");

  const topicChartData = React.useMemo(() => {
    const byTopic = macro?.deterministic_metrics?.by_topic ?? {};
    return Object.entries(byTopic).map(([topic, count]) => ({
      topic: topic.replace(/_/g, " "),
      count,
    }));
  }, [macro]);

  const currencyChartData = React.useMemo(() => {
    const byCcy = macro?.deterministic_metrics?.by_currency ?? {};
    return Object.entries(byCcy).map(([currency, count]) => ({
      currency,
      count,
    }));
  }, [macro]);

  return (
    <div className="space-y-5 p-4 sm:p-6">
      {/* Header */}
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <Newspaper className="h-5 w-5 text-[#14b8a6]" />
            <h1 className="text-xl font-semibold tracking-tight text-[#e5edf8]">
              Market Intelligence
            </h1>
            {macro?.has_synthetic_data && (
              <Badge variant="amber">SYNTHETIC_SEED_DATA</Badge>
            )}
            {anyDegraded && <Badge variant="amber">DEGRADED</Badge>}
          </div>
          <p className="mt-1 text-xs text-[#8fa1bb]">
            Event-driven macroeconomic synthesis (A04 MACRO) & news sentiment classification (A05 PULSE). Never fabricates scores when feeds are offline.
          </p>
        </div>

        <div className="flex items-center gap-2">
          <div className="w-32">
            <Select
              value={symbol}
              onChange={(e) => setSymbol(e.target.value)}
              aria-label="Select symbol"
            >
              {SYMBOLS.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </Select>
          </div>
          <Button
            variant="outline"
            size="sm"
            onClick={() => void intelQuery.refetch()}
            disabled={intelQuery.isFetching}
          >
            <RefreshCw
              className={cn("h-3.5 w-3.5", intelQuery.isFetching && "animate-spin")}
            />
            Refresh
          </Button>
        </div>
      </div>

      {intelQuery.isLoading ? (
        <div className="space-y-4">
          <Skeleton className="h-16 w-full" />
          <div className="grid gap-4 lg:grid-cols-2">
            <Skeleton className="h-72 w-full" />
            <Skeleton className="h-72 w-full" />
          </div>
        </div>
      ) : intelQuery.isError || !data ? (
        <Alert variant="danger" title="Market Intelligence Unavailable">
          {intelQuery.error instanceof Error
            ? intelQuery.error.message
            : "Could not contact /api/v1/market/intelligence."}
        </Alert>
      ) : (
        <>
          {/* Honest Degraded & Synthetic Warnings */}
          {anyDegraded && (
            <Alert
              variant="warning"
              title="Degraded Intelligence State — External Feeds or NineRouter LLM Unavailable"
            >
              One or more intelligence engines returned{" "}
              <span className="font-mono font-semibold">DEGRADED</span>. NEXUS
              refuses to invent fake sentiment scores, confidence percentages, or
              policy prose when upstream headlines or the NineRouter LLM gateway
              are unreachable. Deterministic calendar event counts remain factual
              below.
            </Alert>
          )}

          {data.data_warning && (
            <Alert variant="info" title="Data Provenance Notice">
              {data.data_warning}
            </Alert>
          )}

          {/* Session & Freshness Strip */}
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
            <Card>
              <CardContent className="p-4">
                <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
                  <span>Active Session</span>
                  <Globe className="h-3.5 w-3.5 text-[#14b8a6]" />
                </div>
                <div className="mt-1.5 flex items-center gap-2">
                  <span className="font-mono-num text-lg font-semibold text-[#e5edf8]">
                    {session?.session.name ?? "—"}
                  </span>
                  {session && (
                    <Badge variant={session.market_open ? "emerald" : "outline"}>
                      {session.market_open ? "OPEN" : "CLOSED"}
                    </Badge>
                  )}
                </div>
                <p className="font-mono-num mt-0.5 text-[11px] text-[#8fa1bb]">
                  Liquidity: {session?.session.liquidity_regime ?? "—"}
                  {session?.holiday_name ? ` · Holiday: ${session.holiday_name}` : ""}
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="p-4">
                <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
                  <span>Kill Zones / Silver Bullet</span>
                  <Clock className="h-3.5 w-3.5 text-[#3b82f6]" />
                </div>
                <div className="mt-1.5 flex flex-wrap gap-1">
                  {session?.active_kill_zones &&
                  session.active_kill_zones.length > 0 ? (
                    session.active_kill_zones.map((kz) => (
                      <Badge key={kz} variant="teal">
                        {kz}
                      </Badge>
                    ))
                  ) : (
                    <span className="text-sm font-medium text-[#8fa1bb]">
                      None active
                    </span>
                  )}
                </div>
                <p className="mt-1 text-[11px] text-[#8fa1bb]">
                  Silver Bullet:{" "}
                  <span className="font-mono text-[#e5edf8]">
                    {session?.silver_bullet_window ?? "None"}
                  </span>
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="p-4">
                <div className="flex items-center justify-between text-[11px] uppercase tracking-wider text-[#8fa1bb]">
                  <span>Calendar Freshness</span>
                  <Activity className="h-3.5 w-3.5 text-[#f59e0b]" />
                </div>
                <div className="mt-1.5 flex items-center gap-2">
                  <Badge variant={freshness?.data_fresh ? "emerald" : "crimson"}>
                    {freshness?.data_fresh ? "FRESH" : "STALE / MISSING"}
                  </Badge>
                  <span className="font-mono-num text-xs text-[#e5edf8]">
                    {freshness?.event_count ?? 0} events
                  </span>
                </div>
                <p className="mt-1 text-[11px] text-[#8fa1bb]">
                  Age:{" "}
                  <span className="font-mono-num text-[#e5edf8]">
                    {freshness?.age_hours != null
                      ? `${freshness.age_hours.toFixed(2)}h`
                      : "—"}
                  </span>{" "}
                  · {freshness?.reason ?? "—"}
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardContent className="p-4">
                <div className="text-[11px] uppercase tracking-wider text-[#8fa1bb]">
                  Generated (UTC)
                </div>
                <div className="font-mono-num mt-1.5 text-sm font-semibold text-[#e5edf8]">
                  {formatUTC(data.generated_at_utc)}
                </div>
                <p className="font-mono-num mt-1 text-[10px] text-[#8fa1bb]">
                  NY DST: {session?.ny_is_dst ? "ON" : "OFF"} · LDN DST:{" "}
                  {session?.london_is_dst ? "ON" : "OFF"}
                </p>
              </CardContent>
            </Card>
          </div>

          {/* Two main agent panels */}
          <div className="grid gap-4 lg:grid-cols-2">
            {/* A04 MACRO */}
            <Card className="flex flex-col">
              <CardHeader className="gap-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <CardTitle className="flex items-center gap-2">
                      <span>A04 MACRO — Fundamental Summary</span>
                      <Badge variant="outline" className="font-mono">
                        {symbol}
                      </Badge>
                    </CardTitle>
                    <CardDescription>
                      Central bank stance, rates, inflation & event breakdown
                    </CardDescription>
                  </div>
                  <Badge variant={statusVariant(macro?.status)}>
                    {macro?.status ?? "UNKNOWN"}
                  </Badge>
                </div>

                <div className="flex flex-wrap gap-1.5 text-[11px]">
                  <Badge variant="outline" className="font-mono-num">
                    Events Analyzed: {macro?.events_analyzed ?? 0}
                  </Badge>
                  <Badge variant={macro?.used_llm ? "teal" : "outline"}>
                    LLM: {macro?.used_llm ? macro.model_id ?? "USED" : "NOT USED"}
                  </Badge>
                  {macro?.has_synthetic_data && (
                    <Badge variant="amber">SYNTHETIC_EVENTS</Badge>
                  )}
                  {macro?.injection_detected ? (
                    <Badge variant="crimson">
                      <ShieldAlert className="h-3 w-3" />
                      INJECTION QUARANTINED
                    </Badge>
                  ) : (
                    <Badge variant="emerald">
                      <ShieldCheck className="h-3 w-3" />
                      PROMPT GUARD OK
                    </Badge>
                  )}
                </div>
              </CardHeader>

              <CardContent className="flex-1 space-y-4">
                {macro?.summary ? (
                  <div className="space-y-3">
                    <div className="grid grid-cols-3 gap-2">
                      <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-2.5">
                        <div className="text-[10px] uppercase text-[#8fa1bb]">
                          Rate Bias
                        </div>
                        <div className="mt-1 text-xs font-semibold text-[#e5edf8]">
                          {macro.summary.rate_bias}
                        </div>
                      </div>
                      <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-2.5">
                        <div className="text-[10px] uppercase text-[#8fa1bb]">
                          Inflation
                        </div>
                        <div className="mt-1 text-xs font-semibold text-[#e5edf8]">
                          {macro.summary.inflation_signal}
                        </div>
                      </div>
                      <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-2.5">
                        <div className="text-[10px] uppercase text-[#8fa1bb]">
                          Growth / Jobs
                        </div>
                        <div className="mt-1 text-xs font-semibold text-[#e5edf8]">
                          {macro.summary.growth_employment_signal}
                        </div>
                      </div>
                    </div>

                    <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3">
                      <div className="text-[11px] font-semibold text-[#5eead4]">
                        Macro Synthesis
                      </div>
                      <p className="mt-1 text-xs leading-relaxed text-[#e5edf8]">
                        {macro.summary.macro_summary}
                      </p>
                      {macro.summary.central_bank_stance && (
                        <p className="mt-2 text-[11px] text-[#8fa1bb]">
                          CB Stance: {macro.summary.central_bank_stance}
                        </p>
                      )}
                    </div>

                    {macro.summary.key_drivers.length > 0 && (
                      <div>
                        <h4 className="mb-1 text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                          Key Drivers
                        </h4>
                        <ul className="space-y-1 text-xs text-[#e5edf8]">
                          {macro.summary.key_drivers.map((d, i) => (
                            <li key={i} className="flex items-start gap-2">
                              <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-[#14b8a6]" />
                              <span>{d}</span>
                            </li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {macro.summary.data_limitations.length > 0 && (
                      <Alert variant="warning">
                        <ul className="list-disc space-y-0.5 pl-4">
                          {macro.summary.data_limitations.map((lim, i) => (
                            <li key={i}>{lim}</li>
                          ))}
                        </ul>
                      </Alert>
                    )}
                  </div>
                ) : (
                  <Alert
                    variant="warning"
                    title={`LLM Macro Narrative Unavailable (${macro?.error_code ?? "DEGRADED"})`}
                  >
                    {macro?.error_message ??
                      "NineRouter LLM gateway did not return a structured macro summary. No narrative bias has been fabricated."}
                  </Alert>
                )}

                {/* Deterministic factual event metrics */}
                <div className="space-y-3 border-t border-[#25334a]/80 pt-3">
                  <div className="flex items-center gap-1.5">
                    <BarChart3 className="h-3.5 w-3.5 text-[#3b82f6]" />
                    <h4 className="text-[11px] font-semibold uppercase tracking-wider text-[#8fa1bb]">
                      Factual Calendar Counts (Deterministic)
                    </h4>
                  </div>

                  <div className="grid grid-cols-3 gap-2 sm:grid-cols-6">
                    {[
                      {
                        label: "Total",
                        value: macro?.deterministic_metrics?.total_events ?? 0,
                        cls: "text-[#e5edf8]",
                      },
                      {
                        label: "High",
                        value:
                          macro?.deterministic_metrics?.high_impact_count ?? 0,
                        cls: "text-[#ef4444]",
                      },
                      {
                        label: "Medium",
                        value:
                          macro?.deterministic_metrics?.medium_impact_count ?? 0,
                        cls: "text-[#f59e0b]",
                      },
                      {
                        label: "Low",
                        value:
                          macro?.deterministic_metrics?.low_impact_count ?? 0,
                        cls: "text-[#3b82f6]",
                      },
                      {
                        label: "Released",
                        value: macro?.deterministic_metrics?.released_count ?? 0,
                        cls: "text-[#10b981]",
                      },
                      {
                        label: "Upcoming",
                        value: macro?.deterministic_metrics?.upcoming_count ?? 0,
                        cls: "text-[#14b8a6]",
                      },
                    ].map((stat) => (
                      <div
                        key={stat.label}
                        className="rounded border border-[#25334a] bg-[#0e1522] px-2 py-1.5 text-center"
                      >
                        <div className="text-[10px] uppercase text-[#8fa1bb]">
                          {stat.label}
                        </div>
                        <div
                          className={cn(
                            "font-mono-num text-sm font-semibold",
                            stat.cls
                          )}
                        >
                          {stat.value}
                        </div>
                      </div>
                    ))}
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2">
                    {topicChartData.length > 0 && (
                      <div className="h-44 rounded-md border border-[#25334a] bg-[#0e1522] p-2">
                        <div className="mb-1 px-1 text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                          Events by Macro Topic
                        </div>
                        <ResponsiveContainer width="100%" height="86%">
                          <BarChart
                            data={topicChartData}
                            margin={{ top: 4, right: 8, bottom: 10, left: -18 }}
                          >
                            <CartesianGrid
                              stroke="#25334a"
                              strokeDasharray="3 3"
                              vertical={false}
                            />
                            <XAxis
                              dataKey="topic"
                              tick={{ fill: "#8fa1bb", fontSize: 10 }}
                              axisLine={{ stroke: "#25334a" }}
                              tickLine={false}
                            />
                            <YAxis
                              allowDecimals={false}
                              tick={{ fill: "#8fa1bb", fontSize: 10 }}
                              axisLine={false}
                              tickLine={false}
                            />
                            <Tooltip
                              contentStyle={{
                                backgroundColor: "#111827",
                                border: "1px solid #25334a",
                                fontSize: 12,
                                color: "#e5edf8",
                              }}
                            />
                            <Bar
                              dataKey="count"
                              fill="#14b8a6"
                              radius={[3, 3, 0, 0]}
                            />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    )}

                    {currencyChartData.length > 0 && (
                      <div className="h-44 rounded-md border border-[#25334a] bg-[#0e1522] p-2">
                        <div className="mb-1 px-1 text-[10px] uppercase tracking-wider text-[#8fa1bb]">
                          Events by Currency
                        </div>
                        <ResponsiveContainer width="100%" height="86%">
                          <BarChart
                            data={currencyChartData}
                            margin={{ top: 4, right: 8, bottom: 10, left: -18 }}
                          >
                            <CartesianGrid
                              stroke="#25334a"
                              strokeDasharray="3 3"
                              vertical={false}
                            />
                            <XAxis
                              dataKey="currency"
                              tick={{ fill: "#8fa1bb", fontSize: 10 }}
                              axisLine={{ stroke: "#25334a" }}
                              tickLine={false}
                            />
                            <YAxis
                              allowDecimals={false}
                              tick={{ fill: "#8fa1bb", fontSize: 10 }}
                              axisLine={false}
                              tickLine={false}
                            />
                            <Tooltip
                              contentStyle={{
                                backgroundColor: "#111827",
                                border: "1px solid #25334a",
                                fontSize: 12,
                                color: "#e5edf8",
                              }}
                            />
                            <Bar
                              dataKey="count"
                              fill="#3b82f6"
                              radius={[3, 3, 0, 0]}
                            />
                          </BarChart>
                        </ResponsiveContainer>
                      </div>
                    )}
                  </div>
                </div>
              </CardContent>
            </Card>

            {/* A05 PULSE */}
            <Card className="flex flex-col">
              <CardHeader className="gap-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div>
                    <CardTitle className="flex items-center gap-2">
                      <span>A05 PULSE — News Sentiment</span>
                      <Badge variant="outline" className="font-mono">
                        {symbol}
                      </Badge>
                    </CardTitle>
                    <CardDescription>
                      Prompt-guarded headline classification & risk-regime gauge
                    </CardDescription>
                  </div>
                  <Badge variant={statusVariant(sentiment?.status)}>
                    {sentiment?.status ?? "UNKNOWN"}
                  </Badge>
                </div>

                <div className="flex flex-wrap gap-1.5 text-[11px]">
                  <Badge variant="outline" className="font-mono-num">
                    Headlines Analyzed: {sentiment?.headlines_analyzed ?? 0}
                  </Badge>
                  <Badge variant="outline" className="font-mono-num">
                    Quarantined: {sentiment?.quarantined_headlines ?? 0}
                  </Badge>
                  <Badge variant={sentiment?.used_llm ? "teal" : "outline"}>
                    LLM:{" "}
                    {sentiment?.used_llm
                      ? sentiment.model_id ?? "USED"
                      : "NOT USED"}
                  </Badge>
                  {sentiment?.injection_detected ? (
                    <Badge variant="crimson">
                      <ShieldAlert className="h-3 w-3" />
                      INJECTION DETECTED
                    </Badge>
                  ) : (
                    <Badge variant="emerald">
                      <ShieldCheck className="h-3 w-3" />
                      PROMPT GUARD OK
                    </Badge>
                  )}
                </div>
              </CardHeader>

              <CardContent className="flex-1 space-y-4">
                {sentiment?.assessment ? (
                  <div className="space-y-4">
                    <div className="grid grid-cols-3 gap-2.5">
                      <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3">
                        <div className="text-[10px] uppercase text-[#8fa1bb]">
                          Sentiment Label
                        </div>
                        <div className="mt-1.5">
                          <Badge
                            variant={sentimentLabelVariant(
                              sentiment.assessment.sentiment_label
                            )}
                          >
                            {sentiment.assessment.sentiment_label}
                          </Badge>
                        </div>
                      </div>
                      <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3">
                        <div className="text-[10px] uppercase text-[#8fa1bb]">
                          Risk Regime
                        </div>
                        <div className="mt-1 text-sm font-semibold text-[#e5edf8]">
                          {sentiment.assessment.risk_regime}
                        </div>
                      </div>
                      <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3">
                        <div className="text-[10px] uppercase text-[#8fa1bb]">
                          Score (-1 to +1)
                        </div>
                        <div
                          className={cn(
                            "font-mono-num mt-1 text-lg font-semibold",
                            sentiment.assessment.sentiment_score > 0
                              ? "text-[#10b981]"
                              : sentiment.assessment.sentiment_score < 0
                                ? "text-[#ef4444]"
                                : "text-[#e5edf8]"
                          )}
                        >
                          {sentiment.assessment.sentiment_score >= 0 ? "+" : ""}
                          {sentiment.assessment.sentiment_score.toFixed(2)}
                        </div>
                      </div>
                    </div>

                    {/* Score gauge */}
                    <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3">
                      <div className="mb-1.5 flex justify-between font-mono-num text-[10px] text-[#8fa1bb]">
                        <span>-1.0 BEARISH</span>
                        <span>0.0 NEUTRAL</span>
                        <span>+1.0 BULLISH</span>
                      </div>
                      <div className="relative h-2.5 w-full rounded-full bg-[#172133]">
                        <div className="absolute left-1/2 top-0 h-full w-px bg-[#8fa1bb]/50" />
                        <div
                          className={cn(
                            "absolute top-1/2 h-3.5 w-3.5 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 border-[#0b111c]",
                            sentiment.assessment.sentiment_score > 0
                              ? "bg-[#10b981]"
                              : sentiment.assessment.sentiment_score < 0
                                ? "bg-[#ef4444]"
                                : "bg-[#3b82f6]"
                          )}
                          style={{
                            left: `${Math.max(0, Math.min(100, ((sentiment.assessment.sentiment_score + 1) / 2) * 100))}%`,
                          }}
                        />
                      </div>
                    </div>

                    <div className="rounded-md border border-[#25334a] bg-[#0e1522] p-3">
                      <div className="text-[11px] font-semibold text-[#5eead4]">
                        Rationale
                      </div>
                      <p className="mt-1 text-xs leading-relaxed text-[#e5edf8]">
                        {sentiment.assessment.rationale}
                      </p>
                    </div>

                    {sentiment.assessment.key_themes.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {sentiment.assessment.key_themes.map((t, i) => (
                          <Badge key={i} variant="blue">
                            {t}
                          </Badge>
                        ))}
                      </div>
                    )}

                    {sentiment.assessment.data_limitations.length > 0 && (
                      <Alert variant="warning">
                        <ul className="list-disc space-y-0.5 pl-4">
                          {sentiment.assessment.data_limitations.map((l, i) => (
                            <li key={i}>{l}</li>
                          ))}
                        </ul>
                      </Alert>
                    )}
                  </div>
                ) : (
                  <div className="space-y-4">
                    <Alert
                      variant="warning"
                      title={`Sentiment Score Unavailable (${sentiment?.error_code ?? "DEGRADED"})`}
                    >
                      {sentiment?.error_message ??
                        "External news headline feed and/or NineRouter LLM gateway is not available. Sentiment score is explicitly reported as unavailable (—)."}
                    </Alert>

                    <div className="grid grid-cols-3 gap-2.5">
                      <div className="rounded-md border border-dashed border-[#25334a] bg-[#0e1522]/70 p-3 text-center">
                        <div className="text-[10px] uppercase text-[#8fa1bb]">
                          Sentiment Label
                        </div>
                        <div className="font-mono-num mt-1 text-sm font-semibold text-[#8fa1bb]">
                          UNAVAILABLE
                        </div>
                      </div>
                      <div className="rounded-md border border-dashed border-[#25334a] bg-[#0e1522]/70 p-3 text-center">
                        <div className="text-[10px] uppercase text-[#8fa1bb]">
                          Risk Regime
                        </div>
                        <div className="font-mono-num mt-1 text-sm font-semibold text-[#8fa1bb]">
                          UNKNOWN
                        </div>
                      </div>
                      <div className="rounded-md border border-dashed border-[#25334a] bg-[#0e1522]/70 p-3 text-center">
                        <div className="text-[10px] uppercase text-[#8fa1bb]">
                          Score (-1..+1)
                        </div>
                        <div className="font-mono-num mt-1 text-lg font-semibold text-[#8fa1bb]">
                          —
                        </div>
                      </div>
                    </div>

                    <EmptyState
                      icon={TriangleAlert}
                      title="No verified news headlines ingested"
                      description="Configure a verified news feed provider and connect NineRouter in Settings → LLM Provider Center to enable A05 PULSE sentiment classification."
                    />
                  </div>
                )}

                {sentiment?.injection_detected &&
                  sentiment.injection_patterns.length > 0 && (
                    <Alert variant="danger" title="Prompt Injection Quarantined">
                      Matched patterns:{" "}
                      <span className="font-mono">
                        {sentiment.injection_patterns.join(", ")}
                      </span>
                    </Alert>
                  )}
              </CardContent>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}

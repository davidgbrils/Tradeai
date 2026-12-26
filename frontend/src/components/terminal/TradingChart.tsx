"use client";

import * as React from "react";
import {
  CandlestickSeries,
  ColorType,
  CrosshairMode,
  HistogramSeries,
  LineSeries,
  LineStyle,
  createChart,
  createSeriesMarkers,
  type IChartApi,
  type IPriceLine,
  type IPrimitivePaneRenderer,
  type IPrimitivePaneView,
  type ISeriesApi,
  type ISeriesMarkersPluginApi,
  type ISeriesPrimitive,
  type PrimitivePaneViewZOrder,
  type SeriesAttachedParameter,
  type SeriesMarker,
  type Time,
  type UTCTimestamp,
} from "lightweight-charts";
import { WifiOff } from "lucide-react";
import type { Candle, PositionInfo, TradeProposal } from "@/lib/types";
import { cn, formatPrice, formatUTC } from "@/lib/utils";
import { DataSourceBadge } from "./DataSourceBadge";
import {
  extractOverlayConcept,
  getSymbolDigits,
  hexToRgba,
  resolveInstitutionalOverlayColor,
  snapToNearestCandleTime,
  toEpochSeconds,
} from "./helpers";
import {
  DEFAULT_OVERLAY_TOGGLES,
  type ChartOverlayDTO,
  type OverlayToggles,
} from "./types";

type CanvasTarget = Parameters<IPrimitivePaneRenderer["draw"]>[0];

interface ZoneBox {
  id: string;
  label: string;
  startTime: UTCTimestamp;
  endTime: UTCTimestamp;
  priceHigh: number;
  priceLow: number;
  fillColor: string;
  borderColor: string;
  dashed: boolean;
  layer: "bottom" | "normal";
  showMidline?: number | null;
}

class ZonesPaneRenderer implements IPrimitivePaneRenderer {
  private readonly boxes: ZoneBox[];
  private readonly chart: IChartApi;
  private readonly series: ISeriesApi<"Candlestick">;
  private readonly layer: "bottom" | "normal";

  constructor(
    boxes: ZoneBox[],
    chart: IChartApi,
    series: ISeriesApi<"Candlestick">,
    layer: "bottom" | "normal"
  ) {
    this.boxes = boxes;
    this.chart = chart;
    this.series = series;
    this.layer = layer;
  }

  draw(target: CanvasTarget): void {
    target.useBitmapCoordinateSpace(
      ({ context, horizontalPixelRatio, verticalPixelRatio, bitmapSize }) => {
        const timeScale = this.chart.timeScale();
        const width = bitmapSize.width;
        const height = bitmapSize.height;

        context.save();
        for (const box of this.boxes) {
          if (box.layer !== this.layer) continue;

          const x1Raw = timeScale.timeToCoordinate(box.startTime);
          const x2Raw = timeScale.timeToCoordinate(box.endTime);
          if (x1Raw === null && x2Raw === null) continue;

          const xStart =
            x1Raw !== null ? Math.round(x1Raw * horizontalPixelRatio) : 0;
          const xEnd =
            x2Raw !== null
              ? Math.round(x2Raw * horizontalPixelRatio)
              : Math.min(width, xStart + Math.round(28 * horizontalPixelRatio));

          const left = Math.max(0, Math.min(xStart, xEnd));
          const right = Math.min(
            width,
            Math.max(
              xStart,
              xEnd,
              left + Math.round(6 * horizontalPixelRatio)
            )
          );
          if (right <= 0 || left >= width || right - left < 1) continue;

          const yHighRaw = this.series.priceToCoordinate(box.priceHigh);
          const yLowRaw = this.series.priceToCoordinate(box.priceLow);
          if (yHighRaw === null || yLowRaw === null) continue;

          const y1 = Math.round(yHighRaw * verticalPixelRatio);
          const y2 = Math.round(yLowRaw * verticalPixelRatio);
          const top = Math.max(0, Math.min(y1, y2));
          const bottom = Math.min(height, Math.max(y1, y2));
          const boxHeight = Math.max(2, bottom - top);
          const boxWidth = right - left;

          context.fillStyle = box.fillColor;
          context.fillRect(left, top, boxWidth, boxHeight);

          context.strokeStyle = box.borderColor;
          context.lineWidth = Math.max(1, horizontalPixelRatio * 0.9);
          context.setLineDash(
            box.dashed
              ? [4 * horizontalPixelRatio, 3 * horizontalPixelRatio]
              : []
          );
          context.strokeRect(left, top, boxWidth, boxHeight);

          if (
            box.showMidline !== undefined &&
            box.showMidline !== null &&
            Number.isFinite(box.showMidline)
          ) {
            const ymRaw = this.series.priceToCoordinate(box.showMidline);
            if (ymRaw !== null) {
              const ym = Math.round(ymRaw * verticalPixelRatio);
              if (ym > top && ym < bottom) {
                context.beginPath();
                context.setLineDash([
                  3 * horizontalPixelRatio,
                  3 * horizontalPixelRatio,
                ]);
                context.moveTo(left, ym);
                context.lineTo(right, ym);
                context.stroke();
              }
            }
          }

          if (box.label && boxWidth >= 26 * horizontalPixelRatio) {
            context.setLineDash([]);
            const fontSize = Math.max(9, Math.round(9.5 * verticalPixelRatio));
            context.font = `600 ${fontSize}px ui-monospace, SFMono-Regular, Menlo, monospace`;
            context.fillStyle = box.borderColor;
            context.textBaseline = "top";
            const textPadX = Math.round(4 * horizontalPixelRatio);
            const textPadY = Math.round(2 * verticalPixelRatio);
            const maxChars = Math.max(
              3,
              Math.floor((boxWidth - textPadX * 2) / (fontSize * 0.6))
            );
            const clipped =
              box.label.length > maxChars
                ? `${box.label.slice(0, maxChars - 1)}…`
                : box.label;
            context.fillText(clipped, left + textPadX, top + textPadY);
          }
        }
        context.restore();
      }
    );
  }
}

class ZonesPaneView implements IPrimitivePaneView {
  private readonly primitive: ZonesPrimitive;
  private readonly layer: "bottom" | "normal";

  constructor(primitive: ZonesPrimitive, layer: "bottom" | "normal") {
    this.primitive = primitive;
    this.layer = layer;
  }

  zOrder(): PrimitivePaneViewZOrder {
    return this.layer === "bottom" ? "bottom" : "normal";
  }

  renderer(): IPrimitivePaneRenderer | null {
    const ctx = this.primitive.getContext();
    if (!ctx) return null;
    const boxes = this.primitive.getBoxes();
    if (!boxes.some((b) => b.layer === this.layer)) return null;
    return new ZonesPaneRenderer(boxes, ctx.chart, ctx.series, this.layer);
  }
}

class ZonesPrimitive implements ISeriesPrimitive<Time> {
  private chart: IChartApi | null = null;
  private series: ISeriesApi<"Candlestick"> | null = null;
  private requestUpdateFn: (() => void) | null = null;
  private boxes: ZoneBox[] = [];
  private readonly bottomView: ZonesPaneView;
  private readonly normalView: ZonesPaneView;

  constructor() {
    this.bottomView = new ZonesPaneView(this, "bottom");
    this.normalView = new ZonesPaneView(this, "normal");
  }

  attached(param: SeriesAttachedParameter<Time>): void {
    this.chart = param.chart as IChartApi;
    this.series = param.series as ISeriesApi<"Candlestick">;
    this.requestUpdateFn = param.requestUpdate;
  }

  detached(): void {
    this.chart = null;
    this.series = null;
    this.requestUpdateFn = null;
  }

  setBoxes(next: ZoneBox[]): void {
    this.boxes = next;
    this.requestUpdateFn?.();
  }

  getBoxes(): ZoneBox[] {
    return this.boxes;
  }

  getContext(): {
    chart: IChartApi;
    series: ISeriesApi<"Candlestick">;
  } | null {
    if (!this.chart || !this.series) return null;
    return { chart: this.chart, series: this.series };
  }

  paneViews(): readonly IPrimitivePaneView[] {
    return [this.bottomView, this.normalView];
  }
}

interface CrosshairSnapshot {
  time: number;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  spreadPoints: number | null;
}

export interface TradingChartProps {
  symbol: string;
  timeframe: string;
  candles: Candle[];
  overlays?: ChartOverlayDTO[];
  toggles?: OverlayToggles;
  positions?: PositionInfo[];
  proposals?: TradeProposal[];
  dataSource?: string | null;
  height?: number;
  loading?: boolean;
  disconnected?: boolean;
  errorMessage?: string | null;
  className?: string;
}

interface PreparedCandle {
  time: UTCTimestamp;
  open: number;
  high: number;
  low: number;
  close: number;
  volume: number;
  spreadPoints: number | null;
}

function buildLineData(
  overlay: ChartOverlayDTO | undefined
): Array<{ time: UTCTimestamp; value: number }> {
  if (!overlay) return [];
  const rawSeries = overlay.metadata?.series;
  if (!Array.isArray(rawSeries)) return [];

  const byTime = new Map<number, number>();
  for (const item of rawSeries) {
    if (!item || typeof item !== "object") continue;
    const rec = item as Record<string, unknown>;
    const t = toEpochSeconds(typeof rec.time === "string" ? rec.time : null);
    const v = typeof rec.value === "number" && Number.isFinite(rec.value) ? rec.value : null;
    if (t !== null && v !== null) {
      byTime.set(t, v);
    }
  }
  return Array.from(byTime.entries())
    .sort((a, b) => a[0] - b[0])
    .map(([t, value]) => ({ time: t as UTCTimestamp, value }));
}

export function TradingChart({
  symbol,
  timeframe,
  candles,
  overlays = [],
  toggles = DEFAULT_OVERLAY_TOGGLES,
  positions = [],
  proposals = [],
  dataSource,
  height = 480,
  loading = false,
  disconnected = false,
  errorMessage = null,
  className,
}: TradingChartProps) {
  const containerRef = React.useRef<HTMLDivElement | null>(null);
  const chartRef = React.useRef<IChartApi | null>(null);
  const candleSeriesRef = React.useRef<ISeriesApi<"Candlestick"> | null>(null);
  const volumeSeriesRef = React.useRef<ISeriesApi<"Histogram"> | null>(null);
  const ema20SeriesRef = React.useRef<ISeriesApi<"Line"> | null>(null);
  const ema50SeriesRef = React.useRef<ISeriesApi<"Line"> | null>(null);
  const ema200SeriesRef = React.useRef<ISeriesApi<"Line"> | null>(null);
  const markersPluginRef = React.useRef<ISeriesMarkersPluginApi<Time> | null>(
    null
  );
  const zonesPrimitiveRef = React.useRef<ZonesPrimitive | null>(null);
  const priceLinesRef = React.useRef<IPriceLine[]>([]);
  const candleMapRef = React.useRef<Map<number, PreparedCandle>>(new Map());

  const digits = getSymbolDigits(symbol);
  const resolvedSource = dataSource ?? candles[0]?.source ?? null;

  const preparedCandles = React.useMemo<PreparedCandle[]>(() => {
    const map = new Map<number, PreparedCandle>();
    for (const c of candles) {
      const sec = toEpochSeconds(c.timestamp_utc);
      if (sec === null) continue;
      map.set(sec, {
        time: sec as UTCTimestamp,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
        volume: c.volume ?? 0,
        spreadPoints:
          typeof c.spread_points === "number" ? c.spread_points : null,
      });
    }
    return Array.from(map.values()).sort((a, b) => a.time - b.time);
  }, [candles]);

  const sortedTimes = React.useMemo(
    () => preparedCandles.map((c) => c.time as number),
    [preparedCandles]
  );

  const [hovered, setHovered] = React.useState<CrosshairSnapshot | null>(null);

  const latestCandle = preparedCandles[preparedCandles.length - 1] ?? null;
  const activeBar: CrosshairSnapshot | null = hovered ?? latestCandle;

  // Compute overlay counts for legend
  const overlayStats = React.useMemo(() => {
    let fvg = 0;
    let ob = 0;
    let liq = 0;
    let structure = 0;
    let sessions = 0;
    let pdOte = 0;
    for (const o of overlays) {
      const c = extractOverlayConcept(o);
      if (o.overlay_type === "FAIR_VALUE_GAP") fvg += 1;
      else if (o.overlay_type === "ORDER_BLOCK") ob += 1;
      else if (
        o.overlay_type === "STRUCTURE_BOS" ||
        o.overlay_type === "STRUCTURE_CHOCH" ||
        o.overlay_type === "LIQUIDITY_SWEEP"
      ) {
        structure += 1;
      } else if (o.overlay_type === "SUPPORT_RESISTANCE") liq += 1;
      else if (c === "SESSION_HIGH_LOW") sessions += 1;
      else if (c === "PREMIUM_DISCOUNT" || c === "OTE") pdOte += 1;
    }
    return { fvg, ob, liq, structure, sessions, pdOte };
  }, [overlays]);

  // Initialize TradingView Lightweight Charts v5 instance once
  React.useEffect(() => {
    const el = containerRef.current;
    if (!el) return;

    const chart = createChart(el, {
      width: el.clientWidth || 800,
      height,
      layout: {
        background: { type: ColorType.Solid, color: "#0b111c" },
        textColor: "#8fa1bb",
        fontSize: 11,
        fontFamily:
          'var(--font-jetbrains-mono), "JetBrains Mono", ui-monospace, Menlo, monospace',
        attributionLogo: false,
      },
      grid: {
        vertLines: { color: "rgba(37, 51, 74, 0.45)", style: LineStyle.Dotted },
        horzLines: { color: "rgba(37, 51, 74, 0.45)", style: LineStyle.Dotted },
      },
      crosshair: {
        mode: CrosshairMode.Normal,
        vertLine: {
          color: "rgba(143, 161, 187, 0.45)",
          labelBackgroundColor: "#172133",
          width: 1,
        },
        horzLine: {
          color: "rgba(143, 161, 187, 0.45)",
          labelBackgroundColor: "#172133",
          width: 1,
        },
      },
      rightPriceScale: {
        borderColor: "#25334a",
        scaleMargins: { top: 0.08, bottom: 0.18 },
      },
      timeScale: {
        borderColor: "#25334a",
        timeVisible: true,
        secondsVisible: false,
        rightOffset: 6,
      },
    });

    const candleSeries = chart.addSeries(CandlestickSeries, {
      upColor: "#10b981",
      downColor: "#ef4444",
      borderUpColor: "#10b981",
      borderDownColor: "#ef4444",
      wickUpColor: "#10b981",
      wickDownColor: "#ef4444",
      priceFormat: {
        type: "price",
        precision: digits,
        minMove: Number((1 / 10 ** digits).toFixed(digits)),
      },
    });

    const volumeSeries = chart.addSeries(HistogramSeries, {
      priceFormat: { type: "volume" },
      priceScaleId: "volume",
      lastValueVisible: false,
      priceLineVisible: false,
    });
    volumeSeries.priceScale().applyOptions({
      scaleMargins: { top: 0.84, bottom: 0 },
    });

    const ema20Series = chart.addSeries(LineSeries, {
      color: "#14b8a6",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    const ema50Series = chart.addSeries(LineSeries, {
      color: "#3b82f6",
      lineWidth: 2,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });
    const ema200Series = chart.addSeries(LineSeries, {
      color: "#f59e0b",
      lineWidth: 2,
      lineStyle: LineStyle.Dashed,
      priceLineVisible: false,
      lastValueVisible: false,
      crosshairMarkerVisible: false,
    });

    const zonesPrimitive = new ZonesPrimitive();
    candleSeries.attachPrimitive(zonesPrimitive);

    const markersPlugin = createSeriesMarkers<Time>(candleSeries, []);

    chart.subscribeCrosshairMove((param) => {
      if (!param.time || typeof param.time !== "number") {
        setHovered(null);
        return;
      }
      const match = candleMapRef.current.get(param.time);
      if (match) {
        setHovered(match);
      } else {
        setHovered(null);
      }
    });

    chartRef.current = chart;
    candleSeriesRef.current = candleSeries;
    volumeSeriesRef.current = volumeSeries;
    ema20SeriesRef.current = ema20Series;
    ema50SeriesRef.current = ema50Series;
    ema200SeriesRef.current = ema200Series;
    markersPluginRef.current = markersPlugin;
    zonesPrimitiveRef.current = zonesPrimitive;

    const ro = new ResizeObserver((entries) => {
      for (const entry of entries) {
        const w = Math.floor(entry.contentRect.width);
        if (w > 0) {
          chart.applyOptions({ width: w });
        }
      }
    });
    ro.observe(el);

    return () => {
      ro.disconnect();
      markersPlugin.detach();
      candleSeries.detachPrimitive(zonesPrimitive);
      chart.remove();
      chartRef.current = null;
      candleSeriesRef.current = null;
      volumeSeriesRef.current = null;
      ema20SeriesRef.current = null;
      ema50SeriesRef.current = null;
      ema200SeriesRef.current = null;
      markersPluginRef.current = null;
      zonesPrimitiveRef.current = null;
      priceLinesRef.current = [];
    };
    // Recreate chart only when mounted or height changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [height]);

  // Update candle price precision when symbol changes
  React.useEffect(() => {
    candleSeriesRef.current?.applyOptions({
      priceFormat: {
        type: "price",
        precision: digits,
        minMove: Number((1 / 10 ** digits).toFixed(digits)),
      },
    });
  }, [digits]);

  // Update candle & volume data
  React.useEffect(() => {
    const candleSeries = candleSeriesRef.current;
    const volumeSeries = volumeSeriesRef.current;
    if (!candleSeries || !volumeSeries) return;

    const map = new Map<number, PreparedCandle>();
    for (const c of preparedCandles) {
      map.set(c.time, c);
    }
    candleMapRef.current = map;

    candleSeries.setData(
      preparedCandles.map((c) => ({
        time: c.time,
        open: c.open,
        high: c.high,
        low: c.low,
        close: c.close,
      }))
    );

    volumeSeries.setData(
      preparedCandles.map((c) => ({
        time: c.time,
        value: c.volume,
        color:
          c.close >= c.open
            ? "rgba(16, 185, 129, 0.28)"
            : "rgba(239, 68, 68, 0.28)",
      }))
    );

    if (preparedCandles.length > 0) {
      chartRef.current?.timeScale().fitContent();
    }
    setHovered(null);
  }, [preparedCandles]);

  // Update EMAs from real backend overlays
  React.useEffect(() => {
    const ema20Overlay = overlays.find(
      (o) =>
        o.overlay_type === "EMA" &&
        String(o.metadata?.indicator ?? "").toLowerCase() === "ema_20"
    );
    const ema50Overlay = overlays.find(
      (o) =>
        o.overlay_type === "EMA" &&
        String(o.metadata?.indicator ?? "").toLowerCase() === "ema_50"
    );
    const ema200Overlay = overlays.find(
      (o) =>
        o.overlay_type === "EMA" &&
        String(o.metadata?.indicator ?? "").toLowerCase() === "ema_200"
    );

    ema20SeriesRef.current?.setData(
      toggles.ema20 ? buildLineData(ema20Overlay) : []
    );
    ema50SeriesRef.current?.setData(
      toggles.ema50 ? buildLineData(ema50Overlay) : []
    );
    ema200SeriesRef.current?.setData(
      toggles.ema200 ? buildLineData(ema200Overlay) : []
    );
  }, [overlays, toggles.ema20, toggles.ema50, toggles.ema200]);

  // Update zones primitive (FVGs, OBs, Sessions, P/D, OTE)
  React.useEffect(() => {
    const prim = zonesPrimitiveRef.current;
    if (!prim) return;
    if (sortedTimes.length === 0) {
      prim.setBoxes([]);
      return;
    }
    const lastCandleTime = sortedTimes[sortedTimes.length - 1]!;
    const boxes: ZoneBox[] = [];

    for (const o of overlays) {
      const concept = extractOverlayConcept(o);
      const startSec = toEpochSeconds(o.start_time_utc);
      const endSec = toEpochSeconds(o.end_time_utc ?? null) ?? lastCandleTime;
      if (startSec === null) continue;
      const pHigh = o.price_high;
      const pLow = o.price_low;
      if (
        pLow === null ||
        pLow === undefined ||
        !Number.isFinite(pHigh) ||
        !Number.isFinite(pLow)
      ) {
        continue;
      }

      const snappedStart = snapToNearestCandleTime(startSec, sortedTimes);
      const snappedEnd = snapToNearestCandleTime(
        Math.max(endSec, startSec),
        sortedTimes
      );
      if (snappedStart === null || snappedEnd === null) continue;

      const color = resolveInstitutionalOverlayColor(o);

      if (o.overlay_type === "FAIR_VALUE_GAP" && toggles.fvg) {
        boxes.push({
          id: o.overlay_id,
          label: o.label,
          startTime: snappedStart as UTCTimestamp,
          endTime: lastCandleTime as UTCTimestamp,
          priceHigh: pHigh,
          priceLow: pLow,
          fillColor: hexToRgba(color, concept === "IFVG" ? 0.14 : 0.12),
          borderColor: hexToRgba(color, 0.55),
          dashed: concept === "IFVG",
          layer: "normal",
        });
      } else if (o.overlay_type === "ORDER_BLOCK" && toggles.orderBlocks) {
        const isBreakerOrMit =
          concept === "BREAKER_BLOCK" || concept === "MITIGATION_BLOCK";
        boxes.push({
          id: o.overlay_id,
          label: o.label,
          startTime: snappedStart as UTCTimestamp,
          endTime: lastCandleTime as UTCTimestamp,
          priceHigh: pHigh,
          priceLow: pLow,
          fillColor: hexToRgba(color, isBreakerOrMit ? 0.12 : 0.16),
          borderColor: hexToRgba(color, 0.7),
          dashed: isBreakerOrMit,
          layer: "normal",
          showMidline:
            typeof o.metadata?.mean_threshold === "number"
              ? o.metadata.mean_threshold
              : null,
        });
      } else if (concept === "SESSION_HIGH_LOW" && toggles.sessions) {
        const sessionName = String(o.metadata?.session_name ?? "SESSION");
        boxes.push({
          id: o.overlay_id,
          label: sessionName,
          startTime: snappedStart as UTCTimestamp,
          endTime: snappedEnd as UTCTimestamp,
          priceHigh: pHigh,
          priceLow: pLow,
          fillColor: hexToRgba(color, 0.08),
          borderColor: hexToRgba(color, 0.35),
          dashed: true,
          layer: "bottom",
        });
      } else if (
        (concept === "PREMIUM_DISCOUNT" || concept === "OTE") &&
        toggles.pdOte
      ) {
        boxes.push({
          id: o.overlay_id,
          label: o.label,
          startTime: snappedStart as UTCTimestamp,
          endTime: lastCandleTime as UTCTimestamp,
          priceHigh: pHigh,
          priceLow: pLow,
          fillColor: hexToRgba(color, concept === "OTE" ? 0.15 : 0.06),
          borderColor: hexToRgba(color, 0.55),
          dashed: true,
          layer: "bottom",
          showMidline:
            typeof o.metadata?.equilibrium === "number"
              ? o.metadata.equilibrium
              : null,
        });
      }
    }

    // Keep box count reasonable for visual clarity
    prim.setBoxes(boxes.slice(-48));
  }, [
    overlays,
    sortedTimes,
    toggles.fvg,
    toggles.orderBlocks,
    toggles.sessions,
    toggles.pdOte,
  ]);

  // Update BOS/CHoCH/MSS/Sweep & Entry markers via LWC v5 createSeriesMarkers plugin
  React.useEffect(() => {
    const plugin = markersPluginRef.current;
    if (!plugin) return;
    if (sortedTimes.length === 0) {
      plugin.setMarkers([]);
      return;
    }

    const markers: SeriesMarker<Time>[] = [];

    if (toggles.structure) {
      const structOverlays = overlays
        .filter(
          (o) =>
            o.overlay_type === "STRUCTURE_BOS" ||
            o.overlay_type === "STRUCTURE_CHOCH" ||
            o.overlay_type === "LIQUIDITY_SWEEP"
        )
        .slice(-24);

      for (const o of structOverlays) {
        const rawSec = toEpochSeconds(o.end_time_utc ?? o.start_time_utc);
        if (rawSec === null) continue;
        const snapped = snapToNearestCandleTime(rawSec, sortedTimes);
        if (snapped === null) continue;
        const color = resolveInstitutionalOverlayColor(o);
        const isBull = o.direction === "BULLISH";
        const isSweep = o.overlay_type === "LIQUIDITY_SWEEP";

        markers.push({
          time: snapped as UTCTimestamp,
          position: isBull ? "belowBar" : "aboveBar",
          color,
          shape: isSweep ? "circle" : isBull ? "arrowUp" : "arrowDown",
          text: isSweep ? (isBull ? "SSL⚡" : "BSL⚡") : o.label,
          size: 1,
        });
      }
    }

    if (toggles.entries) {
      const matchingPositions = positions.filter(
        (p) => p.symbol.toUpperCase() === symbol.toUpperCase()
      );
      for (const p of matchingPositions) {
        const rawSec = toEpochSeconds(p.opened_at);
        if (rawSec === null) continue;
        const snapped = snapToNearestCandleTime(rawSec, sortedTimes);
        if (snapped === null) continue;
        markers.push({
          time: snapped as UTCTimestamp,
          position: p.side === "BUY" ? "belowBar" : "aboveBar",
          color: p.side === "BUY" ? "#10b981" : "#ef4444",
          shape: p.side === "BUY" ? "arrowUp" : "arrowDown",
          text: `POS ${p.side}`,
          size: 1.5,
        });
      }

      const matchingProposals = proposals
        .filter((p) => p.symbol.toUpperCase() === symbol.toUpperCase())
        .slice(0, 3);
      for (const p of matchingProposals) {
        const lastSec = sortedTimes[sortedTimes.length - 1];
        if (lastSec === undefined) continue;
        markers.push({
          time: lastSec as UTCTimestamp,
          position: p.side === "BUY" ? "belowBar" : "aboveBar",
          color: p.side === "BUY" ? "#14b8a6" : "#f59e0b",
          shape: "square",
          text: `PROP ${p.side}`,
          size: 1,
        });
      }
    }

    markers.sort((a, b) => Number(a.time) - Number(b.time));
    plugin.setMarkers(markers);
  }, [overlays, positions, proposals, sortedTimes, symbol, toggles.structure, toggles.entries]);

  // Update horizontal price lines (Liquidity levels + Entry/SL/TP)
  React.useEffect(() => {
    const series = candleSeriesRef.current;
    if (!series) return;

    for (const line of priceLinesRef.current) {
      series.removePriceLine(line);
    }
    priceLinesRef.current = [];

    const created: IPriceLine[] = [];

    if (toggles.liquidity) {
      const liqOverlays = overlays
        .filter((o) => {
          const c = extractOverlayConcept(o);
          return (
            c === "EQH" ||
            c === "EQL" ||
            c === "PDH_PDL" ||
            c === "PWH_PWL" ||
            (o.overlay_type === "SUPPORT_RESISTANCE" && !o.metadata?.zone_id)
          );
        })
        .slice(-8);

      const seenPrices = new Set<string>();
      for (const o of liqOverlays) {
        const key = o.price_high.toFixed(digits);
        if (seenPrices.has(key)) continue;
        seenPrices.add(key);
        created.push(
          series.createPriceLine({
            price: o.price_high,
            color: hexToRgba(resolveInstitutionalOverlayColor(o), 0.75),
            lineWidth: 1,
            lineStyle: LineStyle.Dotted,
            axisLabelVisible: true,
            title: o.label.slice(0, 14),
          })
        );
      }
    }

    if (toggles.priceLines) {
      const pos = positions.find(
        (p) => p.symbol.toUpperCase() === symbol.toUpperCase()
      );
      const prop = proposals.find(
        (p) => p.symbol.toUpperCase() === symbol.toUpperCase()
      );

      if (pos) {
        created.push(
          series.createPriceLine({
            price: pos.entry_price,
            color: "#3b82f6",
            lineWidth: 1,
            lineStyle: LineStyle.Solid,
            axisLabelVisible: true,
            title: `ENTRY ${pos.side}`,
          })
        );
        if (pos.stop_loss) {
          created.push(
            series.createPriceLine({
              price: pos.stop_loss,
              color: "#ef4444",
              lineWidth: 1,
              lineStyle: LineStyle.Dashed,
              axisLabelVisible: true,
              title: "SL",
            })
          );
        }
        if (pos.take_profit) {
          created.push(
            series.createPriceLine({
              price: pos.take_profit,
              color: "#10b981",
              lineWidth: 1,
              lineStyle: LineStyle.Dashed,
              axisLabelVisible: true,
              title: "TP",
            })
          );
        }
      } else if (prop) {
        created.push(
          series.createPriceLine({
            price: prop.proposed_entry,
            color: "#14b8a6",
            lineWidth: 1,
            lineStyle: LineStyle.Solid,
            axisLabelVisible: true,
            title: `PROP ${prop.side}`,
          })
        );
        created.push(
          series.createPriceLine({
            price: prop.stop_loss,
            color: "#ef4444",
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: "PROP SL",
          })
        );
        created.push(
          series.createPriceLine({
            price: prop.take_profit,
            color: "#10b981",
            lineWidth: 1,
            lineStyle: LineStyle.Dashed,
            axisLabelVisible: true,
            title: "PROP TP",
          })
        );
      }
    }

    priceLinesRef.current = created;
  }, [
    overlays,
    positions,
    proposals,
    symbol,
    digits,
    toggles.liquidity,
    toggles.priceLines,
  ]);

  const showEmpty = !loading && preparedCandles.length === 0;
  const barUp = activeBar ? activeBar.close >= activeBar.open : true;

  return (
    <div
      className={cn(
        "relative flex flex-col overflow-hidden rounded-lg border border-[#25334a] bg-[#0b111c]",
        className
      )}
    >
      {/* Crosshair OHLCV Readout Bar */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#25334a] bg-[#111827] px-3 py-2 text-[11px]">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <span className="font-semibold tracking-wide text-[#e5edf8]">
            {symbol}
            <span className="ml-1.5 text-[#8fa1bb]">{timeframe}</span>
          </span>
          {activeBar ? (
            <div className="font-mono-num flex flex-wrap items-center gap-x-2.5 gap-y-0.5 text-[#8fa1bb]">
              <span>
                O <span className="text-[#e5edf8]">{formatPrice(activeBar.open, digits)}</span>
              </span>
              <span>
                H <span className="text-[#e5edf8]">{formatPrice(activeBar.high, digits)}</span>
              </span>
              <span>
                L <span className="text-[#e5edf8]">{formatPrice(activeBar.low, digits)}</span>
              </span>
              <span>
                C{" "}
                <span className={barUp ? "text-[#10b981]" : "text-[#ef4444]"}>
                  {formatPrice(activeBar.close, digits)}
                </span>
              </span>
              <span>
                V <span className="text-[#e5edf8]">{Math.round(activeBar.volume)}</span>
              </span>
              <span>
                Sprd{" "}
                <span className="text-[#e5edf8]">
                  {activeBar.spreadPoints !== null
                    ? `${activeBar.spreadPoints.toFixed(1)}pt`
                    : "—"}
                </span>
              </span>
              <span className="hidden text-[#8fa1bb] sm:inline">
                {formatUTC(activeBar.time * 1000)}
              </span>
            </div>
          ) : (
            <span className="text-[#8fa1bb]">No candle loaded</span>
          )}
        </div>
        <DataSourceBadge source={resolvedSource} compact />
      </div>

      {/* Chart Canvas */}
      <div className="relative w-full" style={{ height }}>
        <div ref={containerRef} className="h-full w-full" />

        {loading && (
          <div className="absolute inset-0 z-20 flex items-center justify-center bg-[#0b111c]/80 backdrop-blur-[1px]">
            <div className="rounded-md border border-[#25334a] bg-[#111827] px-4 py-2 text-xs text-[#8fa1bb]">
              Loading {symbol} {timeframe} market series…
            </div>
          </div>
        )}

        {showEmpty && (
          <div className="absolute inset-0 z-20 flex flex-col items-center justify-center bg-[#0b111c]/95 px-6 text-center">
            <WifiOff
              className="mb-2.5 h-6 w-6 text-[#8fa1bb]"
              aria-hidden="true"
            />
            <p className="text-sm font-semibold text-[#e5edf8]">
              {disconnected
                ? "DISCONNECTED — Backend Market Feed Unreachable"
                : `No Closed Candles Available for ${symbol} ${timeframe}`}
            </p>
            <p className="mt-1 max-w-md text-xs text-[#8fa1bb]">
              {errorMessage ??
                "Ensure the FastAPI backend is running on port 8000 and seed or broker data is loaded. NEXUS never renders fabricated candles."}
            </p>
          </div>
        )}
      </div>

      {/* Subtle Institutional Overlay Legend */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-[#25334a] bg-[#0e1522] px-3 py-1.5 text-[10px] text-[#8fa1bb]">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          {toggles.ema20 && (
            <span className="inline-flex items-center gap-1">
              <span className="h-0.5 w-3 bg-[#14b8a6]" /> EMA20
            </span>
          )}
          {toggles.ema50 && (
            <span className="inline-flex items-center gap-1">
              <span className="h-0.5 w-3 bg-[#3b82f6]" /> EMA50
            </span>
          )}
          {toggles.ema200 && (
            <span className="inline-flex items-center gap-1">
              <span className="h-0.5 w-3 border-b border-dashed border-[#f59e0b]" /> EMA200
            </span>
          )}
          {toggles.fvg && (
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-[2px] border border-[#10b981]/60 bg-[#10b981]/20" />
              FVG ({overlayStats.fvg})
            </span>
          )}
          {toggles.orderBlocks && (
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-[2px] border border-[#e11d48]/70 bg-[#e11d48]/20" />
              OB/BRK/MIT ({overlayStats.ob})
            </span>
          )}
          {toggles.structure && (
            <span className="inline-flex items-center gap-1">
              <span className="h-2 w-2 rounded-full bg-[#f59e0b]" />
              BOS/CHoCH/Swp ({overlayStats.structure})
            </span>
          )}
          {toggles.liquidity && (
            <span className="inline-flex items-center gap-1">
              <span className="h-0.5 w-3 border-b border-dotted border-[#94a3b8]" />
              Liq ({overlayStats.liq})
            </span>
          )}
          {toggles.sessions && (
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-[2px] border border-[#64748b]/50 bg-[#64748b]/15" />
              Sess ({overlayStats.sessions})
            </span>
          )}
          {toggles.pdOte && (
            <span className="inline-flex items-center gap-1">
              <span className="h-2.5 w-2.5 rounded-[2px] border border-dashed border-[#14b8a6]/60 bg-[#14b8a6]/10" />
              P/D·OTE ({overlayStats.pdOte})
            </span>
          )}
        </div>
        <span className="font-mono-num text-[#8fa1bb]">
          {preparedCandles.length} closed bars · TradingView LWC v5
        </span>
      </div>
    </div>
  );
}

export default TradingChart;

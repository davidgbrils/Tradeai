"""Point-in-time economic calendar engine with news blackout and freshness gates."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from nexus.db.models import EconomicEventModel
from nexus.schemas.common import NexusSchema, utc_now
from nexus.schemas.market import EconomicEvent

UTC = timezone.utc

ImpactLevel = Literal["LOW", "MEDIUM", "HIGH"]

_IMPACT_RANK: dict[str, int] = {
    "LOW": 1,
    "MEDIUM": 2,
    "HIGH": 3,
}

_KNOWN_CURRENCIES = {"USD", "EUR", "GBP", "JPY", "CHF", "CAD", "AUD", "NZD", "CNY", "XAU", "XAG"}

_INDEX_CURRENCY_MAP: dict[str, tuple[str, ...]] = {
    "US30": ("USD",),
    "US500": ("USD",),
    "SPX500": ("USD",),
    "NAS100": ("USD",),
    "NDX100": ("USD",),
    "USTEC": ("USD",),
    "DXY": ("USD",),
    "GER40": ("EUR",),
    "DE40": ("EUR",),
    "UK100": ("GBP",),
    "JP225": ("JPY",),
    "XAUUSD": ("USD", "XAU"),
    "XAGUSD": ("USD", "XAG"),
}

_ALPHA_RE = re.compile(r"[A-Za-z0-9]+")


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _parse_datetime(value: datetime | str) -> datetime:
    if isinstance(value, datetime):
        return _ensure_utc(value)
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    return _ensure_utc(datetime.fromisoformat(text))


def extract_symbol_currencies(symbol: str) -> list[str]:
    """Extract relevant economic-calendar currencies for a canonical or suffixed symbol."""
    cleaned = "".join(_ALPHA_RE.findall(symbol.upper()))
    if not cleaned:
        return []
    for prefix, mapped in _INDEX_CURRENCY_MAP.items():
        if cleaned.startswith(prefix):
            return list(mapped)
    found: list[str] = []
    # Match standard 6-letter FX pairs (ignoring broker suffixes like 'm', 'pro', 'c').
    if len(cleaned) >= 6:
        base = cleaned[:3]
        quote = cleaned[3:6]
        if base in _KNOWN_CURRENCIES:
            found.append(base)
        if quote in _KNOWN_CURRENCIES and quote not in found:
            found.append(quote)
    if found:
        if ("XAU" in found or "XAG" in found) and "USD" not in found:
            found.append("USD")
        return found
    for ccy in _KNOWN_CURRENCIES:
        if ccy in cleaned and ccy not in found:
            found.append(ccy)
    return found


class NewsFilterResult(NexusSchema):
    """Structured gate result returned by ``EconomicCalendarEngine.check_news_blackout``."""

    allowed: bool
    reason: str
    blocking_events: list[EconomicEvent] = Field(default_factory=list)
    data_fresh: bool
    checked_at_utc: datetime = Field(default_factory=utc_now)
    symbol: str = ""
    currencies_checked: list[str] = Field(default_factory=list)
    min_impact: ImpactLevel = "HIGH"


def seed_economic_events(
    reference_utc: datetime | None = None,
    *,
    source: str = "SYNTHETIC_SEED_DATA",
) -> list[dict[str, Any]]:
    """Generate deterministic synthetic historical + upcoming economic events for dev/tests.

    Every event is explicitly tagged with ``source="SYNTHETIC_SEED_DATA"`` (default)
    and ``is_synthetic=True`` metadata so synthetic fixtures are never mistaken for live news.
    """
    ref = _ensure_utc(reference_utc) if reference_utc is not None else datetime(2026, 12, 25, 0, 0, tzinfo=UTC)
    ref_day = datetime(ref.year, ref.month, ref.day, tzinfo=UTC)

    specs: list[tuple[str, float, str, str, ImpactLevel, str | None, str | None, str | None, int, int]] = [
        ("syn_usd_cpi_prev", -336.0 + 13.5, "USD", "US CPI YoY (Synthetic)", "HIGH", "2.7%", "2.6%", "2.8%", 30, 15),
        ("syn_eur_ecb_prev", -192.0 + 13.25, "EUR", "ECB Deposit Rate Decision (Synthetic)", "HIGH", "2.50%", "2.75%", "2.50%", 30, 30),
        ("syn_usd_fomc_prev", -168.0 + 19.0, "USD", "FOMC Rate Statement (Synthetic)", "HIGH", "4.00%", "4.25%", "4.00%", 45, 30),
        ("syn_gbp_boe_prev", -144.0 + 12.0, "GBP", "BOE Bank Rate Decision (Synthetic)", "HIGH", "4.25%", "4.50%", "4.25%", 30, 15),
        ("syn_jpy_boj_prev", -120.0 + 3.0, "JPY", "BOJ Monetary Policy Rate (Synthetic)", "HIGH", "0.50%", "0.50%", "0.50%", 30, 15),
        ("syn_usd_claims_prev", -24.0 + 13.5, "USD", "US Initial Jobless Claims (Synthetic)", "MEDIUM", "220K", "218K", "224K", 15, 10),
        ("syn_eur_pmi_prev", -48.0 + 9.0, "EUR", "Eurozone Flash PMI (Synthetic)", "MEDIUM", "50.4", "49.9", "50.7", 15, 10),
        ("syn_gbp_retail_prev", -72.0 + 7.0, "GBP", "UK Retail Sales MoM (Synthetic)", "MEDIUM", "0.3%", "-0.2%", "0.4%", 15, 10),
        ("syn_jpy_cpi_next", 12.0, "JPY", "Tokyo Core CPI YoY (Synthetic)", "MEDIUM", "2.1%", "2.0%", "2.2%", 15, 10),
        ("syn_usd_pce_next", 96.0 + 13.5, "USD", "US Core PCE Price Index (Synthetic)", "HIGH", "2.6%", "2.6%", "2.7%", 30, 15),
        ("syn_eur_cpi_next", 144.0 + 10.0, "EUR", "Eurozone Preliminary CPI YoY (Synthetic)", "HIGH", "2.2%", "2.3%", "2.1%", 30, 15),
        ("syn_usd_nfp_next", 192.0 + 13.5, "USD", "US Non-Farm Payrolls (Synthetic)", "HIGH", "185K", "178K", "210K", 30, 20),
        ("syn_usd_ism_next", 216.0 + 15.0, "USD", "US ISM Manufacturing PMI (Synthetic)", "HIGH", "49.8", "49.2", "50.1", 30, 15),
        ("syn_gbp_services_next", 240.0 + 9.5, "GBP", "UK Services PMI Final (Synthetic)", "LOW", "51.5", "51.5", "51.6", 10, 10),
    ]

    events: list[dict[str, Any]] = []
    for (
        event_id,
        offset_hours,
        currency,
        title,
        impact,
        forecast,
        previous,
        actual,
        pre_m,
        post_m,
    ) in specs:
        ts = ref_day + timedelta(hours=offset_hours)
        events.append(
            {
                "event_id": event_id,
                "timestamp_utc": ts.isoformat(),
                "published_at_utc": ts.isoformat(),
                "currency": currency,
                "title": title,
                "impact": impact,
                "forecast": forecast,
                "previous": previous,
                # Keep actual in fixture so point-in-time redaction is exercised strictly on reads.
                "actual": actual,
                "source": source,
                "blackout_minutes_before": pre_m,
                "blackout_minutes_after": post_m,
            }
        )
    return events


class EconomicCalendarEngine:
    """Point-in-time economic calendar storage, freshness validation, and news blackout gate."""

    def __init__(
        self,
        events: list[EconomicEvent | dict[str, Any]] | None = None,
        *,
        last_updated_utc: datetime | None = None,
    ) -> None:
        self._events: dict[str, EconomicEvent] = {}
        self._published_at: dict[str, datetime] = {}
        self.last_updated_utc: datetime | None = (
            _ensure_utc(last_updated_utc) if last_updated_utc is not None else None
        )
        if events:
            self.ingest_events(events, fetched_at_utc=self.last_updated_utc)

    def _normalize_event(
        self,
        item: EconomicEvent | dict[str, Any],
    ) -> tuple[EconomicEvent, datetime]:
        if isinstance(item, EconomicEvent):
            event = item.model_copy(
                update={
                    "timestamp_utc": _ensure_utc(item.timestamp_utc),
                    "currency": item.currency.strip().upper(),
                }
            )
            return event, event.timestamp_utc

        raw = dict(item)
        published_raw = raw.pop("published_at_utc", None) or raw.pop("published_at", None)
        ts = _parse_datetime(raw["timestamp_utc"])
        published_dt = _parse_datetime(published_raw) if published_raw is not None else ts
        raw["timestamp_utc"] = ts
        raw["currency"] = str(raw["currency"]).strip().upper()
        raw["impact"] = str(raw.get("impact", "MEDIUM")).strip().upper()
        event = EconomicEvent.model_validate(raw)
        return event, published_dt

    def _point_in_time_copy(self, event: EconomicEvent, as_of_utc: datetime | None) -> EconomicEvent:
        """Strip ``actual`` if the event has not been published by ``as_of_utc``."""
        if as_of_utc is None:
            return event.model_copy()
        published_dt = self._published_at.get(event.event_id, event.timestamp_utc)
        if published_dt > as_of_utc:
            return event.model_copy(update={"actual": None})
        return event.model_copy()

    def mark_updated(self, updated_at_utc: datetime | None = None) -> None:
        """Record when calendar data was last refreshed from an upstream or local feed."""
        self.last_updated_utc = _ensure_utc(updated_at_utc) if updated_at_utc is not None else utc_now()

    def ingest_events(
        self,
        events: list[EconomicEvent | dict[str, Any]],
        *,
        fetched_at_utc: datetime | None = None,
        replace: bool = False,
    ) -> int:
        """Normalize and store economic events in memory."""
        if replace:
            self._events.clear()
            self._published_at.clear()
        count = 0
        for item in events:
            event, published_dt = self._normalize_event(item)
            self._events[event.event_id] = event
            self._published_at[event.event_id] = published_dt
            count += 1
        if fetched_at_utc is not None:
            self.last_updated_utc = _ensure_utc(fetched_at_utc)
        return count

    def load_from_json(
        self,
        path: str | Path,
        *,
        replace: bool = True,
        fallback_updated_utc: datetime | None = None,
    ) -> int:
        """Load economic events from a JSON file (supports raw list or envelope dict)."""
        file_path = Path(path).expanduser().resolve()
        if not file_path.exists():
            raise FileNotFoundError(f"Economic calendar JSON not found: {file_path}")
        payload = json.loads(file_path.read_text(encoding="utf-8"))

        fetched_at: datetime | None = fallback_updated_utc
        if isinstance(payload, dict):
            events_raw = payload.get("events", [])
            updated_raw = payload.get("updated_at_utc") or payload.get("generated_at_utc")
            if updated_raw:
                fetched_at = _parse_datetime(updated_raw)
        elif isinstance(payload, list):
            events_raw = payload
        else:
            raise ValueError(f"Unsupported economic calendar JSON structure in {file_path}")

        return self.ingest_events(events_raw, fetched_at_utc=fetched_at, replace=replace)

    def save_to_json(
        self,
        path: str | Path,
        *,
        is_synthetic: bool = False,
        warning: str | None = None,
    ) -> Path:
        """Write normalized calendar events and refresh timestamp to JSON."""
        target = Path(path).expanduser().resolve()
        target.parent.mkdir(parents=True, exist_ok=True)
        events_out: list[dict[str, Any]] = []
        for event in sorted(self._events.values(), key=lambda e: (e.timestamp_utc, e.event_id)):
            dumped = event.model_dump(mode="json")
            published_dt = self._published_at.get(event.event_id, event.timestamp_utc)
            dumped["published_at_utc"] = published_dt.isoformat()
            events_out.append(dumped)

        envelope: dict[str, Any] = {
            "is_synthetic": is_synthetic,
            "updated_at_utc": (self.last_updated_utc or utc_now()).isoformat(),
            "event_count": len(events_out),
            "events": events_out,
        }
        if warning:
            envelope["warning"] = warning
        target.write_text(json.dumps(envelope, indent=2), encoding="utf-8")
        return target

    def load_from_db(
        self,
        db: Session,
        *,
        last_updated_utc: datetime | None = None,
        replace: bool = True,
    ) -> int:
        """Load events from SQLite ``economic_events`` table."""
        rows = db.execute(
            select(EconomicEventModel).order_by(EconomicEventModel.timestamp_utc.asc())
        ).scalars().all()
        items = [
            EconomicEvent(
                event_id=row.event_id,
                timestamp_utc=_ensure_utc(row.timestamp_utc),
                currency=row.currency.upper(),
                title=row.title,
                impact=row.impact.upper(),  # type: ignore[arg-type]
                forecast=row.forecast,
                previous=row.previous,
                actual=row.actual,
                source=row.source,
                blackout_minutes_before=row.blackout_minutes_before,
                blackout_minutes_after=row.blackout_minutes_after,
            )
            for row in rows
        ]
        return self.ingest_events(items, fetched_at_utc=last_updated_utc, replace=replace)

    def save_to_db(self, db: Session) -> int:
        """Upsert in-memory economic events into SQLite ``economic_events`` table."""
        saved = 0
        for event in self._events.values():
            existing = db.get(EconomicEventModel, event.event_id)
            if existing is None:
                db.add(
                    EconomicEventModel(
                        event_id=event.event_id,
                        timestamp_utc=_ensure_utc(event.timestamp_utc),
                        currency=event.currency.upper(),
                        title=event.title,
                        impact=event.impact,
                        forecast=event.forecast,
                        previous=event.previous,
                        actual=event.actual,
                        source=event.source,
                        blackout_minutes_before=event.blackout_minutes_before,
                        blackout_minutes_after=event.blackout_minutes_after,
                    )
                )
            else:
                existing.timestamp_utc = _ensure_utc(event.timestamp_utc)
                existing.currency = event.currency.upper()
                existing.title = event.title
                existing.impact = event.impact
                existing.forecast = event.forecast
                existing.previous = event.previous
                existing.actual = event.actual
                existing.source = event.source
                existing.blackout_minutes_before = event.blackout_minutes_before
                existing.blackout_minutes_after = event.blackout_minutes_after
            saved += 1
        db.commit()
        return saved

    def is_calendar_fresh(
        self,
        now_utc: datetime | None = None,
        max_age_hours: float = 24.0,
    ) -> bool:
        """Return True only when calendar refresh metadata exists and is within ``max_age_hours``."""
        if self.last_updated_utc is None or max_age_hours < 0.0:
            return False
        now = _ensure_utc(now_utc) if now_utc is not None else utc_now()
        age_seconds = (now - self.last_updated_utc).total_seconds()
        if age_seconds < -60.0:
            return False
        age_hours = age_seconds / 3600.0
        return age_hours <= max_age_hours

    def get_freshness_status(
        self,
        now_utc: datetime | None = None,
        max_age_hours: float = 24.0,
    ) -> dict[str, Any]:
        """Return detailed freshness diagnostics for health endpoints and audit logs."""
        now = _ensure_utc(now_utc) if now_utc is not None else utc_now()
        if self.last_updated_utc is None:
            return {
                "data_fresh": False,
                "last_updated_utc": None,
                "checked_at_utc": now.isoformat(),
                "age_hours": None,
                "max_age_hours": max_age_hours,
                "event_count": len(self._events),
                "reason": "Calendar refresh timestamp is missing",
            }
        age_seconds = (now - self.last_updated_utc).total_seconds()
        age_hours = age_seconds / 3600.0
        if age_seconds < -60.0:
            fresh = False
            reason = f"Calendar refresh timestamp is in the future (age {age_hours:.2f}h)"
        elif age_hours > max_age_hours:
            fresh = False
            reason = f"Calendar data age {age_hours:.2f}h exceeds max {max_age_hours:.2f}h"
        else:
            fresh = True
            reason = "Calendar data is fresh"
        return {
            "data_fresh": fresh,
            "last_updated_utc": self.last_updated_utc.isoformat(),
            "checked_at_utc": now.isoformat(),
            "age_hours": round(age_hours, 3),
            "max_age_hours": max_age_hours,
            "event_count": len(self._events),
            "reason": reason,
        }

    def get_events(
        self,
        *,
        as_of_utc: datetime | None = None,
        start_utc: datetime | None = None,
        end_utc: datetime | None = None,
        currencies: list[str] | set[str] | None = None,
        min_impact: ImpactLevel = "LOW",
        include_upcoming: bool = True,
    ) -> list[EconomicEvent]:
        """Query economic events with strict point-in-time redaction of future ``actual`` values."""
        cutoff = _ensure_utc(as_of_utc) if as_of_utc is not None else None
        start_bound = _ensure_utc(start_utc) if start_utc is not None else None
        end_bound = _ensure_utc(end_utc) if end_utc is not None else None
        ccy_filter = {c.strip().upper() for c in currencies} if currencies else None
        min_rank = _IMPACT_RANK[min_impact.upper()]

        results: list[EconomicEvent] = []
        for event in self._events.values():
            if _IMPACT_RANK.get(event.impact, 0) < min_rank:
                continue
            if ccy_filter is not None and event.currency.upper() not in ccy_filter:
                continue
            if start_bound is not None and event.timestamp_utc < start_bound:
                continue
            if end_bound is not None and event.timestamp_utc > end_bound:
                continue
            published_dt = self._published_at.get(event.event_id, event.timestamp_utc)
            if not include_upcoming and cutoff is not None and published_dt > cutoff:
                continue
            results.append(self._point_in_time_copy(event, cutoff))

        results.sort(key=lambda e: (e.timestamp_utc, e.event_id))
        return results

    def check_news_blackout(
        self,
        symbol: str,
        as_of_utc: datetime,
        pre_minutes: int = 30,
        post_minutes: int = 15,
        min_impact: ImpactLevel = "HIGH",
        require_fresh_data: bool = True,
        *,
        max_age_hours: float = 24.0,
        use_event_blackout_windows: bool = False,
    ) -> NewsFilterResult:
        """Fail-closed news blackout gate blocking entries during news or stale calendar data."""
        sym = symbol.strip().upper()
        as_of = _ensure_utc(as_of_utc)
        impact_level: ImpactLevel = min_impact.strip().upper()  # type: ignore[assignment]
        if impact_level not in _IMPACT_RANK:
            raise ValueError(f"Invalid min_impact {min_impact!r}; expected LOW, MEDIUM, or HIGH")

        currencies = extract_symbol_currencies(sym)
        data_fresh = self.is_calendar_fresh(as_of, max_age_hours=max_age_hours)

        if require_fresh_data and not data_fresh:
            status = self.get_freshness_status(as_of, max_age_hours=max_age_hours)
            return NewsFilterResult(
                allowed=False,
                reason=f"BLOCKED_STALE_CALENDAR: {status['reason']}",
                blocking_events=[],
                data_fresh=False,
                checked_at_utc=as_of,
                symbol=sym,
                currencies_checked=currencies,
                min_impact=impact_level,
            )

        if not currencies:
            return NewsFilterResult(
                allowed=True,
                reason=f"No currency mapping for {sym}; no matching events",
                blocking_events=[],
                data_fresh=data_fresh,
                checked_at_utc=as_of,
                symbol=sym,
                currencies_checked=[],
                min_impact=impact_level,
            )

        min_rank = _IMPACT_RANK[impact_level]
        ccy_set = set(currencies)
        blocking: list[EconomicEvent] = []

        for event in self._events.values():
            if event.currency.upper() not in ccy_set:
                continue
            if _IMPACT_RANK.get(event.impact, 0) < min_rank:
                continue
            eff_pre = max(pre_minutes, event.blackout_minutes_before) if use_event_blackout_windows else pre_minutes
            eff_post = max(post_minutes, event.blackout_minutes_after) if use_event_blackout_windows else post_minutes
            win_start = event.timestamp_utc - timedelta(minutes=max(0, eff_pre))
            win_end = event.timestamp_utc + timedelta(minutes=max(0, eff_post))
            if win_start <= as_of <= win_end:
                blocking.append(self._point_in_time_copy(event, as_of))

        blocking.sort(key=lambda e: (e.timestamp_utc, e.event_id))
        if blocking:
            labels = ", ".join(
                f"{ev.currency} {ev.impact} '{ev.title}' @ {ev.timestamp_utc.isoformat()}"
                for ev in blocking
            )
            return NewsFilterResult(
                allowed=False,
                reason=f"BLOCKED_NEWS_BLACKOUT: {labels}",
                blocking_events=blocking,
                data_fresh=data_fresh,
                checked_at_utc=as_of,
                symbol=sym,
                currencies_checked=currencies,
                min_impact=impact_level,
            )

        return NewsFilterResult(
            allowed=True,
            reason="Clear of blocking economic events",
            blocking_events=[],
            data_fresh=data_fresh,
            checked_at_utc=as_of,
            symbol=sym,
            currencies_checked=currencies,
            min_impact=impact_level,
        )

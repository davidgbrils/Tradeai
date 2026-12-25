"""DST-aware FX/Gold trading session, market hours, Kill Zone, and Silver Bullet engine."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal
from zoneinfo import ZoneInfo

from nexus.schemas.market import SessionInfo

UTC = timezone.utc
NY_TZ = ZoneInfo("America/New_York")
LONDON_TZ = ZoneInfo("Europe/London")
TOKYO_TZ = ZoneInfo("Asia/Tokyo")

SessionName = Literal["ASIA", "LONDON", "NEW_YORK", "LONDON_NY_OVERLAP", "OFF_HOURS"]
KillZoneName = Literal["ASIAN_RANGE", "LONDON_OPEN", "NY_AM", "LONDON_CLOSE", "NY_PM"]
SilverBulletName = Literal["SB_LONDON", "SB_NY_AM", "SB_NY_PM"]

# Local-time definitions so DST transitions resolve automatically per date.
SESSION_LOCAL_WINDOWS: dict[str, tuple[ZoneInfo, time, time]] = {
    "ASIA": (TOKYO_TZ, time(9, 0), time(18, 0)),  # 00:00-09:00 UTC
    "LONDON": (LONDON_TZ, time(8, 0), time(17, 0)),  # 08:00-17:00 GMT / 07:00-16:00 BST
    "NEW_YORK": (NY_TZ, time(8, 0), time(17, 0)),  # 13:00-22:00 EST / 12:00-21:00 EDT
}

# Standard ICT Kill Zones anchored to America/New_York local time.
KILL_ZONE_WINDOWS_NY: dict[KillZoneName, tuple[time, time]] = {
    "ASIAN_RANGE": (time(20, 0), time(0, 0)),
    "LONDON_OPEN": (time(2, 0), time(5, 0)),
    "NY_AM": (time(7, 0), time(10, 0)),
    "LONDON_CLOSE": (time(10, 0), time(12, 0)),
    "NY_PM": (time(13, 30), time(16, 0)),
}

# ICT Silver Bullet windows anchored to America/New_York local time.
SILVER_BULLET_WINDOWS_NY: dict[SilverBulletName, tuple[time, time]] = {
    "SB_LONDON": (time(3, 0), time(4, 0)),
    "SB_NY_AM": (time(10, 0), time(11, 0)),
    "SB_NY_PM": (time(14, 0), time(15, 0)),
}

# Major global FX market holidays (month, day) -> label.
FX_HOLIDAYS: dict[tuple[int, int], str] = {
    (1, 1): "NEW_YEARS_DAY",
    (12, 25): "CHRISTMAS_DAY",
}

_FX_WEEKLY_ROLLOVER_TIME = time(17, 0)  # Sunday open & Friday close in America/New_York


def _ensure_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=UTC)
    return ts.astimezone(UTC)


def _to_utc_date(value: date | datetime) -> date:
    if isinstance(value, datetime):
        return _ensure_utc(value).date()
    return value


def _local_window_to_utc(
    target_date: date,
    tz: ZoneInfo,
    start_local: time,
    end_local: time,
) -> tuple[datetime, datetime]:
    """Convert a local clock window starting on ``target_date`` into UTC bounds."""
    start_dt = datetime.combine(target_date, start_local, tzinfo=tz).astimezone(UTC)
    end_date = target_date + timedelta(days=1) if end_local <= start_local else target_date
    end_dt = datetime.combine(end_date, end_local, tzinfo=tz).astimezone(UTC)
    return start_dt, end_dt


def _time_in_window(local_t: time, start_t: time, end_t: time) -> bool:
    if start_t < end_t:
        return start_t <= local_t < end_t
    # Overnight window wrapping past midnight (e.g., 20:00 -> 00:00).
    return local_t >= start_t or local_t < end_t


@dataclass(frozen=True, slots=True)
class SessionContext:
    """Extended session diagnostics including DST-aware ICT windows and holidays."""

    timestamp_utc: datetime
    session: SessionInfo
    market_open: bool
    is_weekend: bool
    holiday_name: str | None
    active_kill_zones: list[str]
    silver_bullet_window: str | None
    ny_time_iso: str
    london_time_iso: str
    tokyo_time_iso: str
    ny_is_dst: bool
    london_is_dst: bool


class SessionEngine:
    """DST-aware trading session, holiday, Kill Zone, and Silver Bullet classifier."""

    def __init__(self, extra_holidays: dict[tuple[int, int], str] | None = None) -> None:
        self._holidays = dict(FX_HOLIDAYS)
        if extra_holidays:
            self._holidays.update(extra_holidays)

    def get_holiday_name(self, ts_utc: datetime) -> str | None:
        """Return holiday label if ``ts_utc`` falls on a major FX market holiday."""
        utc_dt = _ensure_utc(ts_utc)
        ny_dt = utc_dt.astimezone(NY_TZ)
        # Check both UTC and New York calendar dates for Christmas/New Year closures.
        for key in ((utc_dt.month, utc_dt.day), (ny_dt.month, ny_dt.day)):
            if key in self._holidays:
                return self._holidays[key]
        # Christmas Eve / New Year's Eve after 17:00 NY roll into holiday day.
        if ny_dt.time() >= _FX_WEEKLY_ROLLOVER_TIME:
            next_day = ny_dt.date() + timedelta(days=1)
            next_key = (next_day.month, next_day.day)
            if next_key in self._holidays:
                return self._holidays[next_key]
        return None

    def is_weekend(self, ts_utc: datetime) -> bool:
        """Return True during standard FX weekend closure (Fri 17:00 NY - Sun 17:00 NY)."""
        ny_dt = _ensure_utc(ts_utc).astimezone(NY_TZ)
        wd = ny_dt.weekday()  # Mon=0 .. Fri=4, Sat=5, Sun=6
        if wd == 5:
            return True
        if wd == 4 and ny_dt.time() >= _FX_WEEKLY_ROLLOVER_TIME:
            return True
        if wd == 6 and ny_dt.time() < _FX_WEEKLY_ROLLOVER_TIME:
            return True
        return False

    def is_market_open(self, ts_utc: datetime) -> bool:
        """Return True when global spot FX markets are open (excludes weekends & major holidays)."""
        utc_dt = _ensure_utc(ts_utc)
        if self.is_weekend(utc_dt):
            return False
        if self.get_holiday_name(utc_dt) is not None:
            return False
        return True

    def get_session_boundaries(
        self,
        date_utc: date | datetime,
        session_name: str,
    ) -> tuple[datetime, datetime]:
        """Return UTC ``(open_utc, close_utc)`` for a session, Kill Zone, or Silver Bullet."""
        target_date = _to_utc_date(date_utc)
        key = session_name.strip().upper()

        if key in SESSION_LOCAL_WINDOWS:
            tz, start_t, end_t = SESSION_LOCAL_WINDOWS[key]
            return _local_window_to_utc(target_date, tz, start_t, end_t)

        if key == "LONDON_NY_OVERLAP":
            lon_open, lon_close = self.get_session_boundaries(target_date, "LONDON")
            ny_open, ny_close = self.get_session_boundaries(target_date, "NEW_YORK")
            overlap_open = max(lon_open, ny_open)
            overlap_close = min(lon_close, ny_close)
            if overlap_open >= overlap_close:
                raise ValueError(f"No London/NY overlap computed for date {target_date}")
            return overlap_open, overlap_close

        if key == "OFF_HOURS":
            ny_open, ny_close = self.get_session_boundaries(target_date, "NEW_YORK")
            next_asia_open, _ = self.get_session_boundaries(target_date + timedelta(days=1), "ASIA")
            return ny_close, next_asia_open

        if key in KILL_ZONE_WINDOWS_NY:
            start_t, end_t = KILL_ZONE_WINDOWS_NY[key]  # type: ignore[index]
            return _local_window_to_utc(target_date, NY_TZ, start_t, end_t)

        if key in SILVER_BULLET_WINDOWS_NY:
            start_t, end_t = SILVER_BULLET_WINDOWS_NY[key]  # type: ignore[index]
            return _local_window_to_utc(target_date, NY_TZ, start_t, end_t)

        valid = sorted(
            [
                *SESSION_LOCAL_WINDOWS.keys(),
                "LONDON_NY_OVERLAP",
                "OFF_HOURS",
                *KILL_ZONE_WINDOWS_NY.keys(),
                *SILVER_BULLET_WINDOWS_NY.keys(),
            ]
        )
        raise ValueError(f"Unknown session_name {session_name!r}. Valid values: {valid}")

    def get_active_kill_zones(self, ts_utc: datetime) -> list[str]:
        """Return list of ICT Kill Zones active at ``ts_utc`` (empty when market closed)."""
        utc_dt = _ensure_utc(ts_utc)
        if not self.is_market_open(utc_dt):
            return []
        ny_time = utc_dt.astimezone(NY_TZ).time()
        return [
            name
            for name, (start_t, end_t) in KILL_ZONE_WINDOWS_NY.items()
            if _time_in_window(ny_time, start_t, end_t)
        ]

    def get_active_silver_bullet(self, ts_utc: datetime) -> str | None:
        """Return active ICT Silver Bullet window name at ``ts_utc``, or None."""
        utc_dt = _ensure_utc(ts_utc)
        if not self.is_market_open(utc_dt):
            return None
        ny_time = utc_dt.astimezone(NY_TZ).time()
        for name, (start_t, end_t) in SILVER_BULLET_WINDOWS_NY.items():
            if _time_in_window(ny_time, start_t, end_t):
                return name
        return None

    def _find_next_market_open(self, ts_utc: datetime) -> datetime:
        """Scan forward in 15-minute increments up to 8 days to find next FX open."""
        candidate = _ensure_utc(ts_utc).replace(second=0, microsecond=0)
        rem = candidate.minute % 15
        candidate += timedelta(minutes=(15 - rem) if rem else 15)
        for _ in range(8 * 24 * 4):
            if self.is_market_open(candidate):
                return candidate
            candidate += timedelta(minutes=15)
        return candidate

    def get_session_info(self, ts_utc: datetime) -> SessionInfo:
        """Return canonical ``SessionInfo`` schema for ``ts_utc`` (DST-aware)."""
        utc_dt = _ensure_utc(ts_utc)
        today = utc_dt.date()

        if not self.is_market_open(utc_dt):
            next_open = self._find_next_market_open(utc_dt)
            minutes = max(0, int((next_open - utc_dt).total_seconds() // 60))
            return SessionInfo(
                name="OFF_HOURS",
                is_active=False,
                open_utc=next_open.strftime("%H:%M"),
                close_utc=next_open.strftime("%H:%M"),
                minutes_to_next_change=minutes,
                liquidity_regime="LOW",
            )

        asia_open, asia_close = self.get_session_boundaries(today, "ASIA")
        lon_open, lon_close = self.get_session_boundaries(today, "LONDON")
        ny_open, ny_close = self.get_session_boundaries(today, "NEW_YORK")

        in_asia = asia_open <= utc_dt < asia_close
        in_london = lon_open <= utc_dt < lon_close
        in_ny = ny_open <= utc_dt < ny_close

        if in_london and in_ny:
            ov_open = max(lon_open, ny_open)
            ov_close = min(lon_close, ny_close)
            minutes = max(0, int((ov_close - utc_dt).total_seconds() // 60))
            return SessionInfo(
                name="LONDON_NY_OVERLAP",
                is_active=True,
                open_utc=ov_open.strftime("%H:%M"),
                close_utc=ov_close.strftime("%H:%M"),
                minutes_to_next_change=minutes,
                liquidity_regime="HIGH",
            )

        if in_london:
            next_change = ny_open if utc_dt < ny_open < lon_close else lon_close
            minutes = max(0, int((next_change - utc_dt).total_seconds() // 60))
            return SessionInfo(
                name="LONDON",
                is_active=True,
                open_utc=lon_open.strftime("%H:%M"),
                close_utc=lon_close.strftime("%H:%M"),
                minutes_to_next_change=minutes,
                liquidity_regime="HIGH",
            )

        if in_ny:
            minutes = max(0, int((ny_close - utc_dt).total_seconds() // 60))
            return SessionInfo(
                name="NEW_YORK",
                is_active=True,
                open_utc=ny_open.strftime("%H:%M"),
                close_utc=ny_close.strftime("%H:%M"),
                minutes_to_next_change=minutes,
                liquidity_regime="NORMAL",
            )

        if in_asia:
            next_change = lon_open if utc_dt < lon_open < asia_close else asia_close
            minutes = max(0, int((next_change - utc_dt).total_seconds() // 60))
            return SessionInfo(
                name="ASIA",
                is_active=True,
                open_utc=asia_open.strftime("%H:%M"),
                close_utc=asia_close.strftime("%H:%M"),
                minutes_to_next_change=minutes,
                liquidity_regime="NORMAL",
            )

        # Open market outside primary Asia/London/NY sessions (e.g., 21:00/22:00-00:00 UTC rollover).
        next_asia_open, _ = self.get_session_boundaries(today + timedelta(days=1), "ASIA")
        minutes = max(0, int((next_asia_open - utc_dt).total_seconds() // 60))
        return SessionInfo(
            name="OFF_HOURS",
            is_active=True,
            open_utc=ny_close.strftime("%H:%M"),
            close_utc=next_asia_open.strftime("%H:%M"),
            minutes_to_next_change=minutes,
            liquidity_regime="LOW",
        )

    def get_session_context(self, ts_utc: datetime) -> SessionContext:
        """Return full DST-aware session metadata, holidays, Kill Zones, and Silver Bullet."""
        utc_dt = _ensure_utc(ts_utc)
        ny_dt = utc_dt.astimezone(NY_TZ)
        lon_dt = utc_dt.astimezone(LONDON_TZ)
        tok_dt = utc_dt.astimezone(TOKYO_TZ)
        holiday = self.get_holiday_name(utc_dt)
        weekend = self.is_weekend(utc_dt)
        market_open = not weekend and holiday is None
        return SessionContext(
            timestamp_utc=utc_dt,
            session=self.get_session_info(utc_dt),
            market_open=market_open,
            is_weekend=weekend,
            holiday_name=holiday,
            active_kill_zones=self.get_active_kill_zones(utc_dt),
            silver_bullet_window=self.get_active_silver_bullet(utc_dt),
            ny_time_iso=ny_dt.isoformat(),
            london_time_iso=lon_dt.isoformat(),
            tokyo_time_iso=tok_dt.isoformat(),
            ny_is_dst=bool(ny_dt.dst()),
            london_is_dst=bool(lon_dt.dst()),
        )

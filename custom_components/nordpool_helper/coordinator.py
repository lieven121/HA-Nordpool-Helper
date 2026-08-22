"""Data coordinator for Nordpool Helper."""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.event import async_call_later, async_track_state_change_event, async_track_time_change
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator
from homeassistant.util import dt as dt_util

from .const import (
    CONF_AREA,
    CONF_EXTRA_COST_ENTITY,
    CONF_FIXED_COST_PER_KWH,
    CONF_FIXED_COST_PER_KWH_INJECTION,
    CONF_MULTIPLIER,
    CONF_MULTIPLIER_INJECTION,
    CONF_NORDPOOL_ENTRY_ID,
    CONF_RESOLUTION,
    CONF_VAT_PERCENTAGE,
    DOMAIN,
    EVENT_TOMORROW_PRICES_AVAILABLE,
    NORDPOOL_DOMAIN,
    NORDPOOL_SERVICE_GET_PRICE_INDICES,
    RESOLUTION_60,
    RETRY_INTERVAL_MINUTES,
    UPDATE_HOUR,
)

_LOGGER = logging.getLogger(__name__)


class NordpoolHelperCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator that fetches price indices from Nordpool and applies transformations."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN}_{entry.entry_id}",
            # No automatic interval — we drive our own schedule.
        )
        self.entry = entry

        self._nordpool_entry_id: str = entry.data[CONF_NORDPOOL_ENTRY_ID]
        self._area: str = entry.data[CONF_AREA]
        self._vat: float = float(entry.data[CONF_VAT_PERCENTAGE])
        self._multiplier: float = float(entry.data[CONF_MULTIPLIER])
        self._fixed_cost: float = float(entry.data[CONF_FIXED_COST_PER_KWH])
        self._multiplier_injection: float = float(entry.data.get(CONF_MULTIPLIER_INJECTION, 1.0))
        self._fixed_cost_injection: float = float(entry.data.get(CONF_FIXED_COST_PER_KWH_INJECTION, 0.0))
        self._resolution: int = int(entry.data.get(CONF_RESOLUTION, RESOLUTION_60))
        self._extra_cost_entity: str | None = entry.data.get(CONF_EXTRA_COST_ENTITY) or None

        self._tomorrow_available: bool = False
        self._raw_slots: list = []
        self._unsub_time_change: Any = None
        self._unsub_slot_tick: Any = None
        self._unsub_retry: Any = None
        self._unsub_extra_cost: Any = None

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def async_setup(self) -> None:
        """Set up the coordinator: initial fetch + schedule the 13:00 trigger."""
        await self.async_refresh()

        # Schedule a refresh every day at UPDATE_HOUR:00:00
        self._unsub_time_change = async_track_time_change(
            self.hass,
            self._handle_scheduled_update,
            hour=UPDATE_HOUR,
            minute=0,
            second=0,
        )

        # Re-evaluate the current slot at each slot boundary (e.g. :00 :15 :30 :45).
        slot_minutes = list(range(0, 60, self._resolution))
        self._unsub_slot_tick = async_track_time_change(
            self.hass,
            self._handle_slot_tick,
            minute=slot_minutes,
            second=0,
        )

        # If the first fetch came up empty — HA restarted before Nordpool was
        # ready, or it restarted after 13:00 with tomorrow still unpublished —
        # keep trying in the background.
        if self._needs_retry():
            self._schedule_retry()

        # Track state changes of the extra cost entity so prices update immediately.
        self._subscribe_extra_cost()

    @callback
    def async_teardown(self) -> None:
        """Cancel all scheduled callbacks."""
        if self._unsub_time_change:
            self._unsub_time_change()
            self._unsub_time_change = None
        if self._unsub_slot_tick:
            self._unsub_slot_tick()
            self._unsub_slot_tick = None
        if self._unsub_retry:
            self._unsub_retry()
            self._unsub_retry = None
        if self._unsub_extra_cost:
            self._unsub_extra_cost()
            self._unsub_extra_cost = None

    def update_options(self, entry: ConfigEntry) -> None:
        """Apply updated options from an options flow reload."""
        self._vat = float(entry.data[CONF_VAT_PERCENTAGE])
        self._multiplier = float(entry.data[CONF_MULTIPLIER])
        self._fixed_cost = float(entry.data[CONF_FIXED_COST_PER_KWH])
        self._multiplier_injection = float(entry.data.get(CONF_MULTIPLIER_INJECTION, 1.0))
        self._fixed_cost_injection = float(entry.data.get(CONF_FIXED_COST_PER_KWH_INJECTION, 0.0))
        self._resolution = int(entry.data.get(CONF_RESOLUTION, RESOLUTION_60))
        old_extra_cost = self._extra_cost_entity
        self._extra_cost_entity = entry.data.get(CONF_EXTRA_COST_ENTITY) or None
        if self._extra_cost_entity != old_extra_cost:
            self._subscribe_extra_cost()

    # ------------------------------------------------------------------
    # Scheduling helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _find_current_slot(slots: list, now: datetime) -> dict[str, Any] | None:
        """Return the slot covering `now`, or None."""
        return next((s for s in slots if s and s["start"] <= now <= s["end"]), None)

    @staticmethod
    def _slots_cover_tomorrow(slots: list, now: datetime) -> bool:
        """Whether `slots` holds any slot starting on tomorrow's local date."""
        tomorrow = now.date() + timedelta(days=1)
        return any(s and dt_util.as_local(s["start"]).date() == tomorrow for s in slots)

    def _needs_retry(self) -> bool:
        """Whether the retry loop should keep running.

        We retry while we have no prices at all, and — once the daily publish
        time has passed — while tomorrow's are still missing. Before
        UPDATE_HOUR a missing tomorrow is expected, so we stay quiet.
        """
        if not self._raw_slots:
            return True
        return dt_util.now().hour >= UPDATE_HOUR and not self._tomorrow_available

    @callback
    def _handle_slot_tick(self, _now: datetime) -> None:
        """Fired every resolution period — re-evaluate current slot from cached data."""
        if not self.data:
            return
        now = dt_util.now()
        prices = self.data.get("slots", [])
        prices_ct = self.data.get("slots_ct", [])

        current_slot = self._find_current_slot(prices, now)
        current_slot_ct = self._find_current_slot(prices_ct, now)

        # Past midnight, yesterday's "tomorrow" slots are simply today's, so
        # re-derive the flag from the cached slots rather than carrying a stale
        # True around until the next UPDATE_HOUR refresh.
        self._tomorrow_available = self._slots_cover_tomorrow(prices, now)

        self.async_set_updated_data({
            **self.data,
            "current_price": current_slot["price"] if current_slot else None,
            "current_price_injection": current_slot["injection_price"] if current_slot else None,
            "current_price_ct": current_slot_ct["price"] if current_slot_ct else None,
            "current_price_injection_ct": current_slot_ct["injection_price"] if current_slot_ct else None,
            "tomorrow_available": self._tomorrow_available,
            "last_updated": now,
        })

    def _subscribe_extra_cost(self) -> None:
        """Subscribe (or re-subscribe) to state changes of the extra cost entity."""
        if self._unsub_extra_cost:
            self._unsub_extra_cost()
            self._unsub_extra_cost = None
        if self._extra_cost_entity:
            self._unsub_extra_cost = async_track_state_change_event(
                self.hass,
                [self._extra_cost_entity],
                self._handle_extra_cost_change,
            )

    @callback
    def _handle_extra_cost_change(self, _event: Any) -> None:
        """Re-compute prices whenever the extra cost entity state changes."""
        self.hass.async_create_task(self._recompute_prices())

    async def _recompute_prices(self) -> None:
        """Re-apply price transformations from cached raw slots (no Nordpool re-fetch)."""
        if not self._raw_slots:
            await self.async_refresh()
            return

        now = dt_util.now()
        prices = self._transform_slots(self._raw_slots, "eur")
        prices_ct = self._transform_slots(self._raw_slots, "ct")

        current_slot = self._find_current_slot(prices, now)
        current_slot_ct = self._find_current_slot(prices_ct, now)

        self.async_set_updated_data({
            **(self.data or {}),
            "slots": prices,
            "slots_ct": prices_ct,
            "current_price": current_slot["price"] if current_slot else None,
            "current_price_injection": current_slot["injection_price"] if current_slot else None,
            "current_price_ct": current_slot_ct["price"] if current_slot_ct else None,
            "current_price_injection_ct": current_slot_ct["injection_price"] if current_slot_ct else None,
            "last_updated": now,
        })

    @callback
    def _handle_scheduled_update(self, _now: datetime) -> None:
        """Triggered every day at UPDATE_HOUR — kick off async refresh."""
        self.hass.async_create_task(self._refresh_and_maybe_retry())

    async def _refresh_and_maybe_retry(self) -> None:
        """Refresh data; if tomorrow's prices are absent, start the retry loop."""
        await self.async_refresh()
        if self._needs_retry():
            _LOGGER.debug(
                "Tomorrow's prices not yet available at %02d:00; "
                "will retry every %d minutes.",
                UPDATE_HOUR,
                RETRY_INTERVAL_MINUTES,
            )
            self._schedule_retry()

    def _schedule_retry(self) -> None:
        """Cancel any pending retry and schedule a new one."""
        if self._unsub_retry:
            self._unsub_retry()
        self._unsub_retry = async_call_later(
            self.hass,
            timedelta(minutes=RETRY_INTERVAL_MINUTES),
            self._handle_retry,
        )

    @callback
    def _handle_retry(self, _now: datetime) -> None:
        """Called after RETRY_INTERVAL_MINUTES; schedule async work."""
        self._unsub_retry = None
        self.hass.async_create_task(self._retry_fetch())

    async def _retry_fetch(self) -> None:
        """Refresh and keep retrying until tomorrow's prices are available."""
        await self.async_refresh()
        if self._needs_retry():
            _LOGGER.debug(
                "Tomorrow's prices still unavailable; retrying in %d minutes.",
                RETRY_INTERVAL_MINUTES,
            )
            self._schedule_retry()
        else:
            _LOGGER.info("Tomorrow's prices are now available.")

    # ------------------------------------------------------------------
    # Data fetching
    # ------------------------------------------------------------------

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch today's and tomorrow's prices and return transformed data.

        A missing tomorrow is a normal, expected state before the daily publish,
        so this must never raise on account of it: raising would flip
        `last_update_success` to False and take every entity unavailable.
        """
        now = dt_util.now()
        today = now.date()
        tomorrow = today + timedelta(days=1)

        today_slots = await self._fetch_slots_for_date(today)
        tomorrow_slots = await self._fetch_slots_for_date(tomorrow)

        had_tomorrow = self._tomorrow_available
        self._tomorrow_available = bool(tomorrow_slots)

        if self._tomorrow_available and not had_tomorrow:
            self.hass.bus.async_fire(
                EVENT_TOMORROW_PRICES_AVAILABLE,
                {
                    "entry_id": self.entry.entry_id,
                    "area": self._area,
                    "date": tomorrow.isoformat(),
                    "slot_count": len(tomorrow_slots),
                },
            )
            _LOGGER.info(
                "Tomorrow's prices are available for %s (%s); fired event '%s'.",
                self._area,
                tomorrow.isoformat(),
                EVENT_TOMORROW_PRICES_AVAILABLE,
            )

        combined_prices: list = []
        if today_slots:
            combined_prices.extend(today_slots)
        if tomorrow_slots:
            combined_prices.extend(tomorrow_slots)

        if not combined_prices and self._raw_slots:
            # Nothing came back this round (Nordpool unreachable, service not
            # loaded yet, ...). Keep the prices we already have rather than
            # blanking every sensor.
            _LOGGER.debug(
                "No prices returned for %s; keeping the previously cached slots.",
                today,
            )
            combined_prices = self._raw_slots

        self._raw_slots = combined_prices
        prices = self._transform_slots(combined_prices, "eur")
        prices_ct = self._transform_slots(combined_prices, "ct")

        current_slot = self._find_current_slot(prices, now)
        current_slot_ct = self._find_current_slot(prices_ct, now)

        return {
            "slots": prices,
            "slots_ct": prices_ct,
            "current_price": current_slot["price"] if current_slot else None,
            "current_price_ct": current_slot_ct["price"] if current_slot_ct else None,
            "current_price_injection": current_slot["injection_price"] if current_slot else None,
            "current_price_injection_ct": current_slot_ct["injection_price"] if current_slot_ct else None,
            "tomorrow_available": self._tomorrow_available,
            "last_updated": now,
        }


    async def _fetch_slots_for_date(self, fetch_date: date) -> list[dict[str, Any] | None] | None:
        """Call nordpool.get_price_indices_for_date and return raw (untransformed) prices."""
        try:
            response = await self.hass.services.async_call(
                NORDPOOL_DOMAIN,
                NORDPOOL_SERVICE_GET_PRICE_INDICES,
                {
                    "config_entry": self._nordpool_entry_id,
                    "date": fetch_date.isoformat(),
                    "resolution": self._resolution,
                },
                blocking=True,
                return_response=True,
            )
        except Exception as err:  # noqa: BLE001
            _LOGGER.debug("Could not fetch prices for %s: %s", fetch_date, err)
            return None

        if not response:
            return None

        slots = response.get(self._area)
        if not slots:
            _LOGGER.debug(
                "Area '%s' not found in response for %s. Available keys: %s",
                self._area,
                fetch_date,
                list(response.keys()),
            )
            return None

        return slots

    # ------------------------------------------------------------------
    # Price transformation
    # ------------------------------------------------------------------
    def _transform_slots(self, slots: list, unit: str) -> list[dict[str, Any]]:
        """Transform every usable slot, dropping the ones we cannot price."""
        return [
            transformed
            for transformed in (self._apply_transform_slot(s, unit) for s in slots)
            if transformed is not None
        ]

    def _apply_transform_slot(self, slot: dict[str, Any] | None, unit: str) -> dict[str, Any] | None:
        if not slot:
            return None

        multiplier = 100 if unit == "ct" else 1

        start = dt_util.parse_datetime(slot.get("start")) if isinstance(slot.get("start"), str) else slot.get("start")
        end = dt_util.parse_datetime(slot.get("end")) if isinstance(slot.get("end"), str) else slot.get("end")

        raw_price = slot.get("price")
        # Nordpool hands back slots with a missing or non-finite price for
        # periods it has not published yet. Skip those instead of raising and
        # taking the whole update — and with it every entity — down.
        if (
            start is None
            or end is None
            or not isinstance(raw_price, (int, float))
            or isinstance(raw_price, bool)
            or not math.isfinite(raw_price)
        ):
            _LOGGER.debug("Skipping incomplete price slot: %s", slot)
            return None

        raw_price = raw_price / 1000 #MWh to kWh
        price = self._apply_transform_price(raw_price) * multiplier
        injection_price = self._apply_transform_price_injection(raw_price) * multiplier
        
        extra_cost = self._get_extra_cost()
        toc_price = price + (extra_cost * multiplier)

        return {
            "start": start,
            "end": end,
            "price": toc_price,
            "injection_price": injection_price,
            "price_breakdown": {
                "raw_price": raw_price * multiplier,
                "transformed_price": price,
                "extra_cost": extra_cost,
            }
        }


    def _get_extra_cost(self) -> float:
        """Read the current state of the extra cost entity (€/kWh), or 0 if unset/unavailable."""
        if not self._extra_cost_entity:
            return 0.0
        state = self.hass.states.get(self._extra_cost_entity)
        if state is None or state.state in ("unavailable", "unknown"):
            return 0.0
        try:
            return float(state.state)
        except ValueError:
            _LOGGER.warning(
                "Extra cost entity '%s' has non-numeric state '%s'; using 0.",
                self._extra_cost_entity,
                state.state,
            )
            return 0.0

    def _apply_transform_price(self, price: float | None) -> float | None:
        """Apply multiplier → VAT → fixed cost to a raw price value."""
        if price is None:
            return None
        # formula: (raw_price × multiplier + fixed_cost) × (1 + VAT%/100))
        return round(
            (price * self._multiplier + self._fixed_cost) * (1 + self._vat / 100),
            6,
        )

    def _apply_transform_price_injection(self, price: float | None) -> float | None:
        """Apply injection multiplier → VAT → injection fixed cost to a raw price value."""
        if price is None:
            return None
        # formula: (raw_price × multiplier_injection + fixed_cost_injection ) × (1 + VAT%/100))
        return round(
            (price * self._multiplier_injection + self._fixed_cost_injection) * (1 + self._vat / 100),
            6,
        )

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def tomorrow_available(self) -> bool:
        """Return whether tomorrow's prices have been fetched successfully."""
        return self._tomorrow_available

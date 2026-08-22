"""Constants for the Nordpool Helper integration."""

DOMAIN = "nordpool_helper"

NORDPOOL_DOMAIN = "nordpool"
NORDPOOL_SERVICE_GET_PRICE_INDICES = "get_price_indices_for_date"

# Config entry keys
CONF_NORDPOOL_ENTRY_ID = "nordpool_entry_id"
CONF_AREA = "area"
CONF_VAT_PERCENTAGE = "vat_percentage"
CONF_MULTIPLIER = "multiplier"
CONF_FIXED_COST_PER_KWH = "fixed_cost_per_kwh"
CONF_RESOLUTION = "resolution"
CONF_MULTIPLIER_INJECTION = "multiplier_injection"
CONF_FIXED_COST_PER_KWH_INJECTION = "fixed_cost_per_kwh_injection"
CONF_EXTRA_COST_ENTITY = "extra_cost_entity"

# Supported resolutions (minutes)
RESOLUTION_15 = 15
RESOLUTION_60 = 60
RESOLUTION_OPTIONS = [RESOLUTION_15, RESOLUTION_60]

# Scheduling
UPDATE_HOUR = 13          # Fetch new (tomorrow's) prices at 13:00 local time
RETRY_INTERVAL_MINUTES = 10  # Retry interval when tomorrow's prices are not yet published

# Events
EVENT_TOMORROW_PRICES_AVAILABLE = f"{DOMAIN}_tomorrow_prices_available"

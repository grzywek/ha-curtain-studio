"""Constants for Curtain Studio for Hello Fairy (curtain_studio)."""

DOMAIN = "curtain_studio"
HF_DOMAIN = "hello_fairy_ble"

WIDTH = 20
HEIGHT = 20
PIXELS = WIDTH * HEIGHT
WARM_WHITE = 253  # found with the colour test on 2026-12-23: a warm white next to 255's cool one
OFF = 254
WHITE = 255
MAX_HUE_BYTE = 180

CONF_ADDRESS = "address"
CONF_PROFILE = "profile"

# How a curtain is connected (docs/adr/014). Entries from before have no CONF_CONNECTION and mean Bluetooth.
CONF_CONNECTION = "connection"
CONNECTION_BLUETOOTH = "bluetooth"
CONNECTION_ESPHOME = "esphome"
CONF_LIGHT = "light"  # the id of the board's light in the entity registry
CONF_FIRST_STRAND = "first_strand"
CONF_FEEDS = "feeds"
CONF_LED_BOOST = "led_boost"

PANEL_URL = "curtain-studio"
PANEL_COMPONENT = "curtain-studio-panel"
STATIC_URL = "/curtain_studio_static"

SIGNAL_STATUS = "curtain_studio_status_{}"

# Upload pacing profiles (seconds). "safe" reproduces Hello Fairy's captured timing.
PROFILES: dict[str, dict[str, float]] = {
    "safe": {"init": 0.0165, "draw": 0.25, "packet": 0.30, "process": 1.20, "commit": 0.02, "show": 0.20},
    "fast": {"init": 0.0165, "draw": 0.12, "packet": 0.12, "process": 0.45, "commit": 0.02, "show": 0.06},
    # Between fast (clean on the curtain) and turbo (curtain falls behind after ~5 pictures).
    "quick": {"init": 0.0125, "draw": 0.08, "packet": 0.08, "process": 0.30, "commit": 0.015, "show": 0.04},
    "turbo": {"init": 0.01, "draw": 0.06, "packet": 0.05, "process": 0.18, "commit": 0.01, "show": 0.02},
    "max": {"init": 0.005, "draw": 0.03, "packet": 0.02, "process": 0.06, "commit": 0.005, "show": 0.0},
}
DEFAULT_PROFILE = "safe"

# Native movement ids for the final D0 "show" packet (DIY type 3 curtains).
MOVEMENTS = {
    "still": 0,
    "up": 1,
    "down": 2,
    "left": 3,
    "right": 4,
    "blink": 5,
    "breathe": 6,
    "loop_up": 7,
    "loop_down": 8,
    "loop_left": 9,
    "loop_right": 10,
}

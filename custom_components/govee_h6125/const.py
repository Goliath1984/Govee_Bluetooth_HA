"""Constants for the Govee H6125 integration."""

DOMAIN = "govee_h6125"
CONF_LIGHTS = "light_count"
DEFAULT_LIGHTS = 50
MUSIC_PREFIX = "Music: "

BASIS_EFFECT = "Basis"
# One colour per segment, starting at the controller: green, blue, purple, orange.
BASIS_COLORS = [(98, 255, 62)] * 3 + [(43, 48, 255)] * 4 + [(139, 0, 255)] * 4 + [(255, 127, 0)] * 4

"""Haven's discrete color presets, shared by commands and state.

These mappings are not a device capability discovery result. The integration
uses SetColor with a preset ID; no continuous-Kelvin endpoint is established.
The white IDs, named colors, and pattern IDs were checked against the settings
and colorDefinitions response captured during the Homey work on 2025-05-26.
Pattern IDs establish reported names, not a verified pattern/rate write API.
"""

HAVEN_KELVIN_MAP = {
    2700: 1, 3000: 2, 3500: 3, 3700: 4,
    4000: 5, 4400: 6, 4700: 7, 5000: 8,
}

# Preserve exact older RGB inputs and display swatches for legacy-only presets.
HAVEN_RGB_MAP = {
    (255, 0, 0): 11,
    (255, 21, 0): 12,
    (255, 100, 0): 13,
    (255, 191, 0): 14,
    (255, 128, 0): 15,
    (255, 215, 0): 16,
    (255, 120, 0): 17,
    (255, 255, 0): 18,
    (191, 255, 0): 19,
    (128, 255, 0): 20,
    (0, 255, 0): 21,
    (0, 255, 128): 22,
    (64, 224, 208): 23,
    (0, 0, 255): 25,
    (127, 0, 255): 26,
    (128, 0, 128): 27,
    (230, 230, 250): 28,
    (255, 192, 203): 29,
    (255, 105, 180): 30,
}

# Exact SOLID definitions in the order shown by Haven's mobile picker.
# Provider response (2025-05-30) supplies id, rgb and orderInApp; colorIndex
# and display position are not command IDs. Keep the provider spelling Artic.
APP_STATIC_COLORS = (
    ("Red", 11, (255, 0, 0)),
    ("Fire", 12, (255, 21, 0)),
    ("Pumpkin", 13, (255, 63, 4)),
    ("Orange", 39, (255, 94, 0)),
    ("Sunset", 17, (255, 120, 0)),
    ("Merigold", 16, (255, 156, 0)),
    ("Lemon", 40, (255, 192, 0)),
    ("Yellow", 18, (255, 234, 0)),
    ("Lime", 19, (187, 255, 0)),
    ("Light Green", 20, (140, 255, 0)),
    ("Pale Green", 41, (89, 237, 2)),
    ("Apple Green", 56, (39, 214, 0)),
    ("Emerald", 42, (35, 109, 0)),
    ("Green", 21, (32, 163, 1)),
    ("Sea Foam", 22, (4, 245, 123)),
    ("Artic", 44, (23, 229, 125)),
    ("Aqua", 55, (23, 229, 168)),
    ("Sky", 45, (0, 252, 255)),
    ("Water", 46, (0, 204, 255)),
    ("Light Blue", 48, (46, 143, 253)),
    ("Sapphire", 47, (33, 127, 255)),
    ("Deep Blue", 25, (33, 96, 255)),
    ("Royal Blue", 57, (97, 65, 255)),
    ("Orchid", 50, (150, 127, 254)),
    ("Purple", 27, (166, 106, 255)),
    ("Lavender", 28, (194, 106, 255)),
    ("Lilac", 51, (236, 106, 255)),
    ("Pink", 29, (255, 0, 234)),
    ("Bubblegum", 52, (255, 0, 187)),
    ("Flamingo", 53, (237, 38, 147)),
    ("Hot Pink", 30, (255, 0, 138)),
    ("Deep Pink", 54, (255, 61, 143)),
)

# Preserve previously supported names and their IDs even when the location's
# app palette does not list them. Ocean has no verified display swatch.
HAVEN_COLOR_MAP = {name: color_id for name, color_id, _ in APP_STATIC_COLORS}
HAVEN_COLOR_MAP.update({
    "Amber": 14, "Tangerine": 15, "Turquoise": 23, "Ocean": 24, "Violet": 26,
})

APP_RGB_TO_ID = {rgb: color_id for _, color_id, rgb in APP_STATIC_COLORS}

# Read-only names for inventory and diagnostics. Pattern selection and rate
# commands require a verified contract; these IDs alone are not sufficient.
HAVEN_PATTERN_MAP = {
    "All Colors": 35, "Warm Colors": 33, "Cool Colors": 34,
    "Christmas": 36, "July 4th": 37, "Halloween": 38,
}

# Preserve the old effect: off compatibility behavior without treating these
# static colors as native patterns or changing the namespace being reset.
LEGACY_EFFECT_COLOR_IDS = frozenset({12, 17, 24})

KELVIN_BY_ID = {color_id: kelvin for kelvin, color_id in HAVEN_KELVIN_MAP.items()}
RGB_BY_ID = {color_id: rgb for rgb, color_id in HAVEN_RGB_MAP.items()}
RGB_BY_ID.update({color_id: rgb for _, color_id, rgb in APP_STATIC_COLORS})
COLOR_BY_ID = {color_id: name for name, color_id in HAVEN_COLOR_MAP.items()}
PATTERN_BY_ID = {color_id: name for name, color_id in HAVEN_PATTERN_MAP.items()}

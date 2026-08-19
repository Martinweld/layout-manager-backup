"""
Application-wide constants and configuration.
Centralize magic numbers, colors, sizes for consistency and maintenance.
"""

# Colors
COLORS = {
    'background': '#1e1e1e',
    'text': '#ffffff',
    'zone_default': '#FF6B6B',      # Default zone red
    'zone_selected': '#4ECDC4',     # Selected zone cyan
    'zone_hover': '#FFE66D',        # Hover zone yellow
    'zone_error': '#FF4444',        # Error state
    'border': '#666666',
    'grid_line': '#333333',
}

# Zone rendering
ZONE_RENDERING = {
    'border_width': 2,
    'border_width_selected': 3,
    'label_font_size': 10,
    'label_offset_x': 5,
    'label_offset_y': 20,
    'min_zone_size': 10,  # Minimum pixels for a zone to be valid
}

# UI dimensions
UI_DIMENSIONS = {
    'window_width': 1200,
    'window_height': 800,
    'layout_view_ratio': 3,      # Left panel gets 75%
    'right_panel_ratio': 1,      # Right panel gets 25%
    'button_height': 40,
}

# PDF rendering
PDF_RENDERING = {
    'zoom_factor': 2.0,  # Initial PDF render scale
    'max_zoom': 5.0,
    'min_zoom': 0.5,
    'zoom_increment': 1.1,
}

# Default layer colours by layer index (1-based). If a layer index is not
# present, zones will fall back to their own `color` property.
DEFAULT_LAYER_COLORS = {
    1: '#AEC6CF',   # Layer 1 -> pastel blue
    2: '#B2F7EF',   # Layer 2 -> pastel mint
    3: '#CDA4DE',   # Layer 3 -> pastel purple
    4: '#FFB7C5',   # Layer 4 -> pastel pink
    5: '#FFD8B1',   # Layer 5 -> pastel peach
    6: '#B5EAD7',   # Layer 6 -> pastel teal
    7: '#D7BDE2',   # Layer 7 -> pale lavender
    8: '#FFF5BA',   # Layer 8 -> pastel yellow
    9: '#FFADAD',   # Layer 9 -> pastel coral
    10: '#C1E1C1',  # Layer 10 -> pastel green
    11: '#A0C4FF',  # Layer 11 -> pastel sky blue
    12: '#FFCBF2',  # Layer 12 -> pastel magenta
    13: '#E9C7C7',  # Layer 13 -> soft rose
    14: '#B8D8D8',  # Layer 14 -> soft aqua
}

# Invisible grid / snapping
GRID = {
    'enabled': True,
    'spacing': 20,            # PDF-space snap grid size
    'snap_threshold': 10,     # Snap to grid or previous axis if within this distance
}

# Zone interaction
ZONE_INTERACTION = {
    'drag_threshold': 5,           # pixels, before drag activates
    'resize_handle_size': 8,       # pixels
    'double_click_threshold': 300, # milliseconds
}

# Debug/dev
DEBUG = {
    'show_coordinate_info': True,
    'show_zone_debug_info': False,
    'log_mouse_events': False,
}

# Quick Reference - Layout Manager Development Guide

## Start the App
```bash
python main.py
```

## File Structure Quick Lookup

| File | Purpose | When to Edit |
|------|---------|-------------|
| `main.py` | MainWindow, LayoutView | UI layout, callbacks |
| `models/coordinate_system.py` | Coordinate math | Zoom/pan features |
| `models/zone.py` | Zone data | Zone attributes |
| `managers/zone_manager.py` | Database I/O | Schema changes |
| `controllers/interaction_controller.py` | Mouse handling | New interaction modes |
| `utils/constants.py` | Configuration | Colors, sizes, thresholds |

## Common Tasks

### Add a New Zone Property
```python
# 1. Update Zone dataclass (models/zone.py)
@dataclass
class Zone:
    my_property: str = "default"

# 2. Update to_dict() and from_dict()
def to_dict(self):
    data = {...}
    data['my_property'] = self.my_property
    return data

# 3. Migration in ZoneManager._init_db() if needed
if 'my_property' not in columns:
    cursor.execute('ALTER TABLE zones ADD COLUMN my_property TEXT DEFAULT ...')
```

### Change a Color
```python
# utils/constants.py
COLORS = {
    'zone_selected': '#NEW_COLOR',  # Change here
    ...
}
```

### Adjust Interaction Thresholds
```python
# utils/constants.py
ZONE_INTERACTION = {
    'drag_threshold': 5,  # pixels before drag activates
    'resize_handle_size': 8,  # size of resize handles
}
```

### Add a New Interaction Mode
```python
# controllers/interaction_controller.py
class InteractionMode(Enum):
    NORMAL = "normal"
    DRAWING_ZONE = "drawing_zone"
    MY_NEW_MODE = "my_new_mode"  # Add here

# Then handle in on_mouse_press/on_mouse_move/on_mouse_release
def on_mouse_press(self, screen_x, screen_y, button):
    if self.mode == InteractionMode.MY_NEW_MODE:
        # Handle it
```

### Enable Zoom (Ready to Use)
```python
# In LayoutView or InteractionController
def on_scroll_wheel(self, delta):
    zoom_factor = 1.1 if delta > 0 else 0.9
    self.coordinate_mapper.set_zoom(
        self.coordinate_mapper.zoom_level * zoom_factor
    )
    self.update()  # Redraw
```

### Enable Pan (Ready to Use)
```python
# In InteractionController
def start_panning(self):
    self.mode = InteractionMode.PANNING

def on_mouse_move_while_panning(self, screen_x, screen_y):
    delta_x = screen_x - self.last_x
    delta_y = screen_y - self.last_y
    
    self.coordinate_mapper.set_pan(
        self.coordinate_mapper.pan_x + delta_x,
        self.coordinate_mapper.pan_y + delta_y
    )
```

### Query Zones from Database
```python
# Get all zones
all_zones = self.zone_manager.get_all_zones()

# Find zones at click point
zones_at_click = self.zone_manager.get_zones_at_point(pdf_x, pdf_y)

# Find zones in rectangle (useful for selection box)
zones_in_rect = self.zone_manager.get_zones_in_rect(x, y, w, h)
```

### Link Work Instructions to Zones
```python
# Add WI to zone
zone_manager.link_wi("zone_123", "WI-001")

# Remove WI from zone
zone_manager.unlink_wi("zone_123", "WI-001")

# Update zone with new WI list
zone_manager.update_zone("zone_123", wi_ids=["WI-001", "WI-002"])
```

## Debugging

### Enable Coordinate Logging
```python
# In LayoutView.__init__
self.coordinate_mapper = CoordinateMapper(
    pdf_width, pdf_height, 
    enable_debug=True  # Enable debug mode
)

# Then access debug info
if self.coordinate_mapper.debug:
    self.coordinate_mapper.debug.report()
```

### Print Zone Manager State
```python
zones = zone_manager.get_all_zones()
for zone in zones:
    print(f"{zone.name}: {zone.pdf_x}, {zone.pdf_y}, "
          f"{zone.pdf_width}x{zone.pdf_height} @ {zone.color}")
```

### Check Coordinate Transforms
```python
pdf_coords = coordinate_mapper.screen_to_pdf(screen_x, screen_y)
if pdf_coords:
    pdf_x, pdf_y = pdf_coords
    print(f"Screen {screen_x},{screen_y} → PDF {pdf_x:.1f},{pdf_y:.1f}")
else:
    print("Click outside PDF bounds")
```

## Testing Patterns

### Test Coordinate Mapper
```python
mapper = CoordinateMapper(612, 792)
mapper.set_display_params(800, 600, 533, 800)

# Test round-trip
screen = (400, 300)
pdf = mapper.screen_to_pdf(*screen)
screen_back = mapper.pdf_to_screen(*pdf)

assert abs(screen[0] - screen_back[0]) < 1
assert abs(screen[1] - screen_back[1]) < 1
```

### Test Zone Containment
```python
zone = Zone(
    zone_id="test",
    name="Test Zone",
    pdf_x=100, pdf_y=100,
    pdf_width=200, pdf_height=200,
    wi_ids=[]
)

assert zone.contains_point(150, 150)  # Inside
assert not zone.contains_point(50, 50)  # Outside
```

### Test Zone Manager
```python
manager = ZoneManager(":memory:")  # In-memory DB for testing

zone = manager.create_zone("Test", 100, 100, 200, 200)
assert zone.zone_id in manager.zones

manager.delete_zone(zone.zone_id)
assert zone.zone_id not in manager.zones
```

## Database

### Inspect Database
```bash
# View all zones
sqlite3 zones.db "SELECT zone_id, name, pdf_x, pdf_y FROM zones;"

# View WI mappings
sqlite3 zones.db "SELECT * FROM zone_wi_mapping;"

# Reset database
rm zones.db  # App will recreate on next run
```

### Schema
```sql
zones:
  - zone_id (TEXT, PRIMARY KEY)
  - name (TEXT)
  - pdf_x, pdf_y (REAL)
  - pdf_width, pdf_height (REAL)
  - color (TEXT)
  - created, last_modified (TEXT - ISO format)
  - notes (TEXT)

zone_wi_mapping:
  - zone_id (FK)
  - wi_id (TEXT)
```

## Performance Tips

1. **Rendering** - Zones are cached in memory. Only redraw when changed.
2. **Hit Testing** - `get_zones_at_point()` uses vector math, very fast.
3. **Database** - Indices on `created` and `last_modified` for sorting.
4. **PDF Loading** - Use PyMuPDF zoom matrix for quality: `Matrix(2, 2)`.

## Logging

Print statements go to console:
```python
print("[OK] Operation successful")
print("[WARN] This might be a problem")
print("[ERROR] Critical issue")
print("[INFO] User information")
```

For production, replace with proper logging:
```python
import logging
logger = logging.getLogger(__name__)
logger.info("Message")
```

## Common Errors & Fixes

| Error | Cause | Fix |
|-------|-------|-----|
| `AttributeError: 'NoneType' object` | `coordinate_mapper` is None | Call `load_pdf()` first |
| `sqlite3.OperationalError: no such table` | Database corrupted | Delete `zones.db` |
| Zone not appearing | Transform failed | Check bounds in `set_display_params()` |
| Click not detecting zone | Coordinate mismatch | Enable debug mode |

---

**Need more help?** Check [ARCHITECTURE.md](ARCHITECTURE.md) for deep dives or [REFACTORING_SUMMARY.md](REFACTORING_SUMMARY.md) for overview.

# Layout Manager Architecture Guide

## System Overview

```
MainWindow
├── LayoutView (PDF rendering + zone interaction)
│   ├── CoordinateMapper (coordinate transformations)
│   └── ZoneManager (zone storage + retrieval)
└── Right Panel
    ├── Open PDF Button
    ├── Draw Zone Button
    └── Work Instructions List
```

## Coordinate System

Three coordinate systems are in play:

### 1. **PDF Coordinates**
- Origin: (0, 0) at top-left
- Units: Points (1/72 inch), from the PDF backend
- Example: 612×792 for letter-size (8.5×11 inches)
- **Used for:** Zone storage, persistent data

### 2. **Image Coordinates**
- Origin: (0, 0) at top-left
- Units: Pixels
- Size: Varies based on PDF dimensions and zoom scale
- **Used for:** Internal transformations, rendering

### 3. **Screen Coordinates**
- Origin: (0, 0) at top-left of QWidget
- Units: Pixels
- Includes centering offset (KeepAspectRatio)
- **Used for:** Mouse events, drawing

### Transformation Flow

```
Click (Screen Coords)
    ↓ [screen_to_image]
Image Coords
    ↓ [image_to_pdf]
PDF Coords (stored in DB)
    ↓ [pdf_to_image]
Image Coords
    ↓ [image_to_screen]
Screen Coords (for drawing)
```

## CoordinateMapper Class

**Purpose:** Handle all coordinate transformations with scaling

**Key Methods:**
- `screen_to_pdf(x, y)` - Click detection
- `pdf_to_screen(x, y)` - Rendering zones
- `pdf_rect_to_screen_rect(x, y, w, h)` - Drawing zone rectangles

**Attributes to Update:**
```python
set_display_params(
    widget_width,      # Current QWidget width
    widget_height,     # Current QWidget height
    scaled_image_width,  # After KeepAspectRatio scaling
    scaled_image_height
)
```

Call this in `paintEvent()` to handle window resizing.

## Zone Management

### Data Model (Zone)

```python
Zone:
  - zone_id: Unique identifier
  - name: "Assembly Station 1"
  - pdf_x, pdf_y: Top-left corner (PDF coords)
  - pdf_width, pdf_height: Dimensions (PDF coords)
  - wi_ids: ["WI-001", "WI-002"] (linked work instructions)
  - color: "#FF6B6B" (for rendering)
  - created: ISO timestamp
```

### Storage

**SQLite Schema:**

```sql
zones:
  - zone_id (PRIMARY KEY)
  - name
  - pdf_x, pdf_y, pdf_width, pdf_height
  - color
  - created

zone_wi_mapping:
  - zone_id (FK)
  - wi_id (work instruction ID)
```

### Operations

```python
# Create
zone_manager.create_zone(name, pdf_x, pdf_y, pdf_width, pdf_height, wi_ids)

# Query
zone_manager.get_zones_at_point(pdf_x, pdf_y)  # For click detection
zone_manager.get_all_zones()                     # For rendering

# Update
zone_manager.link_wi_to_zone(zone_id, wi_id)
zone_manager.unlink_wi_from_zone(zone_id, wi_id)
zone_manager.update_zone(zone_id, name="New Name", color="#0088FF")

# Delete
zone_manager.delete_zone(zone_id)
```

## Extending for Future Features

### 1. **Zoom & Pan**

**Changes needed:**

```python
class CoordinateMapper:
    def __init__(self, pdf_width, pdf_height, zoom_level=1.0, pan_x=0, pan_y=0):
        self.zoom = zoom_level
        self.pan_x = pan_x
        self.pan_y = pan_y
    
    def screen_to_image(self, screen_x, screen_y):
        # Apply pan offset
        img_x = (screen_x - self.offset_x - self.pan_x) / self.zoom
        img_y = (screen_y - self.offset_y - self.pan_y) / self.zoom
        # ... rest of logic
```

**In LayoutView:**
```python
def wheelEvent(self, event):
    """Handle mouse wheel for zoom."""
    delta = event.angleDelta().y()
    zoom_factor = 1.1 if delta > 0 else 0.9
    self.coordinate_mapper.zoom *= zoom_factor
    self.update()

def mouseMoveEvent(self, event):
    """Handle pan during drag."""
    if self.is_panning:
        self.coordinate_mapper.pan_x += event.x() - self.last_mouse_x
        # ... etc
```

### 2. **Multi-Page PDFs**

**Changes needed:**

```python
class LayoutView:
    def __init__(self):
        self.current_page = 0
        self.pdf_document = None
    
    def load_pdf(self, path):
        self.pdf_document = open_pdf_document(path)
        self.render_page(0)
    
    def render_page(self, page_num):
        """Render specific page."""
        page = self.pdf_document.load_page(page_num)
        # ... existing logic
        self.current_page = page_num
    
    def next_page(self):
        if self.current_page < len(self.pdf_document) - 1:
            self.render_page(self.current_page + 1)
```

**ZoneManager enhancement:**
```python
class Zone:
    page_num: int = 0  # Track which page zone is on
```

### 3. **Industrial Production Tracking**

**New tables needed:**

```sql
production_sessions:
  - session_id
  - start_time
  - status (active, paused, completed)

work_performed:
  - session_id
  - zone_id
  - wi_id
  - timestamp
  - duration
  - status (pending, in_progress, completed)
```

**New class:**
```python
class ProductionTracker:
    def log_zone_interaction(self, zone_id, wi_id):
        """Log when user clicks a zone/instruction."""
        # Record in work_performed table
    
    def get_zone_statistics(self, zone_id):
        """Average time spent, interactions count, etc."""
```

## Usage Example

```python
# Initialize
zone_manager = ZoneManager("zones.db")
coordinate_mapper = CoordinateMapper(612, 792)

# Load PDF and set display params
image = load_pdf_to_qimage(...)
coordinate_mapper.set_display_params(800, 600, 533, 800)

# Handle click
def on_click(screen_x, screen_y):
    pdf_x, pdf_y = coordinate_mapper.screen_to_pdf(screen_x, screen_y)
    zones = zone_manager.get_zones_at_point(pdf_x, pdf_y)
    for zone in zones:
        print(f"Clicked {zone.name}: {zone.wi_ids}")

# Create zone by drawing
def create_zone_from_drag(start_screen, end_screen):
    start_pdf = coordinate_mapper.screen_to_pdf(*start_screen)
    end_pdf = coordinate_mapper.screen_to_pdf(*end_screen)
    
    zone = zone_manager.create_zone(
        name="New Zone",
        pdf_x=min(start_pdf[0], end_pdf[0]),
        pdf_y=min(start_pdf[1], end_pdf[1]),
        pdf_width=abs(end_pdf[0] - start_pdf[0]),
        pdf_height=abs(end_pdf[1] - start_pdf[1]),
        wi_ids=["WI-001"]
    )

# Render zones
def paint_zones(painter):
    for zone in zone_manager.get_all_zones():
        screen_rect = coordinate_mapper.pdf_rect_to_screen_rect(
            zone.pdf_x, zone.pdf_y, 
            zone.pdf_width, zone.pdf_height
        )
        painter.drawRect(*screen_rect)
```

## Error Handling Considerations

1. **Missing PDF:** Graceful fallback message
2. **Corrupted coordinates:** Validate bounds before using
3. **Out-of-bounds zones:** Clamp or ignore on render
4. **Database errors:** Catch and fallback to in-memory state
5. **Concurrent writes:** Use transaction isolation levels

## Performance Optimization

1. **Rendering:** Cache zone rectangles in screen coordinates
2. **Hit detection:** Use spatial indexing for many zones
3. **Database:** Index zone_id, created columns
4. **Memory:** Lazy-load work instruction details

## Testing Strategy

```python
# Unit tests
def test_coordinate_transformation():
    mapper = CoordinateMapper(612, 792)
    mapper.set_display_params(800, 600, 533, 800)
    
    # Click at center
    pdf_x, pdf_y = mapper.screen_to_pdf(400, 300)
    assert 200 < pdf_x < 400  # Rough center range
    
def test_zone_point_containment():
    zone = Zone(zone_id="1", name="Test", 
                pdf_x=100, pdf_y=100, 
                pdf_width=200, pdf_height=200, wi_ids=[])
    
    assert zone.contains_point(150, 150)
    assert not zone.contains_point(50, 50)
```

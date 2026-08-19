"""
Interaction controller - handles all mouse events and user interactions.

Separates interaction logic from rendering logic.
Responsibilities:
- Detect clicks, drags, hovers
- Manage zone selection and editing states
- Coordinate with ZoneManager
- Emit signals for UI updates

Does NOT handle:
- Rendering (-> LayoutView)
- Database operations (-> ZoneManager)
- Coordinate transforms (-> CoordinateMapper)
"""

from enum import Enum
from typing import Optional, Callable
from datetime import datetime
from PyQt6.QtCore import Qt
from models.zone import Zone, ZoneState
from utils.constants import GRID


class InteractionMode(Enum):
    """Current user interaction mode."""
    NORMAL = "normal"
    DRAWING_ZONE = "drawing_zone"
    EDITING_ZONE = "editing_zone"
    PLACING_TEXT = "placing_text"
    PANNING = "panning"


class ResizeHandle(Enum):
    """Which edge/corner is being resized."""
    NONE = "none"
    TOP_LEFT = "top_left"
    TOP = "top"
    TOP_RIGHT = "top_right"
    LEFT = "left"
    RIGHT = "right"
    BOTTOM_LEFT = "bottom_left"
    BOTTOM = "bottom"
    BOTTOM_RIGHT = "bottom_right"


class InteractionController:
    """
    Handles all user interactions with the layout.
    
    State machine:
    NORMAL (default)
      ├─ Click on zone -> SELECT
      ├─ Double-click zone -> EDIT
      ├─ Drag zone -> MOVE
      ├─ Drag edge -> RESIZE
      ├─ Hover on zone -> HIGHLIGHT
      └─ Click empty space -> DESELECT
    
    DRAWING_ZONE
      ├─ Drag -> PREVIEW
      └─ Release -> CREATE
    
    PANNING (future)
      └─ Drag -> MOVE VIEW
    """
    
    def __init__(self, zone_manager, coordinate_mapper):
        """
        Args:
            zone_manager: ZoneManager instance
            coordinate_mapper: CoordinateMapper instance
        """
        self.zone_manager = zone_manager
        self.coordinate_mapper = coordinate_mapper
        
        # State
        self.mode = InteractionMode.NORMAL
        self.selected_zone: Optional[Zone] = None
        self.hovered_zone: Optional[Zone] = None
        self.resize_handle = ResizeHandle.NONE
        
        # Drawing state
        self.draw_start_screen = None
        self.draw_start_pdf = None
        # Polygon drawing: list of PDF (x,y) tuples
        self.drawing_points = []
        self.pending_text_payload: Optional[dict] = None
        self.grid_enabled = GRID['enabled']
        self.grid_spacing = GRID['spacing']
        self.grid_snap_threshold = GRID['snap_threshold']
        
        # Editing state
        self.edit_start_screen = None
        self.edit_start_pdf = None
        self.edit_zone = None
        
        # Callbacks
        self.on_zone_selected: Optional[Callable[[Zone], None]] = None
        self.on_zone_deselected: Optional[Callable[[], None]] = None
        self.on_zone_created: Optional[Callable[[Zone], None]] = None
        self.on_zone_updated: Optional[Callable[[Zone], None]] = None
        self.on_text_annotation_created: Optional[Callable[[object], None]] = None
        self.on_hover_changed: Optional[Callable[[Optional[Zone]], None]] = None
    
    def on_mouse_press(self, screen_x: float, screen_y: float, button: int) -> bool:
        """
        Handle mouse press event.
        
        Args:
            screen_x, screen_y: Click position in screen coordinates
            button: Mouse button (1=left, 2=middle, 3=right)
            
        Returns:
            True if event was handled
        """
        if self.coordinate_mapper is None:
            return False

        # Convert to PDF coordinates
        pdf_coords = self.coordinate_mapper.screen_to_pdf(screen_x, screen_y)
        if pdf_coords is None:
            return False
        
        pdf_x, pdf_y = pdf_coords
        
        if self.mode == InteractionMode.DRAWING_ZONE:
            # Polygon drawing: add vertex on each left-click
            snapped_x, snapped_y = self._snap_drawing_point(pdf_x, pdf_y)

            self.drawing_points.append((snapped_x, snapped_y))
            # Store draw_start for compatibility with rectangle flow
            if not self.draw_start_screen:
                self.draw_start_screen = (screen_x, screen_y)
                self.draw_start_pdf = (snapped_x, snapped_y)
            return True

        if self.mode == InteractionMode.PLACING_TEXT:
            if not self.pending_text_payload:
                self.mode = InteractionMode.NORMAL
                return False

            if button != Qt.MouseButton.LeftButton:
                # Right-click or other button cancels placement.
                self.cancel_text_placement()
                return True

            payload = self.pending_text_payload
            annotation = self.zone_manager.create_text_annotation(
                text=payload['text'],
                pdf_x=pdf_x,
                pdf_y=pdf_y,
                layer_id=payload.get('layer_id'),
                color=payload.get('color'),
                font_family=payload.get('font_family', 'Segoe UI'),
                font_size=payload.get('font_size', 14),
                bold=payload.get('bold', True),
            )
            self.cancel_text_placement()
            if self.on_text_annotation_created:
                self.on_text_annotation_created(annotation)
            return True
        
        if self.mode == InteractionMode.NORMAL:
            # Check if clicking on existing zone
            zones_at_click = self.zone_manager.get_zones_at_point(pdf_x, pdf_y)
            
            if zones_at_click:
                # Select the topmost zone
                zone = zones_at_click[0]
                self._select_zone(zone)
                
                # Check if clicking on resize handle
                self.resize_handle = self._get_resize_handle(zone, pdf_x, pdf_y)
                
                if self.resize_handle != ResizeHandle.NONE:
                    self.mode = InteractionMode.EDITING_ZONE
                    self.edit_zone = zone
                    self.edit_start_pdf = (pdf_x, pdf_y)
                    self.edit_start_screen = (screen_x, screen_y)
                    return True
                
                # Otherwise, prepare for move
                self.mode = InteractionMode.EDITING_ZONE
                self.edit_zone = zone
                self.edit_start_pdf = (pdf_x, pdf_y)
                self.edit_start_screen = (screen_x, screen_y)
                return True
            else:
                # Click on empty space
                self._deselect_zone()
                return False
        
        return False
    
    def on_mouse_move(self, screen_x: float, screen_y: float) -> bool:
        """
        Handle mouse move event (for drag preview, hover, etc.).
        
        Returns:
            True if screen needs redraw
        """
        if self.coordinate_mapper is None:
            return False

        pdf_coords = self.coordinate_mapper.screen_to_pdf(screen_x, screen_y)
        if pdf_coords is None:
            return False
        
        pdf_x, pdf_y = pdf_coords
        
        # Update hover state
        zones_at_hover = self.zone_manager.get_zones_at_point(pdf_x, pdf_y)
        new_hover = zones_at_hover[0] if zones_at_hover else None
        
        if new_hover != self.hovered_zone:
            self.hovered_zone = new_hover
            if self.on_hover_changed:
                self.on_hover_changed(new_hover)
            return True  # Redraw for hover highlight
        
        if self.mode == InteractionMode.DRAWING_ZONE and (self.draw_start_screen or self.drawing_points):
            # Zone preview (rectangle or polygon) needs redraw
            return True
        
        if self.mode == InteractionMode.EDITING_ZONE and self.edit_zone:
            # Zone being moved/resized needs redraw
            return True
        
        return False
    
    def on_mouse_release(self, screen_x: float, screen_y: float) -> bool:
        """
        Handle mouse release event.
        
        Returns:
            True if event was handled and screen needs redraw
        """
        if self.coordinate_mapper is None:
            return False

        pdf_coords = self.coordinate_mapper.screen_to_pdf(screen_x, screen_y)
        if pdf_coords is None:
            # Outside PDF area
            if self.mode == InteractionMode.DRAWING_ZONE:
                self._cancel_zone_drawing()
            return False
        
        pdf_x, pdf_y = pdf_coords
        
        if self.mode == InteractionMode.DRAWING_ZONE and self.draw_start_pdf:
            # Rectangle-based flow: complete zone creation
            if not self.drawing_points:
                return self._complete_zone_drawing(pdf_x, pdf_y)
            # Otherwise keep collecting polygon vertices until user finishes (double-click)
            return True
        
        if self.mode == InteractionMode.EDITING_ZONE and self.edit_zone and self.edit_start_pdf:
            # Complete zone move/resize
            return self._complete_zone_edit(pdf_x, pdf_y)
        
        self.mode = InteractionMode.NORMAL
        return False
    
    def start_drawing_zone(self) -> None:
        """Enter zone drawing mode."""
        if self.selected_zone:
            self._deselect_zone()
        
        self.mode = InteractionMode.DRAWING_ZONE
        self.draw_start_screen = None
        self.draw_start_pdf = None
        self.drawing_points = []

    def start_text_placement(
        self,
        text: str,
        layer_id: Optional[str],
        color: str,
        font_family: str,
        font_size: int,
        bold: bool,
    ) -> None:
        """Enter text placement mode for one click on the PDF canvas."""
        clean_text = (text or '').strip()
        if not clean_text:
            return

        self.pending_text_payload = {
            'text': clean_text,
            'layer_id': layer_id,
            'color': color,
            'font_family': font_family,
            'font_size': int(font_size),
            'bold': bool(bold),
        }
        self.mode = InteractionMode.PLACING_TEXT

    def cancel_text_placement(self) -> None:
        """Cancel text placement mode."""
        self.pending_text_payload = None
        if self.mode == InteractionMode.PLACING_TEXT:
            self.mode = InteractionMode.NORMAL
    
    def cancel_drawing_zone(self) -> None:
        """Cancel zone drawing."""
        self._cancel_zone_drawing()
    
    def get_draw_preview_rect(self, current_screen_x: float, current_screen_y: float) -> Optional[tuple]:
        """
        Get current zone preview rectangle (for rendering).
        
        Returns:
            (screen_x, screen_y, screen_width, screen_height) or None
        """
        if self.mode != InteractionMode.DRAWING_ZONE or not self.draw_start_screen:
            return None
        
        start_x, start_y = self.draw_start_screen
        
        return (
            min(start_x, current_screen_x),
            min(start_y, current_screen_y),
            abs(current_screen_x - start_x),
            abs(current_screen_y - start_y),
        )

    def _snap_to_grid(self, value: float) -> float:
        """Snap a PDF coordinate value to the nearest grid line if within threshold."""
        grid_step = self.grid_spacing
        if grid_step <= 0:
            return value

        target = round(value / grid_step) * grid_step
        if abs(value - target) <= self.grid_snap_threshold:
            return target
        return value

    def _snap_drawing_point(self, pdf_x: float, pdf_y: float) -> tuple[float, float]:
        """Snap the new drawing point to axis alignment or grid if close."""
        if not self.grid_enabled:
            return pdf_x, pdf_y

        if not self.drawing_points:
            # Snap first point to grid only
            return self._snap_to_grid(pdf_x), self._snap_to_grid(pdf_y)

        prev_x, prev_y = self.drawing_points[-1]
        snapped_x = pdf_x
        snapped_y = pdf_y

        # Snap to previous point axis
        if abs(pdf_x - prev_x) <= self.grid_snap_threshold:
            snapped_x = prev_x
        if abs(pdf_y - prev_y) <= self.grid_snap_threshold:
            snapped_y = prev_y

        # Also snap to grid if still close after axis snap
        snapped_x = self._snap_to_grid(snapped_x)
        snapped_y = self._snap_to_grid(snapped_y)

        return snapped_x, snapped_y

    def get_polygon_preview(self, current_screen_x: float, current_screen_y: float) -> Optional[list]:
        """Return list of screen-space points for polygon preview (including current mouse)."""
        if self.mode != InteractionMode.DRAWING_ZONE or not self.drawing_points:
            return None

        if self.coordinate_mapper is None:
            return None

        pts = []
        for px, py in self.drawing_points:
            sc = self.coordinate_mapper.pdf_to_screen(px, py)
            if sc is None:
                return None
            pts.append(sc)

        # Snap preview point to grid / axis alignment using the same rules as clicks
        current_pdf = self.coordinate_mapper.screen_to_pdf(current_screen_x, current_screen_y)
        if current_pdf is not None:
            snapped_pdf = self._snap_drawing_point(current_pdf[0], current_pdf[1])
            snap_pos = self.coordinate_mapper.pdf_to_screen(snapped_pdf[0], snapped_pdf[1])
            if snap_pos is not None:
                pts.append(snap_pos)
                return pts

        pts.append((current_screen_x, current_screen_y))
        return pts

    def finish_polygon_drawing(self) -> bool:
        """Finalize polygon drawing: orthogonalize at 90° and create zone."""
        if not self.drawing_points or self.coordinate_mapper is None:
            # Nothing to finish
            self._cancel_zone_drawing()
            return False

        def needs_corner(a, b, tolerance=10.0):
            return abs(a[0] - b[0]) >= tolerance and abs(a[1] - b[1]) >= tolerance

        def choose_corner(a, b):
            ax, ay = a
            bx, by = b
            # Choose the corner that follows the dominant axis change
            if abs(bx - ax) >= abs(by - ay):
                return (bx, ay)
            return (ax, by)

        def flatten_points(points):
            cleaned = []
            for pt in points:
                if not cleaned or (abs(cleaned[-1][0] - pt[0]) > 1e-6 or abs(cleaned[-1][1] - pt[1]) > 1e-6):
                    cleaned.append(pt)
            return cleaned

        def remove_colinear(points):
            if len(points) < 3:
                return points
            result = [points[0], points[1]]
            for pt in points[2:]:
                x1, y1 = result[-2]
                x2, y2 = result[-1]
                x3, y3 = pt
                # Check colinearity with an axis-aligned tolerance
                if abs((x2 - x1) * (y3 - y2) - (y2 - y1) * (x3 - x2)) < 1e-3:
                    result[-1] = pt
                else:
                    result.append(pt)
            return result

        orth = []
        n = len(self.drawing_points)
        for i in range(n - 1):
            ax, ay = self.drawing_points[i]
            bx, by = self.drawing_points[i + 1]
            orth.append((ax, ay))
            if needs_corner((ax, ay), (bx, by)):
                corner = choose_corner((ax, ay), (bx, by))
                if corner != (ax, ay) and corner != (bx, by):
                    orth.append(corner)
        orth.append(self.drawing_points[-1])

        orth = flatten_points(orth)
        orth = remove_colinear(orth)

        if len(orth) < 3:
            # Fallback to rectangle if polygon is too small/degenerate
            self._cancel_zone_drawing()
            return False

        # Compute bounding box for compatibility fields
        xs = [p[0] for p in orth]
        ys = [p[1] for p in orth]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        width = max_x - min_x
        height = max_y - min_y

        # Create zone through manager
        zone_num = len(self.zone_manager.get_all_zones()) + 1
        zone = self.zone_manager.create_zone(
            name=f"Zone {zone_num}",
            pdf_x=min_x,
            pdf_y=min_y,
            pdf_width=width,
            pdf_height=height,
            wi_ids=[],
            points=orth,
        )

        if self.on_zone_created:
            self.on_zone_created(zone)

        self._cancel_zone_drawing()
        return True
    
    def _select_zone(self, zone: Zone) -> None:
        """Select a zone."""
        if self.selected_zone:
            self.selected_zone.set_state(ZoneState.NORMAL)
        
        self.selected_zone = zone
        zone.set_state(ZoneState.SELECTED)
        
        if self.on_zone_selected:
            self.on_zone_selected(zone)
    
    def _deselect_zone(self) -> None:
        """Deselect current zone."""
        if self.selected_zone:
            self.selected_zone.set_state(ZoneState.NORMAL)
            self.selected_zone = None
        
        if self.on_zone_deselected:
            self.on_zone_deselected()
    
    def _cancel_zone_drawing(self) -> None:
        """Cancel zone drawing mode."""
        self.mode = InteractionMode.NORMAL
        self.draw_start_screen = None
        self.draw_start_pdf = None
        self.drawing_points = []
    
    def _complete_zone_drawing(self, end_pdf_x: float, end_pdf_y: float) -> bool:
        """Complete zone creation."""
        if not self.draw_start_pdf:
            return False
        
        start_x, start_y = self.draw_start_pdf
        
        # Calculate rectangle
        rect_x = min(start_x, end_pdf_x)
        rect_y = min(start_y, end_pdf_y)
        rect_width = abs(end_pdf_x - start_x)
        rect_height = abs(end_pdf_y - start_y)
        
        # Validate minimum size
        if rect_width < 10 or rect_height < 10:
            print("[INFO] Zone too small, cancelled")
            self._cancel_zone_drawing()
            return False
        
        # Create zone
        zone_num = len(self.zone_manager.get_all_zones()) + 1
        zone = self.zone_manager.create_zone(
            name=f"Zone {zone_num}",
            pdf_x=rect_x,
            pdf_y=rect_y,
            pdf_width=rect_width,
            pdf_height=rect_height,
            wi_ids=[],
        )
        
        if self.on_zone_created:
            self.on_zone_created(zone)
        
        self._cancel_zone_drawing()
        return True
    
    def _complete_zone_edit(self, end_pdf_x: float, end_pdf_y: float) -> bool:
        """Complete zone move or resize."""
        if not self.edit_zone or not self.edit_start_pdf:
            return False

        # Snap edit endpoint to grid so drag move/resize aligns with invisible grid.
        if self.grid_enabled:
            end_pdf_x = self._snap_to_grid(end_pdf_x)
            end_pdf_y = self._snap_to_grid(end_pdf_y)
        
        start_x, start_y = self.edit_start_pdf
        delta_x = end_pdf_x - start_x
        delta_y = end_pdf_y - start_y
        
        if self.resize_handle == ResizeHandle.NONE:
            # Moving zone
            new_x = max(0.0, self.edit_zone.pdf_x + delta_x)
            new_y = max(0.0, self.edit_zone.pdf_y + delta_y)
            updated_zone = Zone(
                zone_id=self.edit_zone.zone_id,
                name=self.edit_zone.name,
                pdf_x=new_x,
                pdf_y=new_y,
                pdf_width=self.edit_zone.pdf_width,
                pdf_height=self.edit_zone.pdf_height,
                wi_ids=self.edit_zone.wi_ids.copy(),
                layer_id=self.edit_zone.layer_id,
                color=self.edit_zone.color,
                created=self.edit_zone.created,
                last_modified=datetime.now().isoformat(),
                notes=self.edit_zone.notes,
                points=[(x + (new_x - self.edit_zone.pdf_x), y + (new_y - self.edit_zone.pdf_y)) for x, y in self.edit_zone.points] if self.edit_zone.points else None,
            )
        else:
            # Resizing zone
            new_width = self.edit_zone.pdf_width
            new_height = self.edit_zone.pdf_height
            new_x = self.edit_zone.pdf_x
            new_y = self.edit_zone.pdf_y
            
            # Adjust based on which handle
            if self.resize_handle in (ResizeHandle.RIGHT, ResizeHandle.TOP_RIGHT, ResizeHandle.BOTTOM_RIGHT):
                new_width = max(10, self.edit_zone.pdf_width + delta_x)
            
            if self.resize_handle in (ResizeHandle.LEFT, ResizeHandle.TOP_LEFT, ResizeHandle.BOTTOM_LEFT):
                new_x = self.edit_zone.pdf_x + delta_x
                new_width = self.edit_zone.pdf_width - delta_x
            
            if self.resize_handle in (ResizeHandle.BOTTOM, ResizeHandle.BOTTOM_LEFT, ResizeHandle.BOTTOM_RIGHT):
                new_height = max(10, self.edit_zone.pdf_height + delta_y)
            
            if self.resize_handle in (ResizeHandle.TOP, ResizeHandle.TOP_LEFT, ResizeHandle.TOP_RIGHT):
                new_y = self.edit_zone.pdf_y + delta_y
                new_height = self.edit_zone.pdf_height - delta_y

            # Prevent negative top-left during resize
            if new_x < 0:
                new_width = self.edit_zone.pdf_width + self.edit_zone.pdf_x
                new_x = 0.0
            if new_y < 0:
                new_height = self.edit_zone.pdf_height + self.edit_zone.pdf_y
                new_y = 0.0
            
            updated_zone = Zone(
                zone_id=self.edit_zone.zone_id,
                name=self.edit_zone.name,
                pdf_x=new_x,
                pdf_y=new_y,
                pdf_width=max(10, new_width),
                pdf_height=max(10, new_height),
                wi_ids=self.edit_zone.wi_ids.copy(),
                layer_id=self.edit_zone.layer_id,
                color=self.edit_zone.color,
                created=self.edit_zone.created,
                last_modified=datetime.now().isoformat(),
                notes=self.edit_zone.notes,
                points=self.edit_zone.points.copy() if self.edit_zone.points else None,
            )
        
        # Update in manager
        self.zone_manager.update_zone(
            self.edit_zone.zone_id,
            pdf_x=updated_zone.pdf_x,
            pdf_y=updated_zone.pdf_y,
            pdf_width=updated_zone.pdf_width,
            pdf_height=updated_zone.pdf_height,
        )
        
        self.edit_zone = None
        self.mode = InteractionMode.NORMAL
        self.resize_handle = ResizeHandle.NONE
        
        if self.on_zone_updated:
            self.on_zone_updated(updated_zone)
        
        return True
    
    def _get_resize_handle(self, zone: Zone, pdf_x: float, pdf_y: float,
                          handle_size_pdf: float = 30) -> ResizeHandle:
        """
        Determine which resize handle (if any) the point is near.
        
        Args:
            zone: Zone to check
            pdf_x, pdf_y: Point in PDF coordinates
            handle_size_pdf: Size of resize handles in PDF coordinates
            
        Returns:
            ResizeHandle enum value
        """
        # Check distance from each corner and edge
        edge_threshold = handle_size_pdf
        corner_threshold = handle_size_pdf * 1.5
        
        dist_left = pdf_x - zone.pdf_x
        dist_right = (zone.pdf_x + zone.pdf_width) - pdf_x
        dist_top = pdf_y - zone.pdf_y
        dist_bottom = (zone.pdf_y + zone.pdf_height) - pdf_y
        
        # Corners (priority)
        if dist_left < corner_threshold and dist_top < corner_threshold:
            return ResizeHandle.TOP_LEFT
        if dist_right < corner_threshold and dist_top < corner_threshold:
            return ResizeHandle.TOP_RIGHT
        if dist_left < corner_threshold and dist_bottom < corner_threshold:
            return ResizeHandle.BOTTOM_LEFT
        if dist_right < corner_threshold and dist_bottom < corner_threshold:
            return ResizeHandle.BOTTOM_RIGHT
        
        # Edges
        if dist_left < edge_threshold:
            return ResizeHandle.LEFT
        if dist_right < edge_threshold:
            return ResizeHandle.RIGHT
        if dist_top < edge_threshold:
            return ResizeHandle.TOP
        if dist_bottom < edge_threshold:
            return ResizeHandle.BOTTOM
        
        return ResizeHandle.NONE

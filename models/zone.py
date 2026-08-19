"""
Zone data model.

Zones are rectangular areas on PDF layouts linked to work instructions.
Supports selection, interaction states, and metadata.
"""

from dataclasses import dataclass, field
from typing import List, Optional, Tuple
from datetime import datetime
from enum import Enum
import json


class ZoneState(Enum):
    """Visual state of a zone."""
    NORMAL = "normal"
    HOVER = "hover"
    SELECTED = "selected"
    ERROR = "error"


@dataclass
class Zone:
    """
    Immutable zone representation.
    
    All coordinates are in PDF space (canonical).
    Do NOT store screen or image coordinates.
    """
    
    # Identity
    zone_id: str
    name: str
    
    # Geometry (PDF coordinates - CANONICAL)
    pdf_x: float
    pdf_y: float
    pdf_width: float
    pdf_height: float
    
    # Relations
    wi_ids: List[str] = field(default_factory=list)  # Work instruction IDs
    layer_id: Optional[str] = None
    
    # Appearance
    color: str = "#FF6B6B"
    
    # Metadata
    created: str = field(default_factory=lambda: datetime.now().isoformat())
    last_modified: str = field(default_factory=lambda: datetime.now().isoformat())
    notes: str = ""
    
    # Internal state (NOT persisted)
    _state: ZoneState = field(default=ZoneState.NORMAL, init=False, repr=False)
    # Optional polygon points in PDF coordinates. If set, polygon defines the zone.
    points: Optional[List[Tuple[float, float]]] = field(default=None)
    
    def __post_init__(self):
        """Validate zone after creation."""
        self.validate()
    
    def validate(self) -> bool:
        """
        Validate zone properties.
        
        Returns:
            True if valid
            
        Raises:
            ValueError if invalid
        """
        errors = []
        
        if not self.zone_id or not isinstance(self.zone_id, str):
            errors.append("zone_id must be non-empty string")
        
        if not self.name or not isinstance(self.name, str):
            errors.append("name must be non-empty string")
        
        if self.pdf_width <= 0 or self.pdf_height <= 0:
            errors.append(f"Zone dimensions must be positive: {self.pdf_width}×{self.pdf_height}")
        
        if self.pdf_x < 0 or self.pdf_y < 0:
            errors.append(f"Zone position cannot be negative: ({self.pdf_x}, {self.pdf_y})")
        
        if errors:
            raise ValueError("; ".join(errors))
        
        return True
    
    def contains_point(self, pdf_x: float, pdf_y: float) -> bool:
        """
        Check if point (in PDF coords) is inside this zone.
        
        Args:
            pdf_x, pdf_y: Point in PDF coordinate space
            
        Returns:
            True if point is within zone bounds
        """
        # If polygon points are present, use point-in-polygon (ray casting)
        if self.points:
            inside = False
            n = len(self.points)
            j = n - 1
            for i in range(n):
                xi, yi = self.points[i]
                xj, yj = self.points[j]
                intersect = ((yi > pdf_y) != (yj > pdf_y)) and (
                    pdf_x < (xj - xi) * (pdf_y - yi) / (yj - yi + 1e-12) + xi
                )
                if intersect:
                    inside = not inside
                j = i
            return inside

        return (self.pdf_x <= pdf_x <= self.pdf_x + self.pdf_width and
                self.pdf_y <= pdf_y <= self.pdf_y + self.pdf_height)
    
    def contains_rect(self, other_x: float, other_y: float,
                     other_width: float, other_height: float) -> bool:
        """
        Check if another rectangle overlaps this zone.
        
        Used for selection and collision detection.
        """
        other_right = other_x + other_width
        other_bottom = other_y + other_height
        self_right = self.pdf_x + self.pdf_width
        self_bottom = self.pdf_y + self.pdf_height
        
        # AABB collision test
        return not (other_right < self.pdf_x or
                   other_x > self_right or
                   other_bottom < self.pdf_y or
                   other_y > self_bottom)
    
    def get_center(self) -> tuple:
        """Get center point of zone in PDF coordinates."""
        return (self.pdf_x + self.pdf_width / 2,
                self.pdf_y + self.pdf_height / 2)

    def get_area_points(self) -> float:
        """Return area in PDF points squared (points are 1/72 inch)."""
        return float(self.pdf_width) * float(self.pdf_height)

    def get_area_mm2(self) -> float:
        """Return approximate area in square millimetres.

        Conversion: points -> inches (pts / 72), inches -> mm (inch * 25.4)
        """
        w_in = float(self.pdf_width) / 72.0
        h_in = float(self.pdf_height) / 72.0
        # mm
        w_mm = w_in * 25.4
        h_mm = h_in * 25.4
        return w_mm * h_mm
    
    def get_bounds(self) -> tuple:
        """Get bounding box: (min_x, min_y, max_x, max_y)"""
        return (self.pdf_x, self.pdf_y,
                self.pdf_x + self.pdf_width,
                self.pdf_y + self.pdf_height)
    
    def move(self, delta_x: float, delta_y: float) -> 'Zone':
        """
        Create new zone with moved position.
        
        Args:
            delta_x, delta_y: Movement offset in PDF coordinates
            
        Returns:
            New Zone instance (original unchanged)
        """
        return Zone(
            zone_id=self.zone_id,
            name=self.name,
            pdf_x=self.pdf_x + delta_x,
            pdf_y=self.pdf_y + delta_y,
            pdf_width=self.pdf_width,
            pdf_height=self.pdf_height,
            wi_ids=self.wi_ids.copy(),
            layer_id=self.layer_id,
            color=self.color,
            created=self.created,
            last_modified=datetime.now().isoformat(),
            notes=self.notes,
            points=[(x + delta_x, y + delta_y) for x, y in self.points] if self.points else None,
        )
    
    def resize(self, new_width: float, new_height: float) -> 'Zone':
        """
        Create new zone with different size.
        
        Args:
            new_width, new_height: New dimensions in PDF coordinates
            
        Returns:
            New Zone instance
        """
        if new_width <= 0 or new_height <= 0:
            raise ValueError("Width and height must be positive")
        
        return Zone(
            zone_id=self.zone_id,
            name=self.name,
            pdf_x=self.pdf_x,
            pdf_y=self.pdf_y,
            pdf_width=new_width,
            pdf_height=new_height,
            wi_ids=self.wi_ids.copy(),
            layer_id=self.layer_id,
            color=self.color,
            created=self.created,
            last_modified=datetime.now().isoformat(),
            notes=self.notes,
            points=self.points.copy() if self.points else None,
        )
    
    def set_state(self, state: ZoneState) -> None:
        """Set visual state (not persisted)."""
        self._state = state
    
    def get_state(self) -> ZoneState:
        """Get current visual state."""
        return self._state
    
    def to_dict(self) -> dict:
        """
        Serialize to dictionary for storage.
        
        Note: _state is NOT included (UI-only state)
        """
        data = {
            'zone_id': self.zone_id,
            'name': self.name,
            'pdf_x': self.pdf_x,
            'pdf_y': self.pdf_y,
            'pdf_width': self.pdf_width,
            'pdf_height': self.pdf_height,
            'wi_ids': ','.join(self.wi_ids),  # CSV for SQLite
            'layer_id': self.layer_id,
            'color': self.color,
            'created': self.created,
            'last_modified': self.last_modified,
            'notes': self.notes,
        }

        if self.points:
            data['points'] = json.dumps(self.points)

        return data
    
    @staticmethod
    def from_dict(data: dict) -> 'Zone':
        """Deserialize from dictionary."""
        points = None
        if data.get('points'):
            try:
                if isinstance(data['points'], str):
                    points = json.loads(data['points'])
                elif isinstance(data['points'], list):
                    points = data['points']
            except Exception:
                points = None

        return Zone(
            zone_id=data['zone_id'],
            name=data['name'],
            pdf_x=float(data.get('pdf_x', 0)),
            pdf_y=float(data.get('pdf_y', 0)),
            pdf_width=float(data.get('pdf_width', 1)),
            pdf_height=float(data.get('pdf_height', 1)),
            wi_ids=data['wi_ids'].split(',') if data.get('wi_ids') else [],
            layer_id=data.get('layer_id'),
            color=data.get('color', '#FF6B6B'),
            created=data.get('created', datetime.now().isoformat()),
            last_modified=data.get('last_modified', datetime.now().isoformat()),
            notes=data.get('notes', ''),
            points=points,
        )


@dataclass
class TextAnnotation:
    annotation_id: str
    text: str
    pdf_x: float
    pdf_y: float
    layer_id: Optional[str] = None
    color: str = "#FFFFFF"
    font_family: str = "Segoe UI"
    font_size: int = 14
    bold: bool = True
    hyperlink: Optional[str] = None
    shortcut: Optional[str] = None
    created: str = field(default_factory=lambda: datetime.now().isoformat())
    last_modified: str = field(default_factory=lambda: datetime.now().isoformat())

    def to_dict(self) -> dict:
        return {
            'annotation_id': self.annotation_id,
            'text': self.text,
            'pdf_x': self.pdf_x,
            'pdf_y': self.pdf_y,
            'layer_id': self.layer_id,
            'color': self.color,
            'font_family': self.font_family,
            'font_size': self.font_size,
            'bold': int(self.bold),
            'hyperlink': self.hyperlink,
            'shortcut': self.shortcut,
            'created': self.created,
            'last_modified': self.last_modified,
        }

    @staticmethod
    def from_dict(data: dict) -> 'TextAnnotation':
        return TextAnnotation(
            annotation_id=data['annotation_id'],
            text=data.get('text', ''),
            pdf_x=float(data.get('pdf_x', 0)),
            pdf_y=float(data.get('pdf_y', 0)),
            layer_id=data.get('layer_id'),
            color=data.get('color', '#FFFFFF'),
            font_family=data.get('font_family', 'Segoe UI'),
            font_size=int(data.get('font_size', 14)),
            bold=bool(int(data.get('bold', 1))),
            hyperlink=data.get('hyperlink') or None,
            shortcut=data.get('shortcut') or None,
            created=data.get('created', datetime.now().isoformat()),
            last_modified=data.get('last_modified', datetime.now().isoformat()),
        )

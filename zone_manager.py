"""
Zone data model and management system.

Zones are rectangular areas on the PDF layout that link to work instructions.
Each zone stores:
- Unique ID
- Name/description
- Rectangle in PDF coordinates (x, y, width, height)
- List of linked work instruction IDs
- Metadata (color, created date, etc.)
"""

from dataclasses import dataclass
from typing import List, Dict
import sqlite3
from datetime import datetime


@dataclass
class Zone:
    """In-memory representation of a zone."""
    zone_id: str
    name: str
    pdf_x: float
    pdf_y: float
    pdf_width: float
    pdf_height: float
    wi_ids: List[str]  # Work instruction IDs linked to this zone
    color: str = "#FF6B6B"  # Default red
    created: str = None
    
    def __post_init__(self):
        if self.created is None:
            self.created = datetime.now().isoformat()
    
    def contains_point(self, pdf_x, pdf_y):
        """Check if a point (in PDF coords) is inside this zone."""
        return (self.pdf_x <= pdf_x <= self.pdf_x + self.pdf_width and
                self.pdf_y <= pdf_y <= self.pdf_y + self.pdf_height)
    
    def to_dict(self):
        """Serialize to dictionary for storage."""
        return {
            'zone_id': self.zone_id,
            'name': self.name,
            'pdf_x': self.pdf_x,
            'pdf_y': self.pdf_y,
            'pdf_width': self.pdf_width,
            'pdf_height': self.pdf_height,
            'wi_ids': ','.join(self.wi_ids),  # Store as CSV for SQLite
            'color': self.color,
            'created': self.created,
        }


class ZoneManager:
    """
    Manages zone creation, storage, and retrieval.
    
    Architecture note:
    - Uses SQLite for persistence
    - In-memory cache for fast lookups during rendering
    - Supports observer pattern for UI updates
    """
    
    def __init__(self, db_path: str):
        """
        Args:
            db_path: Path to SQLite database file
        """
        self.db_path = db_path
        self.zones: Dict[str, Zone] = {}  # In-memory cache
        self.observers = []  # For UI updates
        self._init_db()
        self._load_all_zones()
    
    def _init_db(self):
        """Create database tables if they don't exist."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Zones table
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS zones (
                zone_id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                pdf_x REAL NOT NULL,
                pdf_y REAL NOT NULL,
                pdf_width REAL NOT NULL,
                pdf_height REAL NOT NULL,
                color TEXT DEFAULT '#FF6B6B',
                created TEXT NOT NULL
            )
        ''')
        
        # Zone-to-WI mapping table (many-to-many)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS zone_wi_mapping (
                zone_id TEXT NOT NULL,
                wi_id TEXT NOT NULL,
                PRIMARY KEY (zone_id, wi_id),
                FOREIGN KEY (zone_id) REFERENCES zones(zone_id) ON DELETE CASCADE
            )
        ''')
        
        conn.commit()
        conn.close()
    
    def create_zone(self, name: str, pdf_x: float, pdf_y: float, 
                   pdf_width: float, pdf_height: float, wi_ids: List[str] = None) -> Zone:
        """
        Create a new zone.
        
        Args:
            name: Zone name (e.g., "Assembly Station 1")
            pdf_x, pdf_y: Top-left corner in PDF coordinates
            pdf_width, pdf_height: Zone dimensions
            wi_ids: List of work instruction IDs to link
            
        Returns:
            Created Zone object
        """
        if wi_ids is None:
            wi_ids = []
        
        # Generate unique ID
        zone_id = f"zone_{datetime.now().timestamp()}"
        
        zone = Zone(
            zone_id=zone_id,
            name=name,
            pdf_x=pdf_x,
            pdf_y=pdf_y,
            pdf_width=pdf_width,
            pdf_height=pdf_height,
            wi_ids=wi_ids
        )
        
        # Save to database
        self._save_zone(zone)
        
        # Cache in memory
        self.zones[zone_id] = zone
        
        # Notify observers
        self._notify_observers('zone_created', zone)
        
        return zone
    
    def _save_zone(self, zone: Zone):
        """Save zone to database."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('''
            INSERT OR REPLACE INTO zones 
            (zone_id, name, pdf_x, pdf_y, pdf_width, pdf_height, color, created)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        ''', (zone.zone_id, zone.name, zone.pdf_x, zone.pdf_y, 
              zone.pdf_width, zone.pdf_height, zone.color, zone.created))
        
        # Clear existing WI mappings for this zone
        cursor.execute('DELETE FROM zone_wi_mapping WHERE zone_id = ?', (zone.zone_id,))
        
        # Insert new WI mappings
        for wi_id in zone.wi_ids:
            cursor.execute('''
                INSERT INTO zone_wi_mapping (zone_id, wi_id)
                VALUES (?, ?)
            ''', (zone.zone_id, wi_id))
        
        conn.commit()
        conn.close()
    
    def get_zone(self, zone_id: str) -> Zone:
        """Retrieve a zone by ID."""
        return self.zones.get(zone_id)
    
    def get_all_zones(self) -> List[Zone]:
        """Get all zones."""
        return list(self.zones.values())
    
    def get_zones_at_point(self, pdf_x: float, pdf_y: float) -> List[Zone]:
        """
        Find all zones containing a point (for click detection).
        
        Args:
            pdf_x, pdf_y: Point in PDF coordinates
            
        Returns:
            List of zones containing the point
        """
        return [z for z in self.zones.values() if z.contains_point(pdf_x, pdf_y)]
    
    def update_zone(self, zone_id: str, **kwargs):
        """
        Update zone properties.
        
        Args:
            zone_id: Zone to update
            **kwargs: Properties to update (name, pdf_x, pdf_y, etc.)
        """
        zone = self.zones.get(zone_id)
        if not zone:
            return False
        
        for key, value in kwargs.items():
            if hasattr(zone, key):
                setattr(zone, key, value)
        
        self._save_zone(zone)
        self._notify_observers('zone_updated', zone)
        return True
    
    def delete_zone(self, zone_id: str):
        """Delete a zone."""
        if zone_id not in self.zones:
            return False
        
        zone = self.zones[zone_id]
        
        # Delete from database
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('DELETE FROM zones WHERE zone_id = ?', (zone_id,))
        conn.commit()
        conn.close()
        
        # Remove from memory
        del self.zones[zone_id]
        
        self._notify_observers('zone_deleted', zone)
        return True
    
    def link_wi_to_zone(self, zone_id: str, wi_id: str):
        """Link a work instruction to a zone."""
        zone = self.zones.get(zone_id)
        if not zone or wi_id in zone.wi_ids:
            return False
        
        zone.wi_ids.append(wi_id)
        self._save_zone(zone)
        self._notify_observers('zone_updated', zone)
        return True
    
    def unlink_wi_from_zone(self, zone_id: str, wi_id: str):
        """Unlink a work instruction from a zone."""
        zone = self.zones.get(zone_id)
        if not zone or wi_id not in zone.wi_ids:
            return False
        
        zone.wi_ids.remove(wi_id)
        self._save_zone(zone)
        self._notify_observers('zone_updated', zone)
        return True
    
    def _load_all_zones(self):
        """Load all zones from database into memory."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM zones')
        for row in cursor.fetchall():
            zone_id, name, pdf_x, pdf_y, pdf_width, pdf_height, color, created = row
            
            # Load WI mappings
            cursor.execute('SELECT wi_id FROM zone_wi_mapping WHERE zone_id = ?', (zone_id,))
            wi_ids = [r[0] for r in cursor.fetchall()]
            
            zone = Zone(
                zone_id=zone_id,
                name=name,
                pdf_x=pdf_x,
                pdf_y=pdf_y,
                pdf_width=pdf_width,
                pdf_height=pdf_height,
                wi_ids=wi_ids,
                color=color,
                created=created
            )
            
            self.zones[zone_id] = zone
        
        conn.close()
    
    def add_observer(self, callback):
        """
        Register callback for zone changes.
        
        Callback signature: callback(event_type, zone)
        Event types: 'zone_created', 'zone_updated', 'zone_deleted'
        """
        self.observers.append(callback)
    
    def _notify_observers(self, event_type: str, zone: Zone):
        """Notify all observers of changes."""
        for observer in self.observers:
            observer(event_type, zone)

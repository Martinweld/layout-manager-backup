"""
Zone manager - refactored with production-grade architecture.

Responsibilities:
- ONLY database operations
- Zone state management (but not visual state)
- Observer notifications

Does NOT handle:
- Mouse events (-> InteractionController)
- Rendering (-> LayoutView)
- Coordinate transforms (-> CoordinateMapper)
"""

from typing import Any, List, Dict, Optional
import sqlite3
from datetime import datetime
from models.zone import Zone, ZoneState, TextAnnotation
import json
import re
from html import unescape
from utils.constants import DEFAULT_LAYER_COLORS


class ZoneManager:
    """
    Manages zone persistence and retrieval.
    
    Data flow:
    - InteractionController detects clicks/drags
    - Calls ZoneManager methods
    - ZoneManager updates database and in-memory cache
    - Notifies observers of changes
    - LayoutView redraws on change notification
    """
    
    def __init__(self, db_path: str):
        """
        Args:
            db_path: Path to SQLite database
        """
        self.db_path = db_path
        self.zones: Dict[str, Zone] = {}  # In-memory cache
        self.layers: Dict[str, Dict] = {}  # In-memory layer cache {layer_id: {name, description, created}}
        self.zone_layer_colors: Dict[str, Dict[str, str]] = {}  # {zone_id: {layer_id: color}}
        self.zone_layer_texts: Dict[str, Dict[str, str]] = {}  # {zone_id: {layer_id: text}}
        self.zone_layer_text_meta: Dict[str, Dict[str, Dict[str, Optional[str]]]] = {}  # {zone_id: {layer_id: {hyperlink, shortcut}}}
        self.text_annotations: Dict[str, TextAnnotation] = {}  # {annotation_id: annotation}
        self.active_layer_id: Optional[str] = None  # Currently selected layer
        self.observers = []
        
        self._init_db()
        self._load_all_layers()
        self._load_all_zones()
        self._load_all_text_annotations()
        
        # Set active layer to first layer if any exist, otherwise create default
        if not self.layers:
            self.create_layer("Home", "Default layer")
        if self.layers and not self.active_layer_id:
            self.active_layer_id = list(self.layers.keys())[0]

        self._ensure_zone_layer_assignments()
    
    def _init_db(self):
        """Create database schema."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Check if main zones table exists
        cursor.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='zones'"
        )
        table_exists = cursor.fetchone() is not None
        
        if not table_exists:
            # Create new schema
            cursor.execute('''
                CREATE TABLE zones (
                    zone_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    pdf_x REAL NOT NULL,
                    pdf_y REAL NOT NULL,
                    pdf_width REAL NOT NULL,
                    pdf_height REAL NOT NULL,
                    layer_id TEXT DEFAULT NULL,
                    color TEXT DEFAULT '#FF6B6B',
                    created TEXT NOT NULL,
                    last_modified TEXT NOT NULL,
                    notes TEXT DEFAULT '',
                    points TEXT DEFAULT NULL
                )
            ''')
            
            cursor.execute('''
                CREATE TABLE zone_wi_mapping (
                    zone_id TEXT NOT NULL,
                    wi_id TEXT NOT NULL,
                    PRIMARY KEY (zone_id, wi_id),
                    FOREIGN KEY (zone_id) REFERENCES zones(zone_id) ON DELETE CASCADE
                )
            ''')
            
            cursor.execute('''
                CREATE TABLE layers (
                    layer_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    created TEXT NOT NULL,
                    color TEXT DEFAULT NULL,
                    position INTEGER NOT NULL DEFAULT 0
                )
            ''')
            
            cursor.execute('''
                CREATE TABLE zone_layer_colors (
                    zone_id TEXT NOT NULL,
                    layer_id TEXT NOT NULL,
                    color TEXT NOT NULL,
                    PRIMARY KEY (zone_id, layer_id),
                    FOREIGN KEY (zone_id) REFERENCES zones(zone_id) ON DELETE CASCADE,
                    FOREIGN KEY (layer_id) REFERENCES layers(layer_id) ON DELETE CASCADE
                )
            ''')
            cursor.execute('''
                CREATE TABLE zone_layer_text (
                    zone_id TEXT NOT NULL,
                    layer_id TEXT NOT NULL,
                    text TEXT DEFAULT '',
                    hyperlink TEXT DEFAULT NULL,
                    shortcut TEXT DEFAULT NULL,
                    PRIMARY KEY (zone_id, layer_id),
                    FOREIGN KEY (zone_id) REFERENCES zones(zone_id) ON DELETE CASCADE,
                    FOREIGN KEY (layer_id) REFERENCES layers(layer_id) ON DELETE CASCADE
                )
            ''')

            cursor.execute('''
                CREATE TABLE text_annotations (
                    annotation_id TEXT PRIMARY KEY,
                    text TEXT NOT NULL,
                    pdf_x REAL NOT NULL,
                    pdf_y REAL NOT NULL,
                    layer_id TEXT DEFAULT NULL,
                    color TEXT DEFAULT '#FFFFFF',
                    font_family TEXT DEFAULT 'Segoe UI',
                    font_size INTEGER DEFAULT 14,
                    bold INTEGER DEFAULT 1,
                    hyperlink TEXT DEFAULT NULL,
                    shortcut TEXT DEFAULT NULL,
                    created TEXT NOT NULL,
                    last_modified TEXT NOT NULL,
                    FOREIGN KEY (layer_id) REFERENCES layers(layer_id) ON DELETE SET NULL
                )
            ''')
            
            cursor.execute('CREATE INDEX idx_zones_created ON zones(created)')
            cursor.execute('CREATE INDEX idx_zones_modified ON zones(last_modified)')
            cursor.execute('CREATE INDEX idx_zone_layer_colors ON zone_layer_colors(layer_id)')
        else:
            # Migrate existing schema
            try:
                cursor.execute("PRAGMA table_info(zones)")
                columns = [row[1] for row in cursor.fetchall()]
                
                # Add missing columns if needed
                if 'last_modified' not in columns:
                    now = datetime.now().isoformat()
                    cursor.execute(f'ALTER TABLE zones ADD COLUMN last_modified TEXT DEFAULT \'{now}\'')
                
                if 'notes' not in columns:
                    cursor.execute('ALTER TABLE zones ADD COLUMN notes TEXT DEFAULT \'\'')

                if 'points' not in columns:
                    cursor.execute('ALTER TABLE zones ADD COLUMN points TEXT DEFAULT NULL')
                if 'layer_id' not in columns:
                    cursor.execute('ALTER TABLE zones ADD COLUMN layer_id TEXT DEFAULT NULL')
                
                # Create layers table if it doesn't exist
                cursor.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='layers'"
                )
                if not cursor.fetchone():
                    cursor.execute('''
                        CREATE TABLE layers (
                            layer_id TEXT PRIMARY KEY,
                            name TEXT NOT NULL,
                            description TEXT DEFAULT '',
                            created TEXT NOT NULL,
                            color TEXT DEFAULT NULL
                        )
                    ''')
                
                # Create zone_layer_colors table if it doesn't exist
                cursor.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='zone_layer_colors'"
                )
                if not cursor.fetchone():
                    cursor.execute('''
                        CREATE TABLE zone_layer_colors (
                            zone_id TEXT NOT NULL,
                            layer_id TEXT NOT NULL,
                            color TEXT NOT NULL,
                            PRIMARY KEY (zone_id, layer_id),
                            FOREIGN KEY (zone_id) REFERENCES zones(zone_id) ON DELETE CASCADE,
                            FOREIGN KEY (layer_id) REFERENCES layers(layer_id) ON DELETE CASCADE
                        )
                    ''')
                    cursor.execute('CREATE INDEX idx_zone_layer_colors ON zone_layer_colors(layer_id)')

                cursor.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='zone_layer_text'"
                )
                if not cursor.fetchone():
                    cursor.execute('''
                        CREATE TABLE zone_layer_text (
                            zone_id TEXT NOT NULL,
                            layer_id TEXT NOT NULL,
                            text TEXT DEFAULT '',
                            hyperlink TEXT DEFAULT NULL,
                            shortcut TEXT DEFAULT NULL,
                            PRIMARY KEY (zone_id, layer_id),
                            FOREIGN KEY (zone_id) REFERENCES zones(zone_id) ON DELETE CASCADE,
                            FOREIGN KEY (layer_id) REFERENCES layers(layer_id) ON DELETE CASCADE
                        )
                    ''')
                else:
                    cursor.execute("PRAGMA table_info(zone_layer_text)")
                    text_cols = [row[1] for row in cursor.fetchall()]
                    if 'hyperlink' not in text_cols:
                        cursor.execute('ALTER TABLE zone_layer_text ADD COLUMN hyperlink TEXT DEFAULT NULL')
                    if 'shortcut' not in text_cols:
                        cursor.execute('ALTER TABLE zone_layer_text ADD COLUMN shortcut TEXT DEFAULT NULL')

                cursor.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name='text_annotations'"
                )
                if not cursor.fetchone():
                    cursor.execute('''
                        CREATE TABLE text_annotations (
                            annotation_id TEXT PRIMARY KEY,
                            text TEXT NOT NULL,
                            pdf_x REAL NOT NULL,
                            pdf_y REAL NOT NULL,
                            layer_id TEXT DEFAULT NULL,
                            color TEXT DEFAULT '#FFFFFF',
                            font_family TEXT DEFAULT 'Segoe UI',
                            font_size INTEGER DEFAULT 14,
                            bold INTEGER DEFAULT 1,
                            hyperlink TEXT DEFAULT NULL,
                            shortcut TEXT DEFAULT NULL,
                            created TEXT NOT NULL,
                            last_modified TEXT NOT NULL,
                            FOREIGN KEY (layer_id) REFERENCES layers(layer_id) ON DELETE SET NULL
                        )
                    ''')

                cursor.execute("PRAGMA table_info(text_annotations)")
                text_annotation_columns = [row[1] for row in cursor.fetchall()]
                if 'hyperlink' not in text_annotation_columns:
                    cursor.execute('ALTER TABLE text_annotations ADD COLUMN hyperlink TEXT DEFAULT NULL')
                if 'shortcut' not in text_annotation_columns:
                    cursor.execute('ALTER TABLE text_annotations ADD COLUMN shortcut TEXT DEFAULT NULL')
                
                # Ensure indices exist
                cursor.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_zones_created'"
                )
                if not cursor.fetchone():
                    try:
                        cursor.execute('CREATE INDEX idx_zones_created ON zones(created)')
                    except sqlite3.OperationalError:
                        pass  # Index might already exist
                
                cursor.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' AND name='idx_zones_modified'"
                )
                if not cursor.fetchone():
                    try:
                        cursor.execute('CREATE INDEX idx_zones_modified ON zones(last_modified)')
                    except sqlite3.OperationalError:
                        pass

                # Add color column to layers table if missing (migration path)
                try:
                    cursor.execute("PRAGMA table_info(layers)")
                    layer_cols = [r[1] for r in cursor.fetchall()]
                    if 'color' not in layer_cols:
                        cursor.execute("ALTER TABLE layers ADD COLUMN color TEXT DEFAULT NULL")
                    if 'position' not in layer_cols:
                        cursor.execute("ALTER TABLE layers ADD COLUMN position INTEGER DEFAULT 0")
                        cursor.execute('SELECT layer_id FROM layers ORDER BY created')
                        for pos, (layer_id,) in enumerate(cursor.fetchall()):
                            cursor.execute(
                                'UPDATE layers SET position = ? WHERE layer_id = ?',
                                (pos, layer_id)
                            )
                except sqlite3.OperationalError:
                    pass
                
            except sqlite3.OperationalError as e:
                print(f"[WARN] Schema migration issue: {e}")
        
        conn.commit()
        conn.close()

    def _ensure_zone_layer_assignments(self) -> None:
        """Assign legacy zones to a default layer when no layer_id is present."""
        if not self.layers:
            return

        default_layer = self.active_layer_id or list(self.layers.keys())[0]
        for zone in self.zones.values():
            if zone.layer_id is None:
                self.update_zone(zone.zone_id, layer_id=default_layer)

    def create_zone(self, name: str, pdf_x: float, pdf_y: float,
                   pdf_width: float, pdf_height: float,
                   wi_ids: List[str] = None,
                   color: str = "#FF6B6B",
                   points: List[tuple] = None,
                   layer_id: Optional[str] = None) -> Zone:
        """
        Create a new zone.
        
        Args:
            name: Zone display name
            pdf_x, pdf_y: Top-left corner in PDF coordinates
            pdf_width, pdf_height: Dimensions
            wi_ids: Work instruction IDs to link (optional)
            color: Hex color for rendering
            layer_id: Layer assignment for this zone
            
        Returns:
            Created Zone object
            
        Raises:
            ValueError if zone is invalid
        """
        if wi_ids is None:
            wi_ids = []
        
        if layer_id is None:
            layer_id = self.active_layer_id
            if layer_id is None and self.layers:
                layer_id = list(self.layers.keys())[0]
        
        # Generate unique ID
        zone_id = f"zone_{datetime.now().timestamp()}"
        
        # Create and validate
        zone = Zone(
            zone_id=zone_id,
            name=name,
            pdf_x=pdf_x,
            pdf_y=pdf_y,
            pdf_width=pdf_width,
            pdf_height=pdf_height,
            wi_ids=wi_ids,
            color=color,
            points=points,
            layer_id=layer_id,
        )
        
        # Persist
        self._save_zone(zone)
        self.zones[zone_id] = zone
        
        # Assign colour to each existing layer. Uses DEFAULT_LAYER_COLORS
        # to map by 1-based layer index; otherwise falls back to provided color.
        for idx, existing_layer_id in enumerate(self.layers.keys(), start=1):
            assigned = DEFAULT_LAYER_COLORS.get(idx, color)
            self.set_zone_color_for_layer(zone_id, existing_layer_id, assigned)
        
        # Notify
        self._notify_observers('zone_created', zone)
        
        return zone
    
    def update_zone(self, zone_id: str, **kwargs) -> bool:
        """
        Update zone properties.
        
        Args:
            zone_id: Zone to update
            **kwargs: Properties (name, pdf_x, pdf_y, pdf_width, pdf_height, wi_ids, color, notes)
            
        Returns:
            True if successful
        """
        zone = self.zones.get(zone_id)
        if not zone:
            return False
        
        # Create updated zone (immutable pattern)
        update_dict = zone.to_dict()
        update_dict.update(kwargs)
        update_dict['last_modified'] = datetime.now().isoformat()
        
        # Create new instance
        updated_zone = Zone.from_dict(update_dict)
        
        # Persist and cache
        self._save_zone(updated_zone)
        self.zones[zone_id] = updated_zone
        
        self._notify_observers('zone_updated', updated_zone)
        return True

    def move_zone_to_layer(self, zone_id: str, layer_id: str) -> bool:
        """Move a zone to a different layer."""
        if layer_id not in self.layers:
            return False
        return self.update_zone(zone_id, layer_id=layer_id)

    def rename_layer(self, layer_id: str, name: str) -> bool:
        """Rename a layer."""
        if layer_id not in self.layers or not name:
            return False

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('UPDATE layers SET name = ? WHERE layer_id = ?', (name, layer_id))
        conn.commit()
        conn.close()

        self.layers[layer_id]['name'] = name
        self._notify_observers('layer_updated', None)
        return True

    def get_zones_for_layer(self, layer_id: str) -> List[Zone]:
        """Return zones assigned to a specific layer."""
        return [zone for zone in self.zones.values() if zone.layer_id == layer_id]

    def delete_zone(self, zone_id: str) -> bool:
        """Delete a zone."""
        if zone_id not in self.zones:
            return False
        
        zone = self.zones[zone_id]
        
        # Delete from database
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('DELETE FROM zones WHERE zone_id = ?', (zone_id,))
        cursor.execute('DELETE FROM zone_layer_text WHERE zone_id = ?', (zone_id,))
        conn.commit()
        conn.close()
        
        # Remove from cache
        del self.zones[zone_id]
        if zone_id in self.zone_layer_texts:
            del self.zone_layer_texts[zone_id]
        
        self._notify_observers('zone_deleted', zone)
        return True
    
    def get_zone(self, zone_id: str) -> Optional[Zone]:
        """Get zone by ID."""
        return self.zones.get(zone_id)
    
    def get_all_zones(self) -> List[Zone]:
        """Get all zones (sorted by creation time)."""
        return sorted(self.zones.values(), key=lambda z: z.created)

    def export_state(self) -> Dict[str, Any]:
        """Return a serializable snapshot of the current project state."""
        zone_layer_colors = []
        for zone_id in sorted(self.zone_layer_colors.keys()):
            for layer_id in sorted(self.zone_layer_colors[zone_id].keys()):
                zone_layer_colors.append({
                    'zone_id': zone_id,
                    'layer_id': layer_id,
                    'color': self.zone_layer_colors[zone_id][layer_id],
                })

        zone_layer_text = []
        zone_ids = sorted(set(self.zone_layer_texts.keys()) | set(self.zone_layer_text_meta.keys()))
        for zone_id in zone_ids:
            layer_ids = sorted(
                set(self.zone_layer_texts.get(zone_id, {}).keys())
                | set(self.zone_layer_text_meta.get(zone_id, {}).keys())
            )
            for layer_id in layer_ids:
                meta = self.zone_layer_text_meta.get(zone_id, {}).get(layer_id, {})
                zone_layer_text.append({
                    'zone_id': zone_id,
                    'layer_id': layer_id,
                    'text': self.zone_layer_texts.get(zone_id, {}).get(layer_id, ''),
                    'hyperlink': meta.get('hyperlink'),
                    'shortcut': meta.get('shortcut'),
                })

        return {
            'active_layer_id': self.active_layer_id,
            'layers': [dict(layer) for layer in self.get_all_layers()],
            'zones': [zone.to_dict() for zone in self.get_all_zones()],
            'zone_layer_colors': zone_layer_colors,
            'zone_layer_text': zone_layer_text,
            'text_annotations': [annotation.to_dict() for annotation in self.get_text_annotations()],
        }

    def restore_state(self, state: Dict[str, Any]) -> None:
        """Replace the current project state with a previously exported snapshot."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        try:
            cursor.execute('BEGIN')
            cursor.execute('DELETE FROM zone_wi_mapping')
            cursor.execute('DELETE FROM zone_layer_colors')
            cursor.execute('DELETE FROM zone_layer_text')
            cursor.execute('DELETE FROM text_annotations')
            cursor.execute('DELETE FROM zones')
            cursor.execute('DELETE FROM layers')

            self.zones = {}
            self.layers = {}
            self.zone_layer_colors = {}
            self.zone_layer_texts = {}
            self.zone_layer_text_meta = {}
            self.text_annotations = {}

            for layer in state.get('layers', []):
                layer_id = layer['layer_id']
                position = int(layer.get('position', len(self.layers)))
                cursor.execute(
                    '''
                    INSERT INTO layers (layer_id, name, description, created, color, position)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ''',
                    (
                        layer_id,
                        layer.get('name', ''),
                        layer.get('description', ''),
                        layer.get('created', datetime.now().isoformat()),
                        layer.get('color'),
                        position,
                    )
                )
                self.layers[layer_id] = {
                    'name': layer.get('name', ''),
                    'description': layer.get('description', ''),
                    'created': layer.get('created', datetime.now().isoformat()),
                    'color': layer.get('color'),
                    'position': position,
                }

            for zone_data in state.get('zones', []):
                zone = Zone.from_dict(zone_data)
                self.zones[zone.zone_id] = zone
                data = zone.to_dict()
                cursor.execute(
                    '''
                    INSERT INTO zones
                    (zone_id, name, pdf_x, pdf_y, pdf_width, pdf_height, layer_id, color, created, last_modified, notes, points)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''',
                    (
                        data['zone_id'],
                        data['name'],
                        data['pdf_x'],
                        data['pdf_y'],
                        data['pdf_width'],
                        data['pdf_height'],
                        data.get('layer_id'),
                        data['color'],
                        data['created'],
                        data['last_modified'],
                        data['notes'],
                        data.get('points'),
                    )
                )
                for wi_id in zone.wi_ids:
                    cursor.execute(
                        'INSERT INTO zone_wi_mapping (zone_id, wi_id) VALUES (?, ?)',
                        (zone.zone_id, wi_id)
                    )

            for entry in state.get('zone_layer_colors', []):
                zone_id = entry['zone_id']
                layer_id = entry['layer_id']
                color = entry['color']
                self.zone_layer_colors.setdefault(zone_id, {})[layer_id] = color
                cursor.execute(
                    '''
                    INSERT INTO zone_layer_colors (zone_id, layer_id, color)
                    VALUES (?, ?, ?)
                    ''',
                    (zone_id, layer_id, color)
                )

            for entry in state.get('zone_layer_text', []):
                zone_id = entry['zone_id']
                layer_id = entry['layer_id']
                text = entry.get('text', '') or ''
                hyperlink = entry.get('hyperlink') or None
                shortcut = entry.get('shortcut') or None

                self.zone_layer_texts.setdefault(zone_id, {})[layer_id] = text
                self.zone_layer_text_meta.setdefault(zone_id, {})[layer_id] = {
                    'hyperlink': hyperlink,
                    'shortcut': shortcut,
                }
                cursor.execute(
                    '''
                    INSERT INTO zone_layer_text (zone_id, layer_id, text, hyperlink, shortcut)
                    VALUES (?, ?, ?, ?, ?)
                    ''',
                    (zone_id, layer_id, text, hyperlink, shortcut)
                )

            for annotation_data in state.get('text_annotations', []):
                annotation = TextAnnotation.from_dict(annotation_data)
                self.text_annotations[annotation.annotation_id] = annotation
                data = annotation.to_dict()
                cursor.execute(
                    '''
                    INSERT INTO text_annotations
                    (annotation_id, text, pdf_x, pdf_y, layer_id, color, font_family, font_size, bold, hyperlink, shortcut, created, last_modified)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ''',
                    (
                        data['annotation_id'],
                        data['text'],
                        data['pdf_x'],
                        data['pdf_y'],
                        data['layer_id'],
                        data['color'],
                        data['font_family'],
                        data['font_size'],
                        data['bold'],
                        data.get('hyperlink'),
                        data.get('shortcut'),
                        data['created'],
                        data['last_modified'],
                    )
                )

            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

        active_layer_id = state.get('active_layer_id')
        if active_layer_id in self.layers:
            self.active_layer_id = active_layer_id
        else:
            layers = self.get_all_layers()
            self.active_layer_id = layers[0]['layer_id'] if layers else None

        self._notify_observers('state_restored', None)

    def search_zone_matches(self, query: str) -> List[dict]:
        """Search zones across every layer and return layer-aware matches.

        Each result contains:
        - zone: the matched Zone object
        - layer_id: the layer that matched, if any
        - layer_name: resolved layer display name
        - match_source: where the match came from (zone, notes, wi, layer_text)
        """
        normalized = (query or '').strip().lower()
        results: List[dict] = []

        def append_result(zone: Zone, layer_id: Optional[str], match_source: str):
            layer_name = 'No Layer'
            if layer_id and layer_id in self.layers:
                layer_name = self.layers[layer_id].get('name', layer_name) or layer_name
            elif zone.layer_id and zone.layer_id in self.layers:
                layer_name = self.layers[zone.layer_id].get('name', layer_name) or layer_name

            results.append({
                'zone': zone,
                'layer_id': layer_id,
                'layer_name': layer_name,
                'match_source': match_source,
            })

        for zone in self.get_all_zones():
            if not normalized:
                append_result(zone, zone.layer_id, 'zone')
                continue

            matched = False

            if normalized in zone.zone_id.lower() or normalized in zone.name.lower():
                append_result(zone, zone.layer_id, 'zone')
                matched = True

            if zone.notes and normalized in zone.notes.lower():
                append_result(zone, zone.layer_id, 'notes')
                matched = True

            if any(normalized in wi_id.lower() for wi_id in zone.wi_ids):
                append_result(zone, zone.layer_id, 'wi')
                matched = True

            for layer_id, text in self.zone_layer_texts.get(zone.zone_id, {}).items():
                searchable_text = self._strip_html(text)
                if searchable_text and normalized in searchable_text.lower():
                    append_result(zone, layer_id, 'layer_text')
                    matched = True

            if not matched and not normalized:
                append_result(zone, zone.layer_id, 'zone')

        return results

    def search_zones(self, query: str) -> List[Zone]:
        """Backward-compatible zone-only search."""
        return [result['zone'] for result in self.search_zone_matches(query)]
    
    def _zone_matches_active_layer(self, zone: Zone) -> bool:
        """Return True if zone is visible for interactions."""
        return True

    def get_zones_at_point(self, pdf_x: float, pdf_y: float) -> List[Zone]:
        """
        Find zones containing a point (for click detection).
        
        Returns zones in order from most recent to oldest.
        """
        matching = [z for z in self.zones.values()
                   if z.contains_point(pdf_x, pdf_y)]
        return sorted(matching, key=lambda z: z.created, reverse=True)
    
    def get_zones_in_rect(self, pdf_x: float, pdf_y: float,
                         pdf_width: float, pdf_height: float) -> List[Zone]:
        matching = [z for z in self.zones.values()
                   if z.contains_rect(pdf_x, pdf_y, pdf_width, pdf_height)
                   and self._zone_matches_active_layer(z)]
        return sorted(matching, key=lambda z: z.created, reverse=True)
        """
        Find zones overlapping a rectangle (for selection).
        
        Used by: future selection tools
        """
        matching = [z for z in self.zones.values()
                   if z.contains_rect(pdf_x, pdf_y, pdf_width, pdf_height)]
        return sorted(matching, key=lambda z: z.created, reverse=True)
    
    def link_wi(self, zone_id: str, wi_id: str) -> bool:
        """Link a work instruction to a zone."""
        zone = self.zones.get(zone_id)
        if not zone or wi_id in zone.wi_ids:
            return False
        
        new_wi_ids = zone.wi_ids + [wi_id]
        return self.update_zone(zone_id, wi_ids=new_wi_ids)
    
    def unlink_wi(self, zone_id: str, wi_id: str) -> bool:
        """Unlink a work instruction from a zone."""
        zone = self.zones.get(zone_id)
        if not zone or wi_id not in zone.wi_ids:
            return False
        
        new_wi_ids = [w for w in zone.wi_ids if w != wi_id]
        return self.update_zone(zone_id, wi_ids=new_wi_ids)
    
    def _save_zone(self, zone: Zone):
        """Persist zone to database."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        data = zone.to_dict()
        cursor.execute('''
            INSERT OR REPLACE INTO zones 
            (zone_id, name, pdf_x, pdf_y, pdf_width, pdf_height, layer_id, color, created, last_modified, notes, points)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (data['zone_id'], data['name'], data['pdf_x'], data['pdf_y'],
              data['pdf_width'], data['pdf_height'], data.get('layer_id'),
              data['color'], data['created'], data['last_modified'], data['notes'], data.get('points')))
        
        # Update WI mappings
        cursor.execute('DELETE FROM zone_wi_mapping WHERE zone_id = ?', (zone.zone_id,))
        for wi_id in zone.wi_ids:
            cursor.execute(
                'INSERT INTO zone_wi_mapping (zone_id, wi_id) VALUES (?, ?)',
                (zone.zone_id, wi_id)
            )
        
        conn.commit()
        conn.close()
    
    def _load_all_zones(self):
        """Load zones from database into memory."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute('SELECT * FROM zones')
        columns = [col[0] for col in cursor.description]
        for row in cursor.fetchall():
            row_dict = dict(zip(columns, row))
            zone_id = row_dict['zone_id']

            # Load WI mappings
            cursor.execute('SELECT wi_id FROM zone_wi_mapping WHERE zone_id = ?', (zone_id,))
            wi_ids = [r[0] for r in cursor.fetchall()]

            zone_data = {
                'zone_id': row_dict.get('zone_id'),
                'name': row_dict.get('name'),
                'pdf_x': row_dict.get('pdf_x'),
                'pdf_y': row_dict.get('pdf_y'),
                'pdf_width': row_dict.get('pdf_width'),
                'pdf_height': row_dict.get('pdf_height'),
                'layer_id': row_dict.get('layer_id'),
                'color': row_dict.get('color'),
                'created': row_dict.get('created'),
                'last_modified': row_dict.get('last_modified'),
                'notes': row_dict.get('notes'),
                'points': row_dict.get('points'),
                'wi_ids': ','.join(wi_ids),
            }

            zone = Zone.from_dict(zone_data)
            
            self.zones[zone_id] = zone
        
        conn.close()
    
    def add_observer(self, callback):
        """
        Register callback for zone changes.
        
        Callback signature: callback(event_type: str, zone: Zone)
        Event types: 'zone_created', 'zone_updated', 'zone_deleted'
        """
        self.observers.append(callback)
    
    def _notify_observers(self, event_type: str, zone: Zone):
        """Notify all observers of zone changes."""
        for observer in self.observers:
            try:
                observer(event_type, zone)
            except Exception as e:
                print(f"[ERROR] Observer callback failed: {e}")

    # ===== Text Annotations =====

    def create_text_annotation(
        self,
        text: str,
        pdf_x: float,
        pdf_y: float,
        layer_id: Optional[str],
        color: Optional[str] = None,
        font_family: str = "Segoe UI",
        font_size: int = 14,
        bold: bool = True,
        hyperlink: Optional[str] = None,
        shortcut: Optional[str] = None,
    ) -> TextAnnotation:
        """Create and persist a PDF text annotation."""
        annotation_id = f"annotation_{datetime.now().timestamp()}"

        resolved_color = color
        if not resolved_color and layer_id in self.layers:
            resolved_color = self.layers[layer_id].get('color')
        if not resolved_color:
            resolved_color = "#FFFFFF"

        annotation = TextAnnotation(
            annotation_id=annotation_id,
            text=text,
            pdf_x=pdf_x,
            pdf_y=pdf_y,
            layer_id=layer_id,
            color=resolved_color,
            font_family=font_family or "Segoe UI",
            font_size=max(6, int(font_size)),
            bold=bool(bold),
            hyperlink=(hyperlink or None),
            shortcut=(shortcut or None),
        )

        self._save_text_annotation(annotation)
        self.text_annotations[annotation_id] = annotation
        self._notify_observers('text_annotation_created', None)
        return annotation

    def get_text_annotations(self, layer_id: Optional[str] = None) -> List[TextAnnotation]:
        """Return text annotations, optionally filtered by layer."""
        annotations = list(self.text_annotations.values())
        if layer_id is not None:
            annotations = [a for a in annotations if a.layer_id == layer_id]
        return sorted(annotations, key=lambda a: a.created)

    def get_text_annotation(self, annotation_id: str) -> Optional[TextAnnotation]:
        """Get one text annotation by ID."""
        return self.text_annotations.get(annotation_id)

    def update_text_annotation(self, annotation_id: str, **kwargs) -> bool:
        """Update text annotation properties and persist them."""
        annotation = self.text_annotations.get(annotation_id)
        if not annotation:
            return False

        update_dict = annotation.to_dict()
        update_dict.update(kwargs)
        update_dict['last_modified'] = datetime.now().isoformat()

        updated = TextAnnotation.from_dict(update_dict)
        self._save_text_annotation(updated)
        self.text_annotations[annotation_id] = updated
        self._notify_observers('text_annotation_updated', None)
        return True

    def delete_text_annotation(self, annotation_id: str) -> bool:
        """Delete a text annotation."""
        if annotation_id not in self.text_annotations:
            return False

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('DELETE FROM text_annotations WHERE annotation_id = ?', (annotation_id,))
        conn.commit()
        conn.close()

        del self.text_annotations[annotation_id]
        self._notify_observers('text_annotation_deleted', None)
        return True

    def _save_text_annotation(self, annotation: TextAnnotation) -> None:
        """Persist text annotation to database."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        data = annotation.to_dict()
        cursor.execute('''
            INSERT OR REPLACE INTO text_annotations
            (annotation_id, text, pdf_x, pdf_y, layer_id, color, font_family, font_size, bold, hyperlink, shortcut, created, last_modified)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            data['annotation_id'],
            data['text'],
            data['pdf_x'],
            data['pdf_y'],
            data['layer_id'],
            data['color'],
            data['font_family'],
            data['font_size'],
            data['bold'],
            data.get('hyperlink'),
            data.get('shortcut'),
            data['created'],
            data['last_modified'],
        ))
        conn.commit()
        conn.close()

    def _load_all_text_annotations(self) -> None:
        """Load text annotations from database into memory."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute('''
                  SELECT annotation_id, text, pdf_x, pdf_y, layer_id, color,
                      font_family, font_size, bold, hyperlink, shortcut, created, last_modified
                FROM text_annotations
            ''')
        except sqlite3.OperationalError:
            conn.close()
            return

        for row in cursor.fetchall():
            annotation = TextAnnotation.from_dict({
                'annotation_id': row[0],
                'text': row[1],
                'pdf_x': row[2],
                'pdf_y': row[3],
                'layer_id': row[4],
                'color': row[5],
                'font_family': row[6],
                'font_size': row[7],
                'bold': row[8],
                'hyperlink': row[9],
                'shortcut': row[10],
                'created': row[11],
                'last_modified': row[12],
            })
            self.text_annotations[annotation.annotation_id] = annotation

        conn.close()
    
    # ===== Layer Management =====
    
    def create_layer(self, name: str, description: str = "") -> str:
        """Create a new layer and return its ID."""
        layer_id = f"layer_{datetime.now().timestamp()}"
        max_position = max((data.get('position', 0) for data in self.layers.values()), default=-1)
        position = max_position + 1
        default_color = DEFAULT_LAYER_COLORS.get(position + 1)

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO layers (layer_id, name, description, created, color, position)
            VALUES (?, ?, ?, ?, ?, ?)
        ''', (layer_id, name, description, datetime.now().isoformat(), default_color, position))
        conn.commit()
        conn.close()

        self.layers[layer_id] = {
            'name': name,
            'description': description,
            'created': datetime.now().isoformat(),
            'color': default_color,
            'position': position,
        }

        return layer_id
    
    def get_all_layers(self) -> List[Dict]:
        """Get all layers sorted by their stored order."""
        return sorted(
            [{'layer_id': lid, **data} for lid, data in self.layers.items()],
            key=lambda x: (x.get('position', 0), x['created'])
        )
    
    def set_layer_order(self, layer_ids: List[str]) -> bool:
        """Persist a new layer order."""
        if set(layer_ids) != set(self.layers.keys()):
            return False

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        for pos, layer_id in enumerate(layer_ids):
            cursor.execute(
                'UPDATE layers SET position = ? WHERE layer_id = ?',
                (pos, layer_id)
            )
            self.layers[layer_id]['position'] = pos

        conn.commit()
        conn.close()
        self._notify_observers('layers_reordered', None)
        return True

    def get_layer(self, layer_id: str) -> Optional[Dict]:
        """Get layer by ID."""
        if layer_id in self.layers:
            return {'layer_id': layer_id, **self.layers[layer_id]}
        return None
    
    def set_active_layer(self, layer_id: str) -> bool:
        """Set the active layer."""
        if layer_id in self.layers:
            self.active_layer_id = layer_id
            return True
        return False
    
    def set_zone_color_for_layer(self, zone_id: str, layer_id: str, color: str) -> bool:
        """Set the color for a zone in a specific layer."""
        if zone_id not in self.zones or layer_id not in self.layers:
            return False
        
        if zone_id not in self.zone_layer_colors:
            self.zone_layer_colors[zone_id] = {}
        
        self.zone_layer_colors[zone_id][layer_id] = color
        
        # Persist
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO zone_layer_colors (zone_id, layer_id, color)
            VALUES (?, ?, ?)
        ''', (zone_id, layer_id, color))
        conn.commit()
        conn.close()
        
        return True
    
    def get_zone_color_for_layer(self, zone_id: str, layer_id: str) -> Optional[str]:
        """Get the color for a zone in a specific layer."""
        # If the layer defines a global colour, prefer it
        layer = self.layers.get(layer_id)
        if layer and layer.get('color'):
            return layer.get('color')

        # Per-zone per-layer colour
        if zone_id in self.zone_layer_colors and layer_id in self.zone_layer_colors[zone_id]:
            return self.zone_layer_colors[zone_id][layer_id]

        # Fall back to zone default color if not set
        if zone_id in self.zones:
            return self.zones[zone_id].color

        return None

    def get_zone_text(self, zone_id: str, layer_id: str) -> str:
        """Get the saved text for a zone on a specific layer."""
        if zone_id in self.zone_layer_texts and layer_id in self.zone_layer_texts[zone_id]:
            return self.zone_layer_texts[zone_id][layer_id] or ''
        return ''

    def set_zone_text(self, zone_id: str, layer_id: str, text: str) -> bool:
        """Store editable text for a zone on a specific layer."""
        return self.set_zone_text_with_meta(zone_id, layer_id, text)

    def set_zone_text_with_meta(
        self,
        zone_id: str,
        layer_id: str,
        text: str,
        hyperlink: Optional[str] = None,
        shortcut: Optional[str] = None,
    ) -> bool:
        """Store editable rich text and optional link metadata for a zone on a specific layer."""
        if zone_id not in self.zones or layer_id not in self.layers:
            return False

        if zone_id not in self.zone_layer_texts:
            self.zone_layer_texts[zone_id] = {}
        self.zone_layer_texts[zone_id][layer_id] = text or ''

        if zone_id not in self.zone_layer_text_meta:
            self.zone_layer_text_meta[zone_id] = {}
        self.zone_layer_text_meta[zone_id][layer_id] = {
            'hyperlink': hyperlink or None,
            'shortcut': shortcut or None,
        }

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT OR REPLACE INTO zone_layer_text (zone_id, layer_id, text, hyperlink, shortcut)
            VALUES (?, ?, ?, ?, ?)
        ''', (zone_id, layer_id, text or '', hyperlink or None, shortcut or None))
        conn.commit()
        conn.close()
        return True

    def get_zone_text_metadata(self, zone_id: str, layer_id: str) -> Dict[str, Optional[str]]:
        """Get hyperlink metadata for a zone on a specific layer."""
        return self.zone_layer_text_meta.get(zone_id, {}).get(layer_id, {'hyperlink': None, 'shortcut': None})

    def set_layer_color(self, layer_id: str, color: str) -> bool:
        """Set a global colour for a layer (affects all zones when that layer is active)."""
        if layer_id not in self.layers:
            return False

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute('UPDATE layers SET color = ? WHERE layer_id = ?', (color, layer_id))
            conn.commit()
        except sqlite3.OperationalError:
            conn.close()
            return False

    def set_default_layer_colors(self, colors: list) -> int:
        """Assign default colours to all existing layers in order.

        Args:
            colors: list of hex color strings to apply in order.

        Returns:
            Number of layers updated.
        """
        layers = self.get_all_layers()
        if not layers:
            return 0

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        updated = 0
        try:
            for idx, layer in enumerate(layers):
                layer_id = layer['layer_id']
                color = colors[idx % len(colors)] if colors else None
                cursor.execute('UPDATE layers SET color = ? WHERE layer_id = ?', (color, layer_id))
                self.layers[layer_id]['color'] = color
                updated += 1
            conn.commit()
        except sqlite3.OperationalError:
            conn.rollback()
        finally:
            conn.close()

        # Notify observers that layers were updated (colors changed)
        self._notify_observers('layers_updated', None)
        return updated
        conn.close()

        self.layers[layer_id]['color'] = color
        self._notify_observers('layer_color_changed', None)
        return True

    def _load_all_layers(self):
        """Load all layers and layer-specific metadata from database."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        try:
            cursor.execute('SELECT layer_id, name, description, created, color, position FROM layers')
            rows = cursor.fetchall()
        except sqlite3.OperationalError:
            cursor.execute('SELECT layer_id, name, description, created, color FROM layers')
            rows = cursor.fetchall()

        for row in rows:
            layer_id = row[0]
            self.layers[layer_id] = {
                'name': row[1],
                'description': row[2],
                'created': row[3],
                'color': row[4] if len(row) > 4 else None,
                'position': row[5] if len(row) > 5 else 0,
            }

        # Load zone-layer colors
        cursor.execute('SELECT zone_id, layer_id, color FROM zone_layer_colors')
        for row in cursor.fetchall():
            zone_id, layer_id, color = row
            if zone_id not in self.zone_layer_colors:
                self.zone_layer_colors[zone_id] = {}
            self.zone_layer_colors[zone_id][layer_id] = color

        # Load zone-layer text
        cursor.execute('SELECT zone_id, layer_id, text FROM zone_layer_text')
        for row in cursor.fetchall():
            zone_id, layer_id, text = row
            if zone_id not in self.zone_layer_texts:
                self.zone_layer_texts[zone_id] = {}
            self.zone_layer_texts[zone_id][layer_id] = text or ''

        try:
            cursor.execute('SELECT zone_id, layer_id, hyperlink, shortcut FROM zone_layer_text')
            for zone_id, layer_id, hyperlink, shortcut in cursor.fetchall():
                if zone_id not in self.zone_layer_text_meta:
                    self.zone_layer_text_meta[zone_id] = {}
                self.zone_layer_text_meta[zone_id][layer_id] = {
                    'hyperlink': hyperlink,
                    'shortcut': shortcut,
                }
        except sqlite3.OperationalError:
            pass

        conn.close()

    def _strip_html(self, text: str) -> str:
        """Convert stored rich text to searchable plain text."""
        if not text:
            return ''
        cleaned = re.sub(r'<br\s*/?>', ' ', text, flags=re.IGNORECASE)
        cleaned = re.sub(r'</p\s*>', ' ', cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r'<[^>]+>', ' ', cleaned)
        cleaned = unescape(cleaned)
        return re.sub(r'\s+', ' ', cleaned).strip()

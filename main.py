import os
import sys
import math
from copy import deepcopy
from typing import Any, Dict, List, Optional
from html import escape

from models.coordinate_system import CoordinateMapper
from models.zone import Zone, ZoneState, TextAnnotation
from managers.zone_manager import ZoneManager
from pdf_backend import render_first_page
from qt_compat import QApplication, QAction, QBrush, QCheckBox, QColor, QComboBox, QDesktopServices, QEvent, QFileDialog, QFont, QFontComboBox, QFontMetrics, QHBoxLayout, QImage, QInputDialog, QLabel, QKeySequence, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMenuBar, QMessageBox, QPainter, QPalette, QPen, QPointF, QPushButton, QRectF, QScrollArea, QSizePolicy, QSpinBox, QSplitter, QTabWidget, QTextCharFormat, QTextCursor, QTextEdit, QUrl, QVBoxLayout, QWidget, Qt, Signal
from controllers.interaction_controller import InteractionController, InteractionMode
from utils.constants import COLORS, ZONE_RENDERING, UI_DIMENSIONS, PDF_RENDERING, DEFAULT_LAYER_COLORS


class LayoutView(QWidget):
    """
    Pure rendering widget for PDF layout and zones.

    Responsibilities:
    - Render PDF image
    - Render zones with different states (normal, hover, selected)
    - Handle mouse events and forward to controller
    - Redraw when zones change

    Does NOT handle:
    - Zone logic (-> InteractionController)
    - Zone storage (-> ZoneManager)
    - Coordinate math (-> CoordinateMapper)
    """

    def __init__(self, zone_manager: ZoneManager, interaction_controller: InteractionController):
        super().__init__()
        self.setStyleSheet(f"background-color: {COLORS['background']};")

        # Dependencies
        self.zone_manager = zone_manager
        self.interaction_controller = interaction_controller

        # PDF data
        self.image = None
        self.coordinate_mapper = None

        # Current mouse position (for zone preview)
        self.current_mouse_pos = (0, 0)

        # Register for zone changes
        zone_manager.add_observer(self._on_zone_changed)

        # Register interaction callbacks
        interaction_controller.on_zone_selected = lambda z: self.update()
        interaction_controller.on_zone_deselected = lambda: self.update()
        interaction_controller.on_hover_changed = lambda z: self.update()

        self.setMouseTracking(True)

        self.zoom_level = 1.0
        self.min_zoom = PDF_RENDERING['min_zoom']
        self.max_zoom = PDF_RENDERING['max_zoom']
        self.zoom_increment = PDF_RENDERING['zoom_increment']
        self.on_zoom_changed = lambda zoom: None

        # Text annotation interaction state
        self.selected_text_annotation_id: Optional[str] = None
        self.dragging_text_annotation_id: Optional[str] = None
        self.drag_text_offset_pdf = (0.0, 0.0)
        self.on_text_annotation_selected = lambda a: None
        self.on_text_annotation_edit_requested = lambda a: None
        self.on_text_annotation_deleted = lambda: None
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        # Polygon trace editing state
        self.vertex_edit_enabled = False
        self.active_polygon_vertex_index: Optional[int] = None
        self.dragging_polygon_vertex = False

    def set_zoom_level(self, zoom_level: float) -> bool:
        """Set the current zoom level and refresh display."""
        clamped = max(self.min_zoom, min(self.max_zoom, zoom_level))
        if abs(self.zoom_level - clamped) < 1e-6:
            return False

        self.zoom_level = clamped
        if self.coordinate_mapper:
            self.coordinate_mapper.zoom_level = self.zoom_level

        self.update()
        self.on_zoom_changed(self.zoom_level)
        return True

    def zoom_in(self) -> bool:
        return self.set_zoom_level(self.zoom_level * self.zoom_increment)

    def zoom_out(self) -> bool:
        return self.set_zoom_level(self.zoom_level / self.zoom_increment)

    def reset_zoom(self) -> bool:
        return self.set_zoom_level(1.0)

    def wheelEvent(self, event):
        """Zoom with mouse wheel."""
        if event.angleDelta().y() > 0:
            changed = self.zoom_in()
        else:
            changed = self.zoom_out()

        if changed:
            event.accept()
        else:
            event.ignore()

    def load_pdf(self, path: str) -> bool:
        """
        Load PDF file for rendering.

        Args:
            path: File path to PDF

        Returns:
            True if successful
        """
        try:
            rendered_page = render_first_page(path, PDF_RENDERING['zoom_factor'])

            self.image = rendered_page.image
            self.coordinate_mapper = CoordinateMapper(rendered_page.pdf_width, rendered_page.pdf_height)

            print(f"[OK] PDF loaded: {rendered_page.pdf_width:.0f}x{rendered_page.pdf_height:.0f} pts")
            self.update()
            return True

        except Exception as e:
            print(f"[ERROR] Failed to load PDF: {e}")
            self.image = None
            self.coordinate_mapper = None
            self.update()
            return False

    def paintEvent(self, event):
        """Render PDF and zones."""
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        if not self.image or not self.coordinate_mapper:
            # No PDF loaded
            painter.setPen(QColor(COLORS['text']))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No PDF loaded\nClick 'Open PDF Layout' to start")
            return

        # Render PDF image
        self._render_pdf(painter)

        # Render zones
        self._render_zones(painter)

        # Render layer-scoped PDF text annotations
        self._render_text_annotations(painter)

        # Render mouse crosshair guide lines while editing/alignment operations are active.
        if self._should_render_crosshair():
            self._render_crosshair(painter)

        # Render zone preview if drawing
        if self.interaction_controller.mode.name == 'DRAWING_ZONE':
            self._render_zone_preview(painter)

    def _should_render_crosshair(self) -> bool:
        """Return True when mouse crosshair guides should be visible."""
        mode = self.interaction_controller.mode
        return (
            mode in (InteractionMode.DRAWING_ZONE, InteractionMode.EDITING_ZONE, InteractionMode.PLACING_TEXT)
            or self.vertex_edit_enabled
            or self.dragging_polygon_vertex
            or self.dragging_text_annotation_id is not None
        )

    def _render_crosshair(self, painter: QPainter):
        """Draw horizontal and vertical guide lines through the current mouse position."""
        mx, my = self.current_mouse_pos
        if mx < 0 or my < 0:
            return

        cross_pen = QPen(QColor('#EAEAEA'))
        cross_pen.setWidth(1)
        cross_pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(cross_pen)
        painter.setBrush(Qt.BrushStyle.NoBrush)

        painter.drawLine(0, my, self.width(), my)
        painter.drawLine(mx, 0, mx, self.height())

    def _render_pdf(self, painter: QPainter):
        """Render the PDF image scaled to fit widget, applying zoom."""
        base_scaled = self.image.scaled(
            self.size(),
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )

        zoomed_width = max(1, int(base_scaled.width() * self.zoom_level))
        zoomed_height = max(1, int(base_scaled.height() * self.zoom_level))
        rendered = base_scaled.scaled(
            zoomed_width,
            zoomed_height,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation
        )
        
        # Update coordinate mapper using the base display size before zoom
        self.coordinate_mapper.set_display_params(
            self.width(),
            self.height(),
            base_scaled.width(),
            base_scaled.height()
        )
        self.coordinate_mapper.zoom_level = self.zoom_level
        
        # Center image
        x = (self.width() - rendered.width()) // 2
        y = (self.height() - rendered.height()) // 2
        painter.drawImage(x, y, rendered)

    def _render_zones(self, painter: QPainter):
        """Render all zones on top of PDF."""
        zones = self.zone_manager.get_all_zones()
        for zone in zones:
            self._render_zone(painter, zone)

    def _render_zone(self, painter: QPainter, zone: Zone):
        """Render a single zone."""
        # Get layer-specific color if available
        if self.zone_manager.active_layer_id:
            color_for_layer = self.zone_manager.get_zone_color_for_layer(
                zone.zone_id, self.zone_manager.active_layer_id
            )
        else:
            color_for_layer = zone.color

        # If zone has polygon points, render as polygon
        if getattr(zone, 'points', None):
            pts = []
            for px, py in zone.points:
                sc = self.coordinate_mapper.pdf_to_screen(px, py)
                if sc is None:
                    return
                pts.append(QPointF(sc[0], sc[1]))

            # Determine appearance
            screen_x = screen_y = screen_width = screen_height = 0
            polygon = pts
        else:
            rect = self.coordinate_mapper.pdf_rect_to_screen_rect(
                zone.pdf_x, zone.pdf_y,
                zone.pdf_width, zone.pdf_height
            )
            
            if rect is None:
                return
            
            screen_x, screen_y, screen_width, screen_height = rect
            polygon = None
        
        # Determine appearance based on state
        state = zone.get_state()
        if state == ZoneState.SELECTED:
            color = COLORS['zone_selected']
            border_width = ZONE_RENDERING['border_width_selected']
            outline_color = QColor(color)
        elif state == ZoneState.HOVER:
            color = COLORS['zone_hover']
            border_width = ZONE_RENDERING['border_width']
            outline_color = QColor(color)
        elif state == ZoneState.ERROR:
            color = COLORS['zone_error']
            border_width = ZONE_RENDERING['border_width']
            outline_color = QColor(color)
        else:
            color = color_for_layer
            border_width = max(ZONE_RENDERING['border_width'], 4)
            outline_color = QColor(color).darker(150)
        
        # Prepare pen and semi-transparent brush fill for layer colour
        qcol = QColor(color)
        pen = QPen(outline_color)
        pen.setWidth(border_width)
        painter.setPen(pen)

        # Use a translucent fill so underlying PDF is visible; selected/hover keep solid border
        brush_col = QColor(qcol)
        # setAlpha expects 0-255
        brush_col.setAlpha(80)
        painter.setBrush(brush_col)
        if polygon:
            qpoints = [QPointF(p.x(), p.y()) for p in polygon]
            painter.drawPolygon(*qpoints)
        else:
            painter.drawRect(int(screen_x), int(screen_y), int(screen_width), int(screen_height))
        
        # Draw label
        text_color = QColor(COLORS['text'])
        if self.zone_manager.active_layer_id:
            active_color = self.zone_manager.get_zone_color_for_layer(
                zone.zone_id, self.zone_manager.active_layer_id
            )
            if active_color:
                text_color = QColor(active_color)

        painter.setPen(text_color)
        label_x = int(screen_x) + ZONE_RENDERING['label_offset_x']
        label_y = int(screen_y) + ZONE_RENDERING['label_offset_y']
        painter.drawText(label_x, label_y, zone.name)
        
        # Draw WI count
        if zone.wi_ids:
            painter.drawText(
                label_x, label_y + 15,
                f"WI: {len(zone.wi_ids)}"
            )

        if state == ZoneState.SELECTED:
            self._render_zone_center_cross(painter, zone)

        if polygon and self.vertex_edit_enabled and self.interaction_controller.selected_zone and self.interaction_controller.selected_zone.zone_id == zone.zone_id:
            self._render_polygon_vertex_handles(painter, zone)

    def _render_zone_center_cross(self, painter: QPainter, zone: Zone):
        """Draw a cross marker at the selected zone center for alignment."""
        center_pdf_x, center_pdf_y = zone.get_center()
        center_screen = self.coordinate_mapper.pdf_to_screen(center_pdf_x, center_pdf_y)
        if center_screen is None:
            return

        cx, cy = int(center_screen[0]), int(center_screen[1])
        size = 8
        pen = QPen(QColor('#FFFFFF'))
        pen.setWidth(2)
        painter.setPen(pen)
        painter.drawLine(cx - size, cy, cx + size, cy)
        painter.drawLine(cx, cy - size, cx, cy + size)

    def _render_polygon_vertex_handles(self, painter: QPainter, zone: Zone):
        """Draw draggable handles for polygon vertex editing."""
        if not zone.points:
            return

        for index, (px, py) in enumerate(zone.points):
            sc = self.coordinate_mapper.pdf_to_screen(px, py)
            if sc is None:
                continue

            hx, hy = sc
            radius = 5
            pen = QPen(QColor('#000000'))
            pen.setWidth(1)
            painter.setPen(pen)
            painter.setBrush(QColor('#4ECDC4') if index == self.active_polygon_vertex_index else QColor('#FFFFFF'))
            painter.drawEllipse(int(hx - radius), int(hy - radius), radius * 2, radius * 2)

    def _selected_polygon_zone(self) -> Optional[Zone]:
        """Return selected polygon zone if trace editing applies."""
        if not self.vertex_edit_enabled:
            return None
        if self.interaction_controller.mode != InteractionMode.NORMAL:
            return None

        zone = self.interaction_controller.selected_zone
        if zone is None or not zone.points:
            return None
        return zone

    def _find_vertex_at_screen(self, zone: Zone, screen_x: int, screen_y: int, threshold: float = 10.0) -> Optional[int]:
        """Find a polygon vertex at screen point."""
        for idx, (px, py) in enumerate(zone.points):
            sc = self.coordinate_mapper.pdf_to_screen(px, py)
            if sc is None:
                continue
            if math.hypot(sc[0] - screen_x, sc[1] - screen_y) <= threshold:
                return idx
        return None

    def _distance_to_segment(self, px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
        """Distance from point to segment in screen coordinates."""
        abx = bx - ax
        aby = by - ay
        apx = px - ax
        apy = py - ay
        ab_len_sq = (abx * abx) + (aby * aby)
        if ab_len_sq <= 1e-9:
            return math.hypot(px - ax, py - ay)

        t = max(0.0, min(1.0, ((apx * abx) + (apy * aby)) / ab_len_sq))
        cx = ax + t * abx
        cy = ay + t * aby
        return math.hypot(px - cx, py - cy)

    def _find_edge_insert_index(self, zone: Zone, screen_x: int, screen_y: int, threshold: float = 12.0) -> Optional[int]:
        """Find where to insert a vertex when clicking near an edge."""
        if not zone.points or len(zone.points) < 2:
            return None

        screen_points = []
        for px, py in zone.points:
            sc = self.coordinate_mapper.pdf_to_screen(px, py)
            if sc is None:
                return None
            screen_points.append(sc)

        best_idx = None
        best_dist = threshold
        n = len(screen_points)
        for i in range(n):
            ax, ay = screen_points[i]
            bx, by = screen_points[(i + 1) % n]
            dist = self._distance_to_segment(screen_x, screen_y, ax, ay, bx, by)
            if dist <= best_dist:
                best_dist = dist
                best_idx = i + 1
        return best_idx

    def _persist_polygon_points(self, zone_id: str, points: list[tuple[float, float]]) -> bool:
        """Persist updated polygon points and derived bounds."""
        if len(points) < 3:
            return False

        xs = [p[0] for p in points]
        ys = [p[1] for p in points]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)

        updated = self.zone_manager.update_zone(
            zone_id,
            points=points,
            pdf_x=min_x,
            pdf_y=min_y,
            pdf_width=max_x - min_x,
            pdf_height=max_y - min_y,
        )
        if not updated:
            return False

        refreshed = self.zone_manager.get_zone(zone_id)
        if refreshed:
            refreshed.set_state(ZoneState.SELECTED)
            self.interaction_controller.selected_zone = refreshed
        return True

    def _snap_pdf_point_for_edit(self, pdf_x: float, pdf_y: float) -> tuple[float, float]:
        """Snap PDF point to invisible edit grid when enabled."""
        if not self.interaction_controller.grid_enabled:
            return pdf_x, pdf_y

        snap = self.interaction_controller._snap_to_grid
        return max(0.0, snap(pdf_x)), max(0.0, snap(pdf_y))

    def _render_zone_preview(self, painter: QPainter):
        """Render preview while drawing zone."""
        # Polygon preview first
        poly = self.interaction_controller.get_polygon_preview(
            self.current_mouse_pos[0], self.current_mouse_pos[1]
        )
        pen = QPen(QColor(COLORS['zone_default']))
        pen.setWidth(2)
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)

        if poly:
            qpts = [QPointF(x, y) for x, y in poly]
            painter.drawPolyline(*qpts)
            return 

        rect = self.interaction_controller.get_draw_preview_rect(
            self.current_mouse_pos[0],
            self.current_mouse_pos[1]
        )
        
        if rect is None:
            return
        
        x, y, w, h = rect
        painter.drawRect(int(x), int(y), int(w), int(h))

    def _render_text_annotations(self, painter: QPainter):
        """Render free text annotations placed directly on the PDF canvas."""
        if not self.coordinate_mapper:
            return

        layer_id = self.zone_manager.active_layer_id
        annotations = self.zone_manager.get_text_annotations(layer_id=layer_id)
        for annotation in annotations:
            self._render_text_annotation(painter, annotation)

    def _get_annotation_screen_rect(self, annotation: TextAnnotation):
        """Calculate screen-space bounding rect for annotation hit-testing."""
        if not self.coordinate_mapper:
            return None

        point = self.coordinate_mapper.pdf_to_screen(annotation.pdf_x, annotation.pdf_y)
        if point is None:
            return None

        screen_x, screen_y = point
        font = QFont(annotation.font_family, int(annotation.font_size))
        font.setBold(bool(annotation.bold))
        metrics = QFontMetrics(font)
        lines = annotation.text.splitlines() or [annotation.text]
        width = max((metrics.horizontalAdvance(line) for line in lines), default=8)
        width = max(width, 8)
        height = max(metrics.lineSpacing() * len(lines), metrics.height())
        return QRectF(float(screen_x), float(screen_y), float(width), float(height))

    def _find_annotation_at(self, screen_x: int, screen_y: int) -> Optional[TextAnnotation]:
        """Find topmost visible annotation under the cursor."""
        layer_id = self.zone_manager.active_layer_id
        annotations = self.zone_manager.get_text_annotations(layer_id=layer_id)
        for annotation in reversed(annotations):
            rect = self._get_annotation_screen_rect(annotation)
            if rect and rect.adjusted(-4.0, -4.0, 4.0, 4.0).contains(float(screen_x), float(screen_y)):
                return annotation
        return None

    def _render_text_annotation(self, painter: QPainter, annotation: TextAnnotation):
        """Render one text annotation in PDF->screen coordinates."""
        point = self.coordinate_mapper.pdf_to_screen(annotation.pdf_x, annotation.pdf_y)
        if point is None:
            return

        screen_x, screen_y = point
        font = QFont(annotation.font_family, int(annotation.font_size))
        font.setBold(bool(annotation.bold))
        font.setUnderline(bool(annotation.hyperlink))
        painter.setFont(font)
        painter.setPen(QColor('#9CDCFE') if annotation.hyperlink else QColor('#FFFFFF'))

        metrics = painter.fontMetrics()
        rect = self._get_annotation_screen_rect(annotation)
        if rect:
            painter.fillRect(rect.adjusted(-4.0, -2.0, 4.0, 2.0), QColor('#000000'))

        base_y = int(screen_y) + metrics.ascent()
        line_height = metrics.lineSpacing()
        lines = annotation.text.splitlines() or [annotation.text]
        for index, line in enumerate(lines):
            painter.drawText(int(screen_x), base_y + (index * line_height), line)

        if self.selected_text_annotation_id == annotation.annotation_id:
            rect = self._get_annotation_screen_rect(annotation)
            if rect:
                select_pen = QPen(QColor(COLORS['zone_selected']))
                select_pen.setWidth(2)
                select_pen.setStyle(Qt.PenStyle.DashLine)
                painter.setPen(select_pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(rect.adjusted(-3.0, -3.0, 3.0, 3.0))

    def mousePressEvent(self, event):
        """Handle mouse press."""
        x, y = int(event.position().x()), int(event.position().y())

        polygon_zone = self._selected_polygon_zone()
        if polygon_zone and event.button() == Qt.MouseButton.LeftButton:
            vertex_idx = self._find_vertex_at_screen(polygon_zone, x, y)
            if vertex_idx is not None:
                self.active_polygon_vertex_index = vertex_idx
                self.dragging_polygon_vertex = True
                self.update()
                return

            if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                insert_idx = self._find_edge_insert_index(polygon_zone, x, y)
                pdf_pos = self.coordinate_mapper.screen_to_pdf(x, y) if self.coordinate_mapper else None
                if insert_idx is not None and pdf_pos is not None:
                    points = list(polygon_zone.points)
                    points.insert(insert_idx, self._snap_pdf_point_for_edit(pdf_pos[0], pdf_pos[1]))
                    if self._persist_polygon_points(polygon_zone.zone_id, points):
                        self.active_polygon_vertex_index = insert_idx
                        self.dragging_polygon_vertex = True
                        self.update()
                        return

        hit = self._find_annotation_at(x, y)

        if event.button() == Qt.MouseButton.RightButton and hit:
            self.selected_text_annotation_id = hit.annotation_id
            self.on_text_annotation_selected(hit)
            self._show_annotation_context_menu(hit, event.globalPosition().toPoint())
            self.update()
            event.accept()
            return

        if event.button() == Qt.MouseButton.LeftButton and self.interaction_controller.mode != InteractionMode.PLACING_TEXT:
            if hit:
                self.selected_text_annotation_id = hit.annotation_id
                self.on_text_annotation_selected(hit)

                if hit.hyperlink and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                    self._open_annotation_hyperlink(hit)
                    self.update()
                    event.accept()
                    return

                pdf_pos = self.coordinate_mapper.screen_to_pdf(x, y) if self.coordinate_mapper else None
                if pdf_pos is not None:
                    self.dragging_text_annotation_id = hit.annotation_id
                    self.drag_text_offset_pdf = (pdf_pos[0] - hit.pdf_x, pdf_pos[1] - hit.pdf_y)

                self.update()
                return

        if event.button() == Qt.MouseButton.LeftButton and self.selected_text_annotation_id:
            self.selected_text_annotation_id = None

        self.interaction_controller.on_mouse_press(x, y, event.button())
        self.update()

    def keyPressEvent(self, event):
        """Handle deletion and annotation hyperlink shortcuts."""
        if self.selected_text_annotation_id:
            annotation = self.zone_manager.get_text_annotation(self.selected_text_annotation_id)
            if annotation and annotation.hyperlink and annotation.shortcut:
                if self._event_matches_shortcut(event, annotation.shortcut):
                    self._open_annotation_hyperlink(annotation)
                    event.accept()
                    return

        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            polygon_zone = self._selected_polygon_zone()
            if polygon_zone and self.active_polygon_vertex_index is not None and polygon_zone.points:
                if len(polygon_zone.points) > 3:
                    points = list(polygon_zone.points)
                    if 0 <= self.active_polygon_vertex_index < len(points):
                        points.pop(self.active_polygon_vertex_index)
                        self.active_polygon_vertex_index = None
                        if self._persist_polygon_points(polygon_zone.zone_id, points):
                            self.update()
                            event.accept()
                            return

            if self.selected_text_annotation_id:
                deleted = self.zone_manager.delete_text_annotation(self.selected_text_annotation_id)
                if deleted:
                    self.selected_text_annotation_id = None
                    self.on_text_annotation_deleted()
                    self.update()
                    event.accept()
                    return
        event.ignore()

    def _show_annotation_context_menu(self, annotation: TextAnnotation, global_pos):
        menu = QMenu(self)

        open_action = None
        if annotation.hyperlink:
            open_action = menu.addAction("Open Hyperlink")

        edit_link_action = menu.addAction("Edit Hyperlink" if annotation.hyperlink else "Add Hyperlink")
        if annotation.hyperlink:
            remove_link_action = menu.addAction("Remove Hyperlink")
        else:
            remove_link_action = None

        menu.addSeparator()

        edit_shortcut_action = menu.addAction("Edit Shortcut" if annotation.shortcut else "Add Shortcut")
        clear_shortcut_action = menu.addAction("Clear Shortcut") if annotation.shortcut else None

        chosen = menu.exec(global_pos)
        if chosen is None:
            return

        if open_action and chosen == open_action:
            self._open_annotation_hyperlink(annotation)
        elif chosen == edit_link_action:
            self._edit_annotation_hyperlink(annotation)
        elif remove_link_action and chosen == remove_link_action:
            self.zone_manager.update_text_annotation(annotation.annotation_id, hyperlink=None)
        elif chosen == edit_shortcut_action:
            self._edit_annotation_shortcut(annotation)
        elif clear_shortcut_action and chosen == clear_shortcut_action:
            self.zone_manager.update_text_annotation(annotation.annotation_id, shortcut=None)

        self.update()

    def _edit_annotation_hyperlink(self, annotation: TextAnnotation):
        hyperlink, ok = QInputDialog.getText(
            self,
            "Hyperlink",
            "Enter hyperlink URL:",
            text=annotation.hyperlink or "",
        )
        if not ok:
            return

        cleaned = hyperlink.strip() or None
        self.zone_manager.update_text_annotation(annotation.annotation_id, hyperlink=cleaned)

    def _edit_annotation_shortcut(self, annotation: TextAnnotation):
        shortcut, ok = QInputDialog.getText(
            self,
            "Shortcut",
            "Enter shortcut key combo (for example Ctrl+Shift+H):",
            text=annotation.shortcut or "",
        )
        if not ok:
            return

        cleaned = shortcut.strip() or None
        self.zone_manager.update_text_annotation(annotation.annotation_id, shortcut=cleaned)

    def _open_annotation_hyperlink(self, annotation: TextAnnotation):
        if not annotation.hyperlink:
            return

        url = QUrl.fromUserInput(annotation.hyperlink)
        if not url.isValid():
            QMessageBox.information(self, "Invalid hyperlink", "The saved hyperlink is not a valid URL.")
            return

        QDesktopServices.openUrl(url)

    def _event_matches_shortcut(self, event, shortcut_text: str) -> bool:
        if not shortcut_text:
            return False

        try:
            event_sequence = QKeySequence(int(event.modifiers().value) | int(event.key()))
            return QKeySequence(shortcut_text).matches(event_sequence) == QKeySequence.SequenceMatch.ExactMatch
        except Exception:
            return False

    def mouseDoubleClickEvent(self, event):
        """Finish polygon drawing on double-click."""
        x, y = int(event.position().x()), int(event.position().y())
        hit = self._find_annotation_at(x, y)
        if hit and event.button() == Qt.MouseButton.LeftButton:
            self.selected_text_annotation_id = hit.annotation_id
            self.on_text_annotation_selected(hit)
            self.on_text_annotation_edit_requested(hit)
            self.update()
            return

        if self.interaction_controller.mode == self.interaction_controller.mode.DRAWING_ZONE:
            if hasattr(self.interaction_controller, 'finish_polygon_drawing'):
                if self.interaction_controller.finish_polygon_drawing():
                    self.update()

    def mouseMoveEvent(self, event):
        """Handle mouse move."""
        x, y = int(event.position().x()), int(event.position().y())
        self.current_mouse_pos = (x, y)

        if self.dragging_polygon_vertex:
            polygon_zone = self._selected_polygon_zone()
            pdf_pos = self.coordinate_mapper.screen_to_pdf(x, y) if self.coordinate_mapper else None
            if polygon_zone and pdf_pos is not None and self.active_polygon_vertex_index is not None:
                points = list(polygon_zone.points)
                if 0 <= self.active_polygon_vertex_index < len(points):
                    points[self.active_polygon_vertex_index] = self._snap_pdf_point_for_edit(pdf_pos[0], pdf_pos[1])
                    self._persist_polygon_points(polygon_zone.zone_id, points)
                    self.update()
                    return

        if self.dragging_text_annotation_id and self.coordinate_mapper and (event.buttons() & Qt.MouseButton.LeftButton):
            pdf_pos = self.coordinate_mapper.screen_to_pdf(x, y)
            annotation = self.zone_manager.get_text_annotation(self.dragging_text_annotation_id)
            if pdf_pos is not None and annotation is not None:
                offset_x, offset_y = self.drag_text_offset_pdf
                new_x = max(0.0, pdf_pos[0] - offset_x)
                new_y = max(0.0, pdf_pos[1] - offset_y)
                self.zone_manager.update_text_annotation(
                    annotation.annotation_id,
                    pdf_x=new_x,
                    pdf_y=new_y,
                )
                self.update()
                return

        if self.interaction_controller.on_mouse_move(x, y):
            self.update()
            return

        if self._should_render_crosshair():
            self.update()

    def mouseReleaseEvent(self, event):
        """Handle mouse release."""
        if self.dragging_polygon_vertex:
            self.dragging_polygon_vertex = False
            self.update()
            return

        if self.dragging_text_annotation_id:
            self.dragging_text_annotation_id = None
            self.update()
            return

        x, y = int(event.position().x()), int(event.position().y())
        if self.interaction_controller.on_mouse_release(x, y):
            self.update()

    def _on_zone_changed(self, event_type: str, zone: Zone):
        """Callback for zone manager changes."""
        self.update()  # Redraw


class ZoneTextEdit(QTextEdit):
    """Editable text box that can open hyperlinks embedded in its rich text."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setUndoRedoEnabled(True)
        self.on_editing_finished = lambda: None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
            anchor = self.anchorAt(event.position().toPoint())
            if anchor:
                QDesktopServices.openUrl(QUrl.fromUserInput(anchor))
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        anchor = self.anchorAt(event.position().toPoint())
        self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if anchor else Qt.CursorShape.IBeamCursor)
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self.viewport().unsetCursor()
        super().leaveEvent(event)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.on_editing_finished()


class LayerListWidget(QListWidget):
    order_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setDragEnabled(True)
        self.setAcceptDrops(True)
        self.setDropIndicatorShown(True)
        self.setDragDropMode(QListWidget.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QListWidget.SelectionMode.SingleSelection)

    def dropEvent(self, event):
        super().dropEvent(event)
        self.order_changed.emit()


class ProjectWidget(QWidget):
    """A single project tab containing a PDF layout and layers."""

    def __init__(self, project_name: str, db_path: str):
        super().__init__()
        self.project_name = project_name
        self.db_path = db_path
        self.pdf_path = None

        self.zone_manager = ZoneManager(self.db_path)
        self.zone_manager.add_observer(self._on_zone_manager_event)
        self.interaction_controller = InteractionController(self.zone_manager, None)
        self.layout_view = LayoutView(self.zone_manager, self.interaction_controller)
        self.interaction_controller.coordinate_mapper = self.layout_view.coordinate_mapper

        self._zone_text_syncing = False
        self._zone_name_syncing = False
        self._zone_search_syncing = False
        self._zone_text_hyperlink: Optional[str] = None
        self._zone_text_shortcut: Optional[str] = None
        self._history_limit = 10
        self._undo_history: List[Dict[str, Any]] = []
        self._redo_history: List[Dict[str, Any]] = []
        self._restoring_history = False
        self.on_history_changed = lambda: None

        self.interaction_controller.on_zone_selected = self._on_zone_selected
        self.interaction_controller.on_zone_deselected = self._on_zone_deselected
        self.interaction_controller.on_zone_created = self._on_zone_created
        self.interaction_controller.on_text_annotation_created = self._on_text_annotation_created
        self.layout_view.on_text_annotation_selected = self._on_text_annotation_selected
        self.layout_view.on_text_annotation_edit_requested = self._on_text_annotation_edit_requested
        self.layout_view.on_text_annotation_deleted = self._on_text_annotation_deleted

        main_layout = QHBoxLayout(self)
        main_layout.setSpacing(0)
        main_layout.setContentsMargins(0, 0, 0, 0)
        self.setLayout(main_layout)

        self.layout_view.setMinimumWidth(600)
        self.layout_view.setMinimumHeight(500)

        left_panel = self._create_left_panel()
        right_panel = self._create_right_panel()
        self.zone_text.on_editing_finished = self._commit_zone_text_history
        left_panel.setMinimumWidth(240)
        right_panel.setMinimumWidth(260)

        left_scroll = self._wrap_sidebar_panel(left_panel)
        right_scroll = self._wrap_sidebar_panel(right_panel)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.addWidget(left_scroll)
        splitter.addWidget(self.layout_view)
        splitter.addWidget(right_scroll)
        splitter.setChildrenCollapsible(False)
        splitter.setHandleWidth(8)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setStretchFactor(2, 0)
        splitter.setSizes([300, 1000, 340])

        main_layout.addWidget(splitter)

        self._refresh_layer_list()
        self._refresh_zone_search_results()
        self._update_zone_text_color(None)
        self._record_history_state(clear_redo=False)

    def _capture_history_state(self) -> Dict[str, Any]:
        selected_zone = self.interaction_controller.selected_zone
        return {
            'zone_manager_state': self.zone_manager.export_state(),
            'selected_zone_id': selected_zone.zone_id if selected_zone else None,
            'selected_annotation_id': self.layout_view.selected_text_annotation_id,
        }

    def _emit_history_changed(self):
        self.on_history_changed()

    def _record_history_state(self, clear_redo: bool = True) -> bool:
        if self._restoring_history:
            return False

        snapshot = self._capture_history_state()
        if self._undo_history and self._undo_history[-1] == snapshot:
            return False

        self._undo_history.append(snapshot)
        max_states = self._history_limit + 1
        if len(self._undo_history) > max_states:
            self._undo_history = self._undo_history[-max_states:]

        if clear_redo:
            self._redo_history.clear()

        self._emit_history_changed()
        return True

    def _restore_history_state(self, snapshot: Dict[str, Any]):
        self._restoring_history = True
        try:
            self.zone_manager.restore_state(deepcopy(snapshot['zone_manager_state']))
            self._refresh_layer_list()

            active_layer_id = self.zone_manager.active_layer_id
            if active_layer_id:
                self._select_layer_item(active_layer_id)

            selected_zone_id = snapshot.get('selected_zone_id')
            restored_zone = self.zone_manager.get_zone(selected_zone_id) if selected_zone_id else None
            if restored_zone:
                self.interaction_controller._select_zone(restored_zone)
            else:
                self.interaction_controller._deselect_zone()

            selected_annotation_id = snapshot.get('selected_annotation_id')
            annotation = self.zone_manager.get_text_annotation(selected_annotation_id) if selected_annotation_id else None
            self.layout_view.selected_text_annotation_id = annotation.annotation_id if annotation else None
            if annotation:
                self._on_text_annotation_selected(annotation)

            if restored_zone:
                self._on_zone_selected(restored_zone)
            else:
                self._on_zone_deselected()

            self._refresh_zone_search_results()
            self.layout_view.update()
        finally:
            self._restoring_history = False

    def can_undo(self) -> bool:
        return len(self._undo_history) > 1

    def can_redo(self) -> bool:
        return bool(self._redo_history)

    def undo(self):
        if not self.can_undo():
            return

        current_state = self._undo_history.pop()
        self._redo_history.append(current_state)
        self._restore_history_state(deepcopy(self._undo_history[-1]))
        self._emit_history_changed()

    def redo(self):
        if not self.can_redo():
            return

        next_state = deepcopy(self._redo_history.pop())
        self._undo_history.append(next_state)
        self._restore_history_state(next_state)
        self._emit_history_changed()

    def _commit_zone_text_history(self):
        if self._zone_text_syncing or self._restoring_history:
            return

        zone = self.interaction_controller.selected_zone
        layer_id = self.zone_manager.active_layer_id
        if zone and layer_id:
            self._record_history_state()

    def _create_left_panel(self) -> QWidget:
        """Create the left-side tools panel for a project."""
        left_panel = QWidget()
        left_panel.setObjectName("leftPanel")
        left_panel.setStyleSheet("QWidget#leftPanel { background-color: #1B1B1F; border-radius: 20px; }")
        left_layout = QVBoxLayout()
        left_layout.setSpacing(18)
        left_layout.setContentsMargins(20, 20, 20, 20)
        left_panel.setLayout(left_layout)

        title_label = QLabel(self.project_name)
        title_label.setObjectName("sectionTitle")
        left_layout.addWidget(title_label)
        subtitle_label = QLabel("Create zones, manage layers, and inspect content.")
        subtitle_label.setObjectName("sectionSubtitle")
        left_layout.addWidget(subtitle_label)
        left_layout.addSpacing(6)

        self.open_btn = QPushButton("Open PDF Layout")
        self.open_btn.setMinimumHeight(UI_DIMENSIONS['button_height'])
        self.open_btn.clicked.connect(self.open_pdf)
        left_layout.addWidget(self.open_btn)

        self.draw_zone_btn = QPushButton("Draw Zone")
        self.draw_zone_btn.setMinimumHeight(UI_DIMENSIONS['button_height'])
        self.draw_zone_btn.setCheckable(True)
        self.draw_zone_btn.clicked.connect(self.toggle_zone_drawing)
        left_layout.addWidget(self.draw_zone_btn)

        self.trace_edit_btn = QPushButton("Trace Edit: Off")
        self.trace_edit_btn.setMinimumHeight(UI_DIMENSIONS['button_height'])
        self.trace_edit_btn.setCheckable(True)
        self.trace_edit_btn.setToolTip("Enable polygon editing: drag vertices, Ctrl+click edge to add, Delete to remove.")
        self.trace_edit_btn.clicked.connect(self.toggle_trace_edit)
        left_layout.addWidget(self.trace_edit_btn)

        left_layout.addWidget(QLabel("Layers:"))
        layer_container = QWidget()
        layer_layout = QHBoxLayout(layer_container)
        layer_layout.setSpacing(8)
        layer_layout.setContentsMargins(0, 0, 0, 0)
        self.layer_combo = QComboBox()
        self.layer_combo.currentIndexChanged.connect(self._on_layer_combo_changed)
        layer_layout.addWidget(self.layer_combo)
        self.new_layer_btn = QPushButton("+")
        self.new_layer_btn.setMaximumWidth(40)
        self.new_layer_btn.setMinimumHeight(UI_DIMENSIONS['button_height'])
        self.new_layer_btn.clicked.connect(self._on_new_layer)
        layer_layout.addWidget(self.new_layer_btn)
        self.rename_layer_btn = QPushButton("✎")
        self.rename_layer_btn.setMaximumWidth(40)
        self.rename_layer_btn.setMinimumHeight(UI_DIMENSIONS['button_height'])
        self.rename_layer_btn.clicked.connect(self._on_rename_layer)
        layer_layout.addWidget(self.rename_layer_btn)
        left_layout.addWidget(layer_container)

        self.layer_order_list = LayerListWidget()
        self.layer_order_list.setMinimumHeight(120)
        self.layer_order_list.setMaximumHeight(120)
        self.layer_order_list.setMinimumWidth(180)
        self.layer_order_list.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.layer_order_list.itemSelectionChanged.connect(self._on_layer_selected)
        self.layer_order_list.order_changed.connect(self._on_layer_reordered)
        left_layout.addWidget(QLabel("Drag to reorder layers:"))
        left_layout.addWidget(self.layer_order_list)

        left_layout.addWidget(QLabel("Search Zones:"))
        self.zone_search_edit = QLineEdit()
        self.zone_search_edit.setPlaceholderText("Search all zones and layers")
        self.zone_search_edit.setClearButtonEnabled(True)
        self.zone_search_edit.textChanged.connect(self._refresh_zone_search_results)
        self.zone_search_edit.returnPressed.connect(self._activate_first_zone_search_result)
        left_layout.addWidget(self.zone_search_edit)

        self.zone_search_results = QListWidget()
        self.zone_search_results.setMinimumHeight(170)
        self.zone_search_results.setMaximumHeight(170)
        self.zone_search_results.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.zone_search_results.itemClicked.connect(self._on_zone_search_result_activated)
        self.zone_search_results.itemActivated.connect(self._on_zone_search_result_activated)
        left_layout.addWidget(self.zone_search_results)

        self.zone_name_edit = QLineEdit()
        self.zone_name_edit.setPlaceholderText("Zone name")
        self.zone_name_edit.editingFinished.connect(self._on_zone_name_changed)
        left_layout.addWidget(self.zone_name_edit)

        left_layout.addWidget(QLabel("Text Annotation Font:"))
        annotation_font_row = QWidget()
        annotation_font_layout = QHBoxLayout(annotation_font_row)
        annotation_font_layout.setContentsMargins(0, 0, 0, 0)
        annotation_font_layout.setSpacing(8)

        self.annotation_font_combo = QFontComboBox()
        annotation_font_layout.addWidget(self.annotation_font_combo)

        self.annotation_font_size = QSpinBox()
        self.annotation_font_size.setRange(8, 72)
        self.annotation_font_size.setValue(14)
        self.annotation_font_size.setSuffix(" pt")
        self.annotation_font_size.setMaximumWidth(90)
        annotation_font_layout.addWidget(self.annotation_font_size)

        self.annotation_bold = QCheckBox("Bold")
        self.annotation_bold.setChecked(True)
        annotation_font_layout.addWidget(self.annotation_bold)

        left_layout.addWidget(annotation_font_row)

        self.add_text_btn = QPushButton("Add Text")
        self.add_text_btn.setMinimumHeight(UI_DIMENSIONS['button_height'])
        self.add_text_btn.clicked.connect(self._on_add_text)
        left_layout.addWidget(self.add_text_btn)

        self.delete_text_btn = QPushButton("Delete Text")
        self.delete_text_btn.setMinimumHeight(UI_DIMENSIONS['button_height'])
        self.delete_text_btn.clicked.connect(self._on_delete_text)
        left_layout.addWidget(self.delete_text_btn)
        left_layout.addStretch(1)

        return left_panel

    def _create_right_panel(self) -> QWidget:
        """Create the right-side text panel and keep layer-specific text editor here."""
        right_panel = QWidget()
        right_panel.setObjectName("rightPanel")
        right_panel.setStyleSheet("QWidget#rightPanel { background-color: #1B1B1F; border-radius: 20px; }")
        right_layout = QVBoxLayout()
        right_layout.setSpacing(18)
        right_layout.setContentsMargins(20, 20, 20, 20)
        right_panel.setLayout(right_layout)

        title = QLabel("Layer Text")
        title.setObjectName("sectionTitle")
        right_layout.addWidget(title)

        subtitle = QLabel("Enter layer-specific text for the selected zone.")
        subtitle.setObjectName("sectionSubtitle")
        right_layout.addWidget(subtitle)

        self.zone_text = ZoneTextEdit()
        self.zone_text.setPlaceholderText("Enter layer-specific text for the selected zone...")
        self.zone_text.setMinimumHeight(280)
        self.zone_text.setMaximumHeight(280)
        self.zone_text.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.zone_text.setAcceptRichText(True)
        self.zone_text.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.zone_text.customContextMenuRequested.connect(self._on_zone_text_context_menu)
        self.zone_text.textChanged.connect(self._on_zone_text_changed)
        right_layout.addWidget(self.zone_text)
        right_layout.addStretch(1)

        return right_panel

    def _wrap_sidebar_panel(self, panel: QWidget) -> QScrollArea:
        scroll_area = QScrollArea()
        scroll_area.setWidget(panel)
        scroll_area.setWidgetResizable(True)
        scroll_area.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll_area.setAlignment(Qt.AlignmentFlag.AlignTop)
        return scroll_area

    def open_pdf(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Open Layout PDF",
            "",
            "PDF Files (*.pdf)"
        )

        if file_path:
            if self.load_pdf(file_path):
                self.pdf_path = file_path
                self.project_name = os.path.splitext(os.path.basename(file_path))[0]
                parent = self.parent()
                if isinstance(parent, QTabWidget):
                    idx = parent.indexOf(self)
                    if idx >= 0:
                        parent.setTabText(idx, self.project_name)
                return True
        return False

    def load_pdf(self, file_path: str) -> bool:
        if self.layout_view.load_pdf(file_path):
            self.interaction_controller.coordinate_mapper = self.layout_view.coordinate_mapper
            return True
        return False

    def toggle_zone_drawing(self):
        if self.draw_zone_btn.isChecked():
            self.layout_view.interaction_controller.start_drawing_zone()
            self.draw_zone_btn.setText("Cancel (ESC)")
            if self.trace_edit_btn.isChecked():
                self.trace_edit_btn.setChecked(False)
                self.toggle_trace_edit(False)
            self.layout_view.setFocus()
        else:
            self.layout_view.interaction_controller.cancel_drawing_zone()
            self.draw_zone_btn.setText("Draw Zone")

    def toggle_trace_edit(self, checked: Optional[bool] = None):
        if checked is None:
            checked = self.trace_edit_btn.isChecked()

        enabled = bool(checked)
        self.layout_view.vertex_edit_enabled = enabled
        self.trace_edit_btn.setText("Trace Edit: On" if enabled else "Trace Edit: Off")
        if not enabled:
            self.layout_view.active_polygon_vertex_index = None
            self.layout_view.dragging_polygon_vertex = False
        self.layout_view.setFocus()
        self.layout_view.update()

    def _on_rename_layer(self):
        current_index = self.layer_combo.currentIndex()
        if current_index < 0:
            return

        layer_id = self.layer_combo.itemData(current_index)
        layer = self.zone_manager.get_layer(layer_id)
        if not layer:
            return

        name, ok = QInputDialog.getText(self, "Rename Layer", "Layer name:", text=layer['name'])
        if ok and name and name != layer['name']:
            self.zone_manager.rename_layer(layer_id, name)
            self._refresh_layer_list()
            self._select_layer_item(layer_id)
            self._select_layer_item(layer_id)

    def _on_zone_selected(self, zone: Zone):
        self.layout_view.active_polygon_vertex_index = None
        self.layout_view.dragging_polygon_vertex = False
        self._zone_name_syncing = True
        self._zone_text_syncing = True
        try:
            self.zone_name_edit.setText(zone.name)
            active_layer = self.zone_manager.active_layer_id
            if active_layer:
                zone_text = self.zone_manager.get_zone_text(zone.zone_id, active_layer)
                zone_meta = self.zone_manager.get_zone_text_metadata(zone.zone_id, active_layer)
                self._zone_text_hyperlink = zone_meta.get('hyperlink')
                self._zone_text_shortcut = zone_meta.get('shortcut')
                self.zone_text.setHtml(zone_text or "")
            else:
                self._zone_text_hyperlink = None
                self._zone_text_shortcut = None
                self.zone_text.setPlainText("")
            self._update_zone_text_color(zone)
            self._sync_zone_search_selection(zone.zone_id)
        finally:
            self._zone_name_syncing = False
            self._zone_text_syncing = False

    def _on_zone_deselected(self):
        self.layout_view.active_polygon_vertex_index = None
        self.layout_view.dragging_polygon_vertex = False
        self._zone_name_syncing = True
        self._zone_text_syncing = True
        try:
            self.zone_name_edit.setText("")
            self.zone_text.setPlainText("")
            self._zone_text_hyperlink = None
            self._zone_text_shortcut = None
        finally:
            self._zone_name_syncing = False
            self._zone_text_syncing = False
        self._sync_zone_search_selection(None)

    def _on_add_text(self):
        if self.interaction_controller.mode == InteractionMode.PLACING_TEXT:
            self.interaction_controller.cancel_text_placement()
            self.add_text_btn.setText("Add Text")
            self.layout_view.unsetCursor()
            return

        if self.layout_view.coordinate_mapper is None:
            QMessageBox.information(self, "No PDF loaded", "Open a PDF layout before adding text.")
            return

        layer_id = self.zone_manager.active_layer_id
        if layer_id is None:
            QMessageBox.information(self, "No layer selected", "Select or create a layer before adding text.")
            return

        text, ok = QInputDialog.getMultiLineText(
            self,
            "Add PDF Text Annotation",
            "Enter text to place on the PDF:",
            ""
        )
        if not ok or not text.strip():
            return

        layer = self.zone_manager.get_layer(layer_id)
        layer_color = layer.get('color') if layer else None
        layer_color = layer_color or COLORS['text']

        self.interaction_controller.start_text_placement(
            text=text,
            layer_id=layer_id,
            color=layer_color,
            font_family=self.annotation_font_combo.currentFont().family(),
            font_size=self.annotation_font_size.value(),
            bold=self.annotation_bold.isChecked(),
        )
        self.add_text_btn.setText("Click PDF To Place")
        self.layout_view.setCursor(Qt.CursorShape.CrossCursor)
        self.layout_view.setFocus()

    def _on_text_annotation_created(self, _annotation: TextAnnotation):
        self.add_text_btn.setText("Add Text")
        self.layout_view.unsetCursor()
        self.layout_view.update()

    def _on_text_annotation_deleted(self):
        self.layout_view.update()

    def _on_text_annotation_selected(self, annotation: TextAnnotation):
        self.annotation_font_combo.setCurrentFont(QFont(annotation.font_family))
        self.annotation_font_size.setValue(int(annotation.font_size))
        self.annotation_bold.setChecked(bool(annotation.bold))

    def _on_text_annotation_edit_requested(self, annotation: TextAnnotation):
        edited_text, ok = QInputDialog.getMultiLineText(
            self,
            "Edit PDF Text Annotation",
            "Edit annotation text:",
            annotation.text,
        )
        if not ok:
            return

        layer = self.zone_manager.get_layer(annotation.layer_id) if annotation.layer_id else None
        layer_color = layer.get('color') if layer else None
        layer_color = layer_color or annotation.color or COLORS['text']

        self.zone_manager.update_text_annotation(
            annotation.annotation_id,
            text=edited_text,
            font_family=self.annotation_font_combo.currentFont().family(),
            font_size=self.annotation_font_size.value(),
            bold=self.annotation_bold.isChecked(),
            color=layer_color,
        )
        self.layout_view.update()

    def _on_delete_text(self):
        annotation_id = self.layout_view.selected_text_annotation_id
        if not annotation_id:
            QMessageBox.information(self, "No text selected", "Click a text annotation, then press Delete Text.")
            return

        if self.zone_manager.delete_text_annotation(annotation_id):
            self.layout_view.selected_text_annotation_id = None
            self.layout_view.update()

    def _on_zone_text_changed(self):
        if self._zone_text_syncing:
            return

        zone = self.interaction_controller.selected_zone
        layer_id = self.zone_manager.active_layer_id
        if zone and layer_id:
            text = self.zone_text.toHtml()
            self.zone_manager.set_zone_text_with_meta(
                zone.zone_id,
                layer_id,
                text,
                hyperlink=self._zone_text_hyperlink,
                shortcut=self._zone_text_shortcut,
            )
            self.layout_view.update()
            self._refresh_zone_search_results()

    def _on_zone_name_changed(self):
        if self._zone_name_syncing:
            return

        zone = self.interaction_controller.selected_zone
        if zone is None:
            return

        new_name = self.zone_name_edit.text().strip()
        if new_name and new_name != zone.name:
            self.zone_manager.update_zone(zone.zone_id, name=new_name)
            self.layout_view.update()
            self._refresh_zone_search_results()

    def _on_zone_manager_event(self, event_type: str, zone: Zone):
        if self._restoring_history:
            return

        tracked_events = {
            'zone_created',
            'zone_updated',
            'zone_deleted',
            'layer_updated',
            'layers_reordered',
            'layers_updated',
            'text_annotation_created',
            'text_annotation_updated',
            'text_annotation_deleted',
        }
        if event_type in tracked_events:
            self._record_history_state()

        if event_type in ('zone_created', 'zone_updated', 'zone_deleted', 'layer_updated', 'layers_reordered', 'layers_updated'):
            if zone and self.interaction_controller.selected_zone and zone.zone_id == self.interaction_controller.selected_zone.zone_id:
                if event_type == 'zone_deleted':
                    self.interaction_controller.selected_zone = None
                    self._on_zone_deselected()
                else:
                    refreshed = self.zone_manager.get_zone(zone.zone_id)
                    if refreshed:
                        self.interaction_controller.selected_zone = refreshed
                        self._on_zone_selected(refreshed)
            self._refresh_zone_search_results()

    def _on_zone_created(self, zone: Zone):
        name, ok = QInputDialog.getText(self, "Zone Name", "Enter a name for this zone:", text=zone.name)
        if ok and name:
            self.zone_manager.update_zone(zone.zone_id, name=name.strip())
            self.layout_view.update()
            self._refresh_zone_search_results()

    def _refresh_layer_list(self):
        current_active = self.zone_manager.active_layer_id

        self.layer_combo.blockSignals(True)
        self.layer_combo.clear()
        self.layer_order_list.blockSignals(True)
        self.layer_order_list.clear()

        for layer in self.zone_manager.get_all_layers():
            self.layer_combo.addItem(layer['name'], layer['layer_id'])
            item = QListWidgetItem(layer['name'])
            item.setData(Qt.ItemDataRole.UserRole, layer['layer_id'])
            self.layer_order_list.addItem(item)

        if current_active:
            self._select_layer_item(current_active)

        self.layer_combo.blockSignals(False)
        self.layer_order_list.blockSignals(False)

    def _select_layer_item(self, layer_id: str):
        combo_index = self.layer_combo.findData(layer_id)
        if combo_index >= 0:
            self.layer_combo.blockSignals(True)
            self.layer_combo.setCurrentIndex(combo_index)
            self.layer_combo.blockSignals(False)
        for i in range(self.layer_order_list.count()):
            item = self.layer_order_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == layer_id:
                self.layer_order_list.blockSignals(True)
                self.layer_order_list.setCurrentItem(item)
                self.layer_order_list.blockSignals(False)
                break

    def _on_layer_combo_changed(self, index: int):
        if index < 0:
            return

        layer_id = self.layer_combo.itemData(index)
        if self.zone_manager.set_active_layer(layer_id):
            self._select_layer_item(layer_id)
            self.layout_view.update()
            if self.interaction_controller.selected_zone:
                self._on_zone_selected(self.interaction_controller.selected_zone)
            else:
                self._update_zone_text_color(None)

    def _on_layer_selected(self):
        selected_items = self.layer_order_list.selectedItems()
        if not selected_items:
            return

        layer_id = selected_items[0].data(Qt.ItemDataRole.UserRole)
        if self.zone_manager.set_active_layer(layer_id):
            self._select_layer_item(layer_id)
            self.layout_view.update()
            if self.interaction_controller.selected_zone:
                self._on_zone_selected(self.interaction_controller.selected_zone)
            else:
                self._update_zone_text_color(None)

    def _on_layer_reordered(self):
        layer_ids = [
            self.layer_order_list.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.layer_order_list.count())
        ]
        if self.zone_manager.set_layer_order(layer_ids):
            self._refresh_layer_list()
            self._select_layer_item(self.zone_manager.active_layer_id)

    def _on_new_layer(self):
        name, ok = QInputDialog.getText(self, "New Layer", "Layer name:")
        if ok and name:
            self.zone_manager.create_layer(name, "")
            self._refresh_layer_list()
            layers = self.zone_manager.get_all_layers()
            if layers:
                latest = layers[-1]
                self.zone_manager.set_active_layer(latest['layer_id'])
                self._select_layer_item(latest['layer_id'])
                if self.interaction_controller.selected_zone:
                    self._on_zone_selected(self.interaction_controller.selected_zone)
                else:
                    self._zone_text_syncing = True
                    try:
                        self.zone_text.setPlainText("")
                    finally:
                        self._zone_text_syncing = False
                    self._update_zone_text_color(None)
                self.layout_view.update()
                self._refresh_zone_search_results()
                self._record_history_state()

    def _update_zone_text_color(self, zone: Optional[Zone]):
        active_layer = self.zone_manager.active_layer_id
        if active_layer:
            color = None
            if zone is not None:
                color = self.zone_manager.get_zone_color_for_layer(zone.zone_id, active_layer)
            if not color:
                layer = self.zone_manager.get_layer(active_layer)
                color = layer.get('color') if layer else None
            color = color or COLORS['text']
        else:
            color = COLORS['text']

        self.zone_text.setStyleSheet(
            """
            QTextEdit {
                background-color: #1E1E1E;
                selection-background-color: #264F78;
                selection-color: #FFFFFF;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 13pt;
            }
            """
        )
        palette = self.zone_text.palette()
        palette.setColor(QPalette.ColorRole.Text, QColor(color))
        palette.setColor(QPalette.ColorRole.Base, QColor('#1E1E1E'))
        self.zone_text.setPalette(palette)
        self.zone_text.viewport().setPalette(palette)

        cursor = self.zone_text.textCursor()
        cursor.select(QTextCursor.SelectionType.Document)
        fmt = QTextCharFormat()
        fmt.setForeground(QBrush(QColor(color)))
        cursor.mergeCharFormat(fmt)
        self.zone_text.mergeCurrentCharFormat(fmt)

    def _on_zone_text_context_menu(self, pos):
        menu = self.zone_text.createStandardContextMenu()

        cursor = self.zone_text.cursorForPosition(pos)
        if not cursor.hasSelection():
            cursor = self.zone_text.textCursor()

        has_selection = cursor.hasSelection()
        selected_text = cursor.selectedText().replace('\u2029', '\n') if has_selection else ''

        menu.addSeparator()
        add_link_action = menu.addAction("Add Hyperlink")
        add_link_action.setEnabled(has_selection)
        edit_link_action = menu.addAction("Edit Hyperlink") if self._zone_text_hyperlink else None
        remove_link_action = menu.addAction("Remove Hyperlink") if self._zone_text_hyperlink else None
        menu.addSeparator()
        add_shortcut_action = menu.addAction("Add Shortcut")
        edit_shortcut_action = menu.addAction("Edit Shortcut") if self._zone_text_shortcut else None
        clear_shortcut_action = menu.addAction("Clear Shortcut") if self._zone_text_shortcut else None

        chosen = menu.exec(self.zone_text.mapToGlobal(pos))
        if chosen is None:
            return

        if chosen in (add_link_action, edit_link_action):
            if not has_selection:
                QMessageBox.information(self, "Select text first", "Highlight the zone text you want to link.")
                return

            hyperlink, ok = QInputDialog.getText(
                self,
                "Hyperlink",
                "Enter hyperlink URL:",
                text=self._zone_text_hyperlink or "",
            )
            if not ok:
                return
            cleaned = hyperlink.strip() or None
            if cleaned:
                self._zone_text_hyperlink = cleaned
                linked_html = f'<a href="{escape(cleaned, quote=True)}">{escape(selected_text)}</a>'
                cursor.insertHtml(linked_html)
        elif chosen == remove_link_action:
            self._zone_text_hyperlink = None
        elif chosen in (add_shortcut_action, edit_shortcut_action):
            shortcut, ok = QInputDialog.getText(
                self,
                "Shortcut",
                "Enter shortcut key combo (for example Ctrl+Shift+H):",
                text=self._zone_text_shortcut or "",
            )
            if not ok:
                return
            self._zone_text_shortcut = shortcut.strip() or None
        elif chosen == clear_shortcut_action:
            self._zone_text_shortcut = None

        self._on_zone_text_changed()
        self._record_history_state()

    def keyPressEvent(self, event):
        if self._zone_text_hyperlink and self._zone_text_shortcut:
            if self._event_matches_shortcut(event, self._zone_text_shortcut):
                QDesktopServices.openUrl(QUrl.fromUserInput(self._zone_text_hyperlink))
                event.accept()
                return

        super().keyPressEvent(event)

    def _refresh_zone_search_results(self):
        query = self.zone_search_edit.text().strip() if hasattr(self, 'zone_search_edit') else ''
        matches = self.zone_manager.search_zone_matches(query)

        current_zone_id = self.interaction_controller.selected_zone.zone_id if self.interaction_controller.selected_zone else None
        current_layer_id = self.zone_manager.active_layer_id

        self._zone_search_syncing = True
        try:
            self.zone_search_results.blockSignals(True)
            self.zone_search_results.clear()

            if query and not matches:
                item = QListWidgetItem("No matching zones")
                item.setFlags(Qt.ItemFlag.NoItemFlags)
                self.zone_search_results.addItem(item)
                return

            for match in matches:
                zone = match['zone']
                layer_name = match['layer_name'] or 'No Layer'
                match_source = match.get('match_source', 'zone')

                item = QListWidgetItem(f"{zone.name} - {layer_name}")
                item.setData(Qt.ItemDataRole.UserRole, zone.zone_id)
                item.setData(Qt.ItemDataRole.UserRole + 1, match.get('layer_id') or zone.layer_id)
                item.setData(Qt.ItemDataRole.UserRole + 2, match_source)
                self.zone_search_results.addItem(item)

            if current_zone_id:
                self._sync_zone_search_selection(current_zone_id, current_layer_id)
        finally:
            self.zone_search_results.blockSignals(False)
            self._zone_search_syncing = False

    def _sync_zone_search_selection(self, zone_id: Optional[str], layer_id: Optional[str] = None):
        if not hasattr(self, 'zone_search_results'):
            return

        self.zone_search_results.blockSignals(True)
        try:
            for index in range(self.zone_search_results.count()):
                item = self.zone_search_results.item(index)
                if item.data(Qt.ItemDataRole.UserRole) == zone_id and (
                    layer_id is None or item.data(Qt.ItemDataRole.UserRole + 1) == layer_id
                ):
                    self.zone_search_results.setCurrentItem(item)
                    return
        finally:
            self.zone_search_results.blockSignals(False)

    def _activate_first_zone_search_result(self):
        if not hasattr(self, 'zone_search_results'):
            return

        for index in range(self.zone_search_results.count()):
            item = self.zone_search_results.item(index)
            if item.flags() & Qt.ItemFlag.ItemIsEnabled:
                self._on_zone_search_result_activated(item)
                return

    def _on_zone_search_result_activated(self, item: QListWidgetItem):
        if item is None:
            return

        zone_id = item.data(Qt.ItemDataRole.UserRole)
        layer_id = item.data(Qt.ItemDataRole.UserRole + 1)
        zone = self.zone_manager.get_zone(zone_id)
        if not zone:
            return

        target_layer_id = layer_id or zone.layer_id
        if target_layer_id and self.zone_manager.set_active_layer(target_layer_id):
            self._select_layer_item(target_layer_id)

        self.interaction_controller._select_zone(zone)
        self.layout_view.setFocus()
        self.layout_view.update()


class MainWindow(QMainWindow):
    """
    Main application window.
    
    Responsibilities:
    - Manage overall application state
    - Coordinate between LayoutView, ZoneManager, InteractionController
    - Handle file operations
    """
    
    def __init__(self):
        super().__init__()
        
        self.setWindowTitle("Layout Manager")
        self.setGeometry(100, 100, UI_DIMENSIONS['window_width'], UI_DIMENSIONS['window_height'])
        self.setStyleSheet("""
            QMainWindow, QWidget {
                background-color: #121212;
                color: #E5E5E5;
                font-family: 'Segoe UI', Arial, sans-serif;
            }
            QPushButton {
                background-color: #1F1F1F;
                color: #F5F5F5;
                border: 1px solid #333333;
                border-radius: 10px;
                padding: 10px 14px;
            }
            QPushButton:hover {
                background-color: #2B2B2B;
            }
            QPushButton:checked {
                background-color: #4B76FF;
                border-color: #4B76FF;
                color: #FFFFFF;
            }
            QComboBox, QLineEdit {
                background-color: #1B1B1B;
                color: #E5E5E5;
                border: 1px solid #3C3C3C;
                border-radius: 8px;
                padding: 8px;
                selection-background-color: #264F78;
                selection-color: #FFFFFF;
                font-family: 'Segoe UI', Arial, sans-serif;
                font-size: 10pt;
            }
            QTextEdit {
                background-color: #1E1E1E;
                color: #D4D4D4;
                border: 1px solid #3C3C3C;
                border-radius: 8px;
                padding: 8px;
                selection-background-color: #264F78;
                selection-color: #FFFFFF;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 11pt;
            }
            QComboBox QAbstractItemView {
                background-color: #1B1B1B;
                color: #E5E5E5;
                border: 1px solid #333333;
            }
            QLabel {
                color: #DADADA;
            }
            QLabel#sectionTitle {
                font-size: 12pt;
                font-weight: 700;
                color: #FFFFFF;
            }
            QLabel#sectionSubtitle {
                color: #A5A5A5;
            }
        """)
        
        # Initialize managers and controllers
        self.zone_manager = ZoneManager("zones.db")
        self.interaction_controller = InteractionController(
            self.zone_manager,
            None  # Will be set after creating LayoutView
        )
        
        # Create menu bar
        self._create_menu_bar()
        
        # Main widget
        central_widget = QWidget()
        self.setCentralWidget(central_widget)

        toolbar = QWidget()
        toolbar_layout = QHBoxLayout()
        toolbar_layout.setSpacing(8)
        toolbar_layout.setContentsMargins(0, 0, 0, 0)
        toolbar.setLayout(toolbar_layout)

        self.undo_btn = QPushButton("↶ Undo")
        self.undo_btn.setMinimumHeight(UI_DIMENSIONS['button_height'])
        self.undo_btn.clicked.connect(self._undo_current_project)
        toolbar_layout.addWidget(self.undo_btn)

        self.redo_btn = QPushButton("↷ Redo")
        self.redo_btn.setMinimumHeight(UI_DIMENSIONS['button_height'])
        self.redo_btn.clicked.connect(self._redo_current_project)
        toolbar_layout.addWidget(self.redo_btn)

        self.close_project_btn = QPushButton("Close Tab")
        self.close_project_btn.setMinimumHeight(UI_DIMENSIONS['button_height'])
        self.close_project_btn.clicked.connect(self._close_current_tab)
        toolbar_layout.addWidget(self.close_project_btn)

        toolbar_layout.addStretch()

        self.project_tabs = QTabWidget()
        self.project_tabs.setTabsClosable(True)
        self.project_tabs.tabCloseRequested.connect(self._close_project_tab)
        self.project_tabs.currentChanged.connect(self._on_project_tab_changed)

        central_layout = QVBoxLayout()
        central_layout.setSpacing(16)
        central_layout.setContentsMargins(16, 16, 16, 16)
        central_layout.addWidget(toolbar)
        central_layout.addWidget(self.project_tabs)
        central_widget.setLayout(central_layout)

        self._new_project()
        self._update_project_buttons()

    def _new_project(self):
        project_index = self.project_tabs.count() + 1
        project_name = f"Untitled {project_index}"
        db_path = os.path.join(os.getcwd(), f"{project_name.replace(' ', '_')}.db")
        project = ProjectWidget(project_name, db_path)
        self._add_project_tab(project, project_name)

    def _open_project(self):
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Open PDF Project",
            "",
            "PDF Files (*.pdf)"
        )
        if not file_path:
            return

        project_name = os.path.splitext(os.path.basename(file_path))[0]
        db_path = file_path + ".zones.db"
        project = ProjectWidget(project_name, db_path)
        if project.load_pdf(file_path):
            self._add_project_tab(project, project_name)
        else:
            project.deleteLater()

    def _add_project_tab(self, project: 'ProjectWidget', tab_name: str):
        project.on_history_changed = self._update_project_buttons
        idx = self.project_tabs.addTab(project, tab_name)
        self.project_tabs.setCurrentIndex(idx)
        self._update_project_buttons()

    def _close_project_tab(self, index: int):
        if index < 0:
            return
        widget = self.project_tabs.widget(index)
        self.project_tabs.removeTab(index)
        if widget:
            widget.deleteLater()
        self._update_project_buttons()

    def _close_current_tab(self):
        self._close_project_tab(self.project_tabs.currentIndex())

    def _on_project_tab_changed(self, index: int):
        self._update_project_buttons()

    def _update_project_buttons(self):
        has_tab = self.project_tabs.count() > 0
        current_widget = self.project_tabs.currentWidget()
        current_project = current_widget if isinstance(current_widget, ProjectWidget) else None
        can_undo = bool(current_project and current_project.can_undo())
        can_redo = bool(current_project and current_project.can_redo())

        self.close_project_btn.setEnabled(has_tab)
        self.undo_btn.setEnabled(has_tab and can_undo)
        self.redo_btn.setEnabled(has_tab and can_redo)
        self.undo_action.setEnabled(has_tab and can_undo)
        self.redo_action.setEnabled(has_tab and can_redo)

    def _create_menu_bar(self):
        """Create the application menu bar with File, Edit, View, and Help menus."""
        menubar = self.menuBar()
        
        # File Menu
        file_menu = menubar.addMenu("File")
        
        new_project_action = QAction("New Project", self)
        new_project_action.setShortcut("Ctrl+N")
        new_project_action.triggered.connect(self._new_project)
        file_menu.addAction(new_project_action)
        
        open_project_action = QAction("Open PDF Project", self)
        open_project_action.setShortcut("Ctrl+O")
        open_project_action.triggered.connect(self._open_project)
        file_menu.addAction(open_project_action)
        
        file_menu.addSeparator()
        
        exit_action = QAction("Exit", self)
        exit_action.setShortcut("Ctrl+Q")
        exit_action.triggered.connect(self.close)
        file_menu.addAction(exit_action)

        edit_menu = menubar.addMenu("Edit")

        self.undo_action = QAction("Undo", self)
        self.undo_action.setShortcut(QKeySequence.StandardKey.Undo)
        self.undo_action.triggered.connect(self._undo_current_project)
        edit_menu.addAction(self.undo_action)

        self.redo_action = QAction("Redo", self)
        self.redo_action.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        self.redo_action.triggered.connect(self._redo_current_project)
        edit_menu.addAction(self.redo_action)
        
        # View Menu
        view_menu = menubar.addMenu("View")
        
        zoom_in_action = QAction("Zoom In", self)
        zoom_in_action.setShortcut("Ctrl+Plus")
        zoom_in_action.triggered.connect(self._menu_zoom_in)
        view_menu.addAction(zoom_in_action)
        
        zoom_out_action = QAction("Zoom Out", self)
        zoom_out_action.setShortcut("Ctrl+Minus")
        zoom_out_action.triggered.connect(self._menu_zoom_out)
        view_menu.addAction(zoom_out_action)
        
        reset_zoom_action = QAction("Reset Zoom", self)
        reset_zoom_action.setShortcut("Ctrl+0")
        reset_zoom_action.triggered.connect(self._menu_reset_zoom)
        view_menu.addAction(reset_zoom_action)
        
        view_menu.addSeparator()
        
        fit_to_window_action = QAction("Fit to Window", self)
        fit_to_window_action.triggered.connect(self._menu_fit_to_window)
        view_menu.addAction(fit_to_window_action)
        
        # Help Menu
        help_menu = menubar.addMenu("Help")
        
        about_action = QAction("About Layout Manager", self)
        about_action.triggered.connect(self._show_about)
        help_menu.addAction(about_action)
        
        help_menu.addSeparator()
        
        shortcuts_action = QAction("Keyboard Shortcuts", self)
        shortcuts_action.triggered.connect(self._show_shortcuts)
        help_menu.addAction(shortcuts_action)

        help_menu.addSeparator()

        notices_action = QAction("Third-Party Notices", self)
        notices_action.triggered.connect(lambda: self._open_doc_file("THIRD_PARTY_NOTICES.md"))
        help_menu.addAction(notices_action)

        compliance_action = QAction("Release Compliance Checklist", self)
        compliance_action.triggered.connect(lambda: self._open_doc_file("RELEASE_COMPLIANCE_CHECKLIST.md"))
        help_menu.addAction(compliance_action)

        eula_action = QAction("EULA Template", self)
        eula_action.triggered.connect(lambda: self._open_doc_file("EULA_TEMPLATE.md"))
        help_menu.addAction(eula_action)

    def _open_doc_file(self, file_name: str):
        """Open a project documentation file with the system default application."""
        doc_path = os.path.join(os.path.dirname(__file__), file_name)
        if not os.path.exists(doc_path):
            QMessageBox.warning(self, "File Not Found", f"Could not find: {file_name}")
            return

        opened = QDesktopServices.openUrl(QUrl.fromLocalFile(doc_path))
        if not opened:
            QMessageBox.warning(self, "Open Failed", f"Unable to open: {doc_path}")

    def _focused_widget_consumed_undo(self, redo: bool = False) -> bool:
        focus_widget = QApplication.focusWidget()
        if focus_widget is None:
            return False

        availability_method_name = 'canRedo' if redo else 'canUndo'
        alternate_method_name = 'isRedoAvailable' if redo else 'isUndoAvailable'
        operation_name = 'redo' if redo else 'undo'

        availability_method = getattr(focus_widget, availability_method_name, None)
        if callable(availability_method) and availability_method():
            getattr(focus_widget, operation_name)()
            return True

        alternate_method = getattr(focus_widget, alternate_method_name, None)
        if callable(alternate_method) and alternate_method():
            getattr(focus_widget, operation_name)()
            return True

        return False

    def _undo_current_project(self):
        if self._focused_widget_consumed_undo(redo=False):
            return

        current_widget = self.project_tabs.currentWidget()
        if current_widget and isinstance(current_widget, ProjectWidget):
            current_widget.undo()
            self._update_project_buttons()

    def _redo_current_project(self):
        if self._focused_widget_consumed_undo(redo=True):
            return

        current_widget = self.project_tabs.currentWidget()
        if current_widget and isinstance(current_widget, ProjectWidget):
            current_widget.redo()
            self._update_project_buttons()
    
    def _menu_zoom_in(self):
        """Zoom in on the current project view."""
        current_widget = self.project_tabs.currentWidget()
        if current_widget and isinstance(current_widget, ProjectWidget):
            current_widget.layout_view.zoom_in()
    
    def _menu_zoom_out(self):
        """Zoom out on the current project view."""
        current_widget = self.project_tabs.currentWidget()
        if current_widget and isinstance(current_widget, ProjectWidget):
            current_widget.layout_view.zoom_out()
    
    def _menu_reset_zoom(self):
        """Reset zoom to 100% on the current project view."""
        current_widget = self.project_tabs.currentWidget()
        if current_widget and isinstance(current_widget, ProjectWidget):
            current_widget.layout_view.reset_zoom()
    
    def _menu_fit_to_window(self):
        """Fit the PDF to the window (placeholder for future implementation)."""
        current_widget = self.project_tabs.currentWidget()
        if current_widget and isinstance(current_widget, ProjectWidget):
            # TODO: Implement fit-to-window scaling based on view dimensions
            QMessageBox.information(self, "Fit to Window", "This feature will auto-scale the PDF to fit the current view.")
    
    def _show_about(self):
        """Show the About dialog."""
        QMessageBox.about(self, "About Layout Manager",
            "<b>Layout Manager</b> v1.0<br><br>"
            "A powerful tool for creating and managing PDF layouts with zones and layers.<br><br>"
            "<b>Features:</b><br>"
            "• Create and manage zones on PDF pages<br>"
            "• Organize zones using multiple layers<br>"
            "• Drag to reorder layers<br>"
            "• Add custom text and metadata to zones<br>"
            "• Search zones across all layers (name, notes, WI, layer text)<br>"
            "• Layer-aware search results that switch to the matching layer<br>"
            "• 10-step undo and redo for zones, layers, and annotations<br>"
            "• Add hyperlinks to PDF text annotations and zone text<br>"
            "• Open links with Ctrl+Click or custom shortcuts<br>"
            "• Zoom and pan controls for precise editing<br><br>"
            "<b>Shortcuts:</b><br>"
            "Ctrl+Z: Undo<br>"
            "Ctrl+Y / Ctrl+Shift+Z: Redo<br>"
            "Ctrl+N: New Project<br>"
            "Ctrl+O: Open PDF Project<br>"
            "Ctrl+Q: Exit<br>"
            "Ctrl+±: Zoom In/Out<br>"
            "Ctrl+0: Reset Zoom")
    
    def _show_shortcuts(self):
        """Show the keyboard shortcuts dialog."""
        shortcuts_text = (
            "<b>File Operations</b><br>"
            "Ctrl+N &mdash; New Project<br>"
            "Ctrl+O &mdash; Open PDF Project<br>"
            "Ctrl+Q &mdash; Exit<br><br>"
            "<b>Edit</b><br>"
            "Ctrl+Z &mdash; Undo (up to 10 project steps)<br>"
            "Ctrl+Y / Ctrl+Shift+Z &mdash; Redo<br>"
            "Toolbar arrows &mdash; Undo / Redo<br><br>"
            "<b>View & Zoom</b><br>"
            "Ctrl+Plus &mdash; Zoom In<br>"
            "Ctrl+Minus &mdash; Zoom Out<br>"
            "Ctrl+0 &mdash; Reset Zoom (100%)<br>"
            "Mouse Wheel &mdash; Zoom In/Out<br><br>"
            "<b>Search</b><br>"
            "Search Zones box &mdash; Find zones across all layers<br>"
            "Enter in Search Zones &mdash; Jump to first matching result<br><br>"
            "<b>Zone Management</b><br>"
            "Click 'Draw Zone' &mdash; Enter zone drawing mode<br>"
            "Drag on PDF &mdash; Create a zone<br>"
            "Right-click text annotation &mdash; Add/Edit hyperlink and shortcut<br>"
            "Ctrl+Click text annotation link &mdash; Open hyperlink<br>"
            "Delete/Backspace &mdash; Delete selected text annotation or polygon vertex<br><br>"
            "<b>Zone Text Hyperlinks</b><br>"
            "Select zone text, right-click &mdash; Add Hyperlink / Add Shortcut<br>"
            "Ctrl+Click zone text link &mdash; Open hyperlink<br>"
            "Custom link shortcut &mdash; Open active zone text hyperlink<br><br>"
            "<b>Layer Management</b><br>"
            "Dropdown &mdash; Switch active layer<br>"
            "'+' Button &mdash; Create new layer<br>"
            "'✎' Button &mdash; Rename active layer<br>"
            "Drag Items in List &mdash; Reorder layers")
        QMessageBox.information(self, "Keyboard Shortcuts", shortcuts_text)


if __name__ == "__main__":
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())
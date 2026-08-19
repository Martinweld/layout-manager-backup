"""
Production-grade coordinate transformation system.

Handles transformations between:
- Screen coordinates (QWidget pixels with centering)
- Image coordinates (scaled pixel space)
- PDF coordinates (original document space)

Key improvements:
- Explicit state validation
- Detailed error messages
- Bounds checking
- Support for future zoom/pan
- Numerical stability
"""

from dataclasses import dataclass
from typing import Optional, Tuple
from utils.dpi_utils import CoordinateDebugger


@dataclass
class CoordinateSpace:
    """Descriptor for a coordinate space."""
    name: str
    width: float
    height: float
    
    def is_valid(self):
        """Check if space is properly initialized."""
        return self.width > 0 and self.height > 0
    
    def contains_point(self, x: float, y: float) -> bool:
        """Check if point is within bounds."""
        return 0 <= x <= self.width and 0 <= y <= self.height


class CoordinateMapper:
    """
    Robust coordinate transformation system.
    
    Maintains three coordinate spaces:
    1. PDF space: Original document (612×792 for letter)
    2. Image space: Scaled image pixels (varies with zoom)
    3. Screen space: Widget display area (varies with window size)
    """
    
    def __init__(self, pdf_width: float, pdf_height: float, enable_debug: bool = False):
        """
        Initialize mapper with PDF dimensions.
        
        Args:
            pdf_width: Original PDF width in points (from PDF backend)
            pdf_height: Original PDF height in points
            enable_debug: Enable coordinate debugging
        """
        self.pdf_space = CoordinateSpace('PDF', pdf_width, pdf_height)
        self.image_space = CoordinateSpace('Image', 0, 0)  # Set by load_pdf
        self.screen_space = CoordinateSpace('Screen', 0, 0)  # Set by widget resize
        
        # Centering offsets (for KeepAspectRatio)
        self.screen_offset_x = 0
        self.screen_offset_y = 0
        
        # Future expansion: zoom and pan state
        self.zoom_level = 1.0
        self.pan_x = 0.0
        self.pan_y = 0.0
        
        # Debug system
        self.debug = CoordinateDebugger() if enable_debug else None
        self._enable_debug = enable_debug
    
    def set_display_params(self, widget_width: int, widget_height: int,
                          scaled_image_width: int, scaled_image_height: int) -> bool:
        """
        Update display parameters when widget resizes or image loads.
        
        This is the critical method that keeps coordinate transforms in sync.
        
        Args:
            widget_width: QWidget width in pixels
            widget_height: QWidget height in pixels
            scaled_image_width: Actual rendered image width (after scaling)
            scaled_image_height: Actual rendered image height
            
        Returns:
            True if params were valid and updated
        """
        # Validate inputs
        if widget_width <= 0 or widget_height <= 0:
            print(f"[ERROR] Invalid widget dimensions: {widget_width}x{widget_height}")
            return False
        
        if scaled_image_width <= 0 or scaled_image_height <= 0:
            print(f"[ERROR] Invalid image dimensions: {scaled_image_width}x{scaled_image_height}")
            return False
        
        # Update spaces
        self.screen_space = CoordinateSpace('Screen', widget_width, widget_height)
        self.image_space = CoordinateSpace('Image', scaled_image_width, scaled_image_height)
        
        # Calculate centering (KeepAspectRatio centers image after zoom)
        display_width = scaled_image_width * self.zoom_level
        display_height = scaled_image_height * self.zoom_level
        self.screen_offset_x = int((widget_width - display_width) // 2)
        self.screen_offset_y = int((widget_height - display_height) // 2)
        
        if self._enable_debug:
            self.debug.log_transformation(
                'set_display_params',
                None,
                None,
                {
                    'screen': (widget_width, widget_height),
                    'image': (scaled_image_width, scaled_image_height),
                    'offset': (self.screen_offset_x, self.screen_offset_y),
                }
            )
        
        return True
    
    def screen_to_image(self, screen_x: float, screen_y: float) -> Optional[Tuple[float, float]]:
        """
        Convert screen coordinates to image coordinates.
        
        Used by: Click detection
        
        Returns:
            (image_x, image_y) or None if outside bounds
        """
        # Remove centering offset
        img_x = screen_x - self.screen_offset_x
        img_y = screen_y - self.screen_offset_y
        
        # Apply pan (future feature)
        img_x -= self.pan_x
        img_y -= self.pan_y
        
        # Apply zoom inverse
        img_x /= self.zoom_level
        img_y /= self.zoom_level
        
        # Bounds check
        if not self.image_space.contains_point(img_x, img_y):
            return None
        
        if self._enable_debug:
            self.debug.log_transformation(
                'screen_to_image',
                (screen_x, screen_y),
                (img_x, img_y),
            )
        
        return (img_x, img_y)
    
    def image_to_pdf(self, image_x: float, image_y: float) -> Optional[Tuple[float, float]]:
        """
        Convert image coordinates to PDF coordinates.
        
        Used by: Zone storage (PDF coordinates are canonical)
        
        Returns:
            (pdf_x, pdf_y) or None if invalid
        """
        if not self.image_space.is_valid() or not self.pdf_space.is_valid():
            return None
        
        # Scale from image space to PDF space
        scale_x = self.pdf_space.width / self.image_space.width
        scale_y = self.pdf_space.height / self.image_space.height
        
        pdf_x = image_x * scale_x
        pdf_y = image_y * scale_y
        
        # Validate result
        if not self.pdf_space.contains_point(pdf_x, pdf_y):
            return None
        
        if self._enable_debug:
            self.debug.log_transformation(
                'image_to_pdf',
                (image_x, image_y),
                (pdf_x, pdf_y),
                {'scale': (scale_x, scale_y)},
            )
        
        return (pdf_x, pdf_y)
    
    def screen_to_pdf(self, screen_x: float, screen_y: float) -> Optional[Tuple[float, float]]:
        """
        One-step: Screen → Image → PDF
        
        Used by: Click handlers needing immediate PDF coordinates
        
        Returns:
            (pdf_x, pdf_y) or None
        """
        image_coords = self.screen_to_image(screen_x, screen_y)
        if image_coords is None:
            return None
        
        return self.image_to_pdf(image_coords[0], image_coords[1])
    
    def pdf_to_image(self, pdf_x: float, pdf_y: float) -> Optional[Tuple[float, float]]:
        """
        Convert PDF coordinates back to image coordinates.
        
        Used by: Zone rendering
        
        Returns:
            (image_x, image_y) or None
        """
        if not self.image_space.is_valid() or not self.pdf_space.is_valid():
            return None
        
        scale_x = self.image_space.width / self.pdf_space.width
        scale_y = self.image_space.height / self.pdf_space.height
        
        image_x = pdf_x * scale_x
        image_y = pdf_y * scale_y
        
        if not self.image_space.contains_point(image_x, image_y):
            return None
        
        if self._enable_debug:
            self.debug.log_transformation(
                'pdf_to_image',
                (pdf_x, pdf_y),
                (image_x, image_y),
                {'scale': (scale_x, scale_y)},
            )
        
        return (image_x, image_y)
    
    def image_to_screen(self, image_x: float, image_y: float) -> Optional[Tuple[float, float]]:
        """
        Convert image coordinates to screen coordinates.
        
        Used by: Zone rendering
        
        Returns:
            (screen_x, screen_y) or None
        """
        # Apply zoom
        display_x = image_x * self.zoom_level
        display_y = image_y * self.zoom_level
        
        # Apply pan
        display_x += self.pan_x
        display_y += self.pan_y
        
        # Add centering offset
        screen_x = display_x + self.screen_offset_x
        screen_y = display_y + self.screen_offset_y
        
        if self._enable_debug:
            self.debug.log_transformation(
                'image_to_screen',
                (image_x, image_y),
                (screen_x, screen_y),
            )
        
        return (screen_x, screen_y)
    
    def pdf_to_screen(self, pdf_x: float, pdf_y: float) -> Optional[Tuple[float, float]]:
        """
        One-step: PDF → Image → Screen
        
        Used by: Zone rendering
        
        Returns:
            (screen_x, screen_y) or None
        """
        image_coords = self.pdf_to_image(pdf_x, pdf_y)
        if image_coords is None:
            return None
        
        return self.image_to_screen(image_coords[0], image_coords[1])
    
    def pdf_rect_to_screen_rect(self, pdf_x: float, pdf_y: float,
                               pdf_width: float, pdf_height: float) -> Optional[Tuple[float, float, float, float]]:
        """
        Convert PDF rectangle to screen rectangle.
        
        Used by: Zone rendering (drawing zone rectangles)
        
        Returns:
            (screen_x, screen_y, screen_width, screen_height) or None
        """
        top_left = self.pdf_to_screen(pdf_x, pdf_y)
        bottom_right = self.pdf_to_screen(pdf_x + pdf_width, pdf_y + pdf_height)
        
        if top_left is None or bottom_right is None:
            return None
        
        screen_x = top_left[0]
        screen_y = top_left[1]
        screen_width = bottom_right[0] - screen_x
        screen_height = bottom_right[1] - screen_y
        
        return (screen_x, screen_y, screen_width, screen_height)
    
    def screen_rect_to_pdf_rect(self, screen_x: float, screen_y: float,
                               screen_width: float, screen_height: float) -> Optional[Tuple[float, float, float, float]]:
        """
        Convert screen rectangle to PDF rectangle.
        
        Used by: Zone creation from user drag
        
        Returns:
            (pdf_x, pdf_y, pdf_width, pdf_height) or None
        """
        top_left = self.screen_to_pdf(screen_x, screen_y)
        bottom_right = self.screen_to_pdf(screen_x + screen_width, screen_y + screen_height)
        
        if top_left is None or bottom_right is None:
            return None
        
        pdf_x = top_left[0]
        pdf_y = top_left[1]
        pdf_width = abs(bottom_right[0] - pdf_x)
        pdf_height = abs(bottom_right[1] - pdf_y)
        
        return (pdf_x, pdf_y, pdf_width, pdf_height)
    
    def set_zoom(self, zoom_factor: float) -> bool:
        """
        Set zoom level (for future zoom feature).
        
        Args:
            zoom_factor: 1.0 = 100%, 2.0 = 200%, etc.
        """
        if zoom_factor <= 0:
            return False
        
        self.zoom_level = zoom_factor
        return True
    
    def set_pan(self, pan_x: float, pan_y: float) -> bool:
        """
        Set pan offset (for future pan feature).
        """
        self.pan_x = pan_x
        self.pan_y = pan_y
        return True
    
    def get_debug_info(self) -> str:
        """Get debug information about current coordinate state."""
        info = f"""
Coordinate Mapper State:
  PDF Space:    {self.pdf_space.width:.1f} × {self.pdf_space.height:.1f}
  Image Space:  {self.image_space.width:.1f} × {self.image_space.height:.1f}
  Screen Space: {self.screen_space.width:.1f} × {self.screen_space.height:.1f}
  Screen Offset: ({self.screen_offset_x}, {self.screen_offset_y})
  Zoom Level:   {self.zoom_level:.2f}x
  Pan Offset:   ({self.pan_x:.1f}, {self.pan_y:.1f})
"""
        return info

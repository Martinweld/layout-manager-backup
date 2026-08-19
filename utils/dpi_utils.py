"""
DPI-aware scaling utilities.
Handles system DPI variations (96 DPI, 120 DPI, 144 DPI, etc.)
Critical for desktop applications on multi-monitor setups.
"""

from PyQt6.QtGui import QGuiApplication
from PyQt6.QtCore import Qt


class DPIManager:
    """
    Manages DPI-aware scaling for cross-platform consistency.
    
    PyQt6 automatically scales based on system DPI, but we need to:
    1. Track the actual DPI
    2. Provide consistent pixel calculations
    3. Handle coordinate transformations with DPI in mind
    """
    
    STANDARD_DPI = 96  # Windows/Linux baseline
    
    @staticmethod
    def get_dpi():
        """Get current system DPI."""
        screen = QGuiApplication.primaryScreen()
        return screen.logicalDotsPerInch()
    
    @staticmethod
    def get_dpi_scale():
        """Get DPI scale factor (1.0 = 96 DPI, 1.25 = 120 DPI, etc.)"""
        return DPIManager.get_dpi() / DPIManager.STANDARD_DPI
    
    @staticmethod
    def scale_pixels(pixels):
        """
        Scale pixel values for current DPI.
        Use this for font sizes, border widths, etc.
        """
        return int(pixels * DPIManager.get_dpi_scale())
    
    @staticmethod
    def unscale_pixels(pixels):
        """Reverse DPI scaling."""
        return int(pixels / DPIManager.get_dpi_scale())
    
    @staticmethod
    def scale_distance(distance):
        """
        Scale a distance value (like margin, padding).
        Similar to scale_pixels but for generic measurements.
        """
        return distance * DPIManager.get_dpi_scale()


class CoordinateDebugger:
    """
    Helper for validating coordinate transformations.
    Use during development to catch coordinate bugs.
    """
    
    def __init__(self):
        self.history = []
    
    def log_transformation(self, name, input_coords, output_coords, params=None):
        """Log a coordinate transformation for debugging."""
        entry = {
            'name': name,
            'input': input_coords,
            'output': output_coords,
            'params': params or {},
        }
        self.history.append(entry)
    
    def validate_bounds(self, coords, bounds, name=""):
        """Check if coordinates are within expected bounds."""
        x, y = coords
        min_x, max_x, min_y, max_y = bounds
        
        is_valid = (min_x <= x <= max_x) and (min_y <= y <= max_y)
        
        if not is_valid:
            print(f"[COORD WARNING] {name}: ({x:.1f}, {y:.1f}) out of bounds "
                  f"[{min_x:.1f}-{max_x:.1f}, {min_y:.1f}-{max_y:.1f}]")
        
        return is_valid
    
    def report(self):
        """Print debug report of coordinate history."""
        print("\n=== Coordinate Transformation History ===")
        for i, entry in enumerate(self.history[-10:]):  # Last 10
            print(f"{i}. {entry['name']}")
            print(f"   Input:  {entry['input']}")
            print(f"   Output: {entry['output']}")
            if entry['params']:
                print(f"   Params: {entry['params']}")

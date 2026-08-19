"""
Coordinate transformation system for mapping between:
- Screen coordinates (displayed image in widget)
- Image coordinates (scaled PIL/QImage)
- PDF coordinates (original PDF document space)
"""

class CoordinateMapper:
    """
    Handles bidirectional coordinate transformation with proper scaling.
    
    The mapper stores:
    - Original PDF dimensions (from PDF backend)
    - Current scaled image dimensions (displayed)
    - Widget display area
    
    This enables click→PDF coordinate mapping even with KeepAspectRatio scaling.
    """
    
    def __init__(self, pdf_width, pdf_height):
        """
        Args:
            pdf_width: Original PDF page width (in points)
            pdf_height: Original PDF page height (in points)
        """
        self.pdf_width = pdf_width
        self.pdf_height = pdf_height
        
        # These get updated when image is scaled
        self.scaled_image_width = 0
        self.scaled_image_height = 0
        
        # Widget display area (for centering with KeepAspectRatio)
        self.widget_width = 0
        self.widget_height = 0
        self.offset_x = 0
        self.offset_y = 0
    
    def set_display_params(self, widget_width, widget_height, scaled_image_width, scaled_image_height):
        """
        Update display parameters when widget resizes or image is loaded.
        
        Args:
            widget_width: QWidget width in pixels
            widget_height: QWidget height in pixels
            scaled_image_width: Rendered image width in pixels
            scaled_image_height: Rendered image height in pixels
        """
        self.widget_width = widget_width
        self.widget_height = widget_height
        self.scaled_image_width = scaled_image_width
        self.scaled_image_height = scaled_image_height
        
        # Calculate center offset (KeepAspectRatio centers the image)
        self.offset_x = (widget_width - scaled_image_width) // 2
        self.offset_y = (widget_height - scaled_image_height) // 2
    
    def screen_to_image(self, screen_x, screen_y):
        """
        Convert screen coordinates (click position) to image coordinates.
        
        Args:
            screen_x, screen_y: Click position in widget pixels
            
        Returns:
            (image_x, image_y) or None if outside image bounds
        """
        # Remove offset due to centering
        img_x = screen_x - self.offset_x
        img_y = screen_y - self.offset_y
        
        # Check bounds
        if img_x < 0 or img_y < 0 or img_x > self.scaled_image_width or img_y > self.scaled_image_height:
            return None
        
        return (img_x, img_y)
    
    def image_to_pdf(self, image_x, image_y):
        """
        Convert image coordinates to PDF coordinates.
        
        The image was scaled from PDF with some scale factor.
        This reverses that transformation.
        
        Args:
            image_x, image_y: Position in the scaled image
            
        Returns:
            (pdf_x, pdf_y) in original PDF coordinate space
        """
        if self.scaled_image_width == 0 or self.scaled_image_height == 0:
            return None
        
        # Calculate scale factors
        scale_x = self.pdf_width / self.scaled_image_width
        scale_y = self.pdf_height / self.scaled_image_height
        
        pdf_x = image_x * scale_x
        pdf_y = image_y * scale_y
        
        return (pdf_x, pdf_y)
    
    def screen_to_pdf(self, screen_x, screen_y):
        """
        One-step conversion from screen to PDF coordinates.
        
        Args:
            screen_x, screen_y: Click position in widget
            
        Returns:
            (pdf_x, pdf_y) or None if outside bounds
        """
        image_coords = self.screen_to_image(screen_x, screen_y)
        if image_coords is None:
            return None
        
        return self.image_to_pdf(image_coords[0], image_coords[1])
    
    def pdf_to_image(self, pdf_x, pdf_y):
        """
        Convert PDF coordinates back to image coordinates.
        Useful for drawing zones.
        """
        if self.pdf_width == 0 or self.pdf_height == 0:
            return None
        
        scale_x = self.scaled_image_width / self.pdf_width
        scale_y = self.scaled_image_height / self.pdf_height
        
        image_x = pdf_x * scale_x
        image_y = pdf_y * scale_y
        
        return (image_x, image_y)
    
    def image_to_screen(self, image_x, image_y):
        """
        Convert image coordinates back to screen coordinates.
        """
        screen_x = image_x + self.offset_x
        screen_y = image_y + self.offset_y
        
        return (screen_x, screen_y)
    
    def pdf_to_screen(self, pdf_x, pdf_y):
        """
        One-step conversion from PDF to screen coordinates.
        Useful for drawing zones on the display.
        """
        image_coords = self.pdf_to_image(pdf_x, pdf_y)
        if image_coords is None:
            return None
        
        return self.image_to_screen(image_coords[0], image_coords[1])
    
    def pdf_rect_to_screen_rect(self, pdf_x, pdf_y, pdf_width, pdf_height):
        """
        Convert a PDF rectangle (x, y, width, height) to screen coordinates.
        Useful for rendering zone rectangles.
        
        Args:
            pdf_x, pdf_y: Top-left corner in PDF space
            pdf_width, pdf_height: Rectangle dimensions in PDF space
            
        Returns:
            (screen_x, screen_y, screen_width, screen_height)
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

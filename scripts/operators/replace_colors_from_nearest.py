from .interfaces import ImageOperator
from scipy.ndimage import distance_transform_edt
import numpy as np


class ReplaceColorsFromNearest(ImageOperator):
    """Replaces the pixels of the colors with the closest pixel of any other color in RGB images."""

    def __init__(self, colors):
        self.colors = colors

    def apply(self, images):
        output = []
        for image in images:
            replace = np.zeros(image.shape[:2], dtype=bool)
            for color in self.colors:
                replace |= np.all(image == color, axis=-1)
            rows, columns = distance_transform_edt(
                replace, return_distances=False, return_indices=True
            )
            output.append(image[rows, columns])
        return output, {}

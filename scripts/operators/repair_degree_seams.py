from .interfaces import ImageOperator
import numpy as np


class RepairDegreeSeams(ImageOperator):
    """
    ETOPO 2022 was assembled from 1 degree tiles, and on many whole degree lines the last line of a degree is a copy of
    the first line of the next one. That flat step followed by a double step shows up as a line in slope and hillshade.
    Each copied pixel is replaced by a cubic estimate from the two lines on either side.
    """

    def __init__(self, pixels_per_degree):
        self.pixels_per_degree = pixels_per_degree

    def apply(self, images):
        output = []
        for image in images:
            repaired = np.copy(image)
            self.__repair_rows(repaired)
            self.__repair_rows(repaired.T)
            output.append(repaired)
        return output, {}

    def __repair_rows(self, image):
        for first_row in range(self.pixels_per_degree, image.shape[0] - 1, self.pixels_per_degree):
            copy = first_row - 1
            if copy < 2:
                continue
            before2, before1, after1, after2 = (image[row].astype(np.float64) for row in (copy - 2, copy - 1, first_row, first_row + 1))
            estimate = (9 * (before1 + after1) - before2 - after2) / 16
            is_copied = image[copy] == image[first_row]
            image[copy] = np.where(is_copied, estimate, image[copy]).astype(image.dtype)

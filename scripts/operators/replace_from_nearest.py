from .interfaces import ImageOperator
from scipy.ndimage import distance_transform_edt


class ReplaceFromNearest(ImageOperator):
    """
    Replaces the pixels in the mask with the value of the closest pixel that is not in the mask. Pixels with the
    invalid value are neither replaced nor copied.
    """

    def __init__(self, mask, invalid_value=-999):
        self.mask = mask
        self.invalid_value = invalid_value

    def apply(self, images):
        output = []
        for image in images:
            valid = image != self.invalid_value
            rows, columns = distance_transform_edt(
                ~(valid & ~self.mask), return_distances=False, return_indices=True
            )
            replace = valid & self.mask
            result = image.copy()
            result[replace] = image[rows[replace], columns[replace]]
            output.append(result)
        return output, {}

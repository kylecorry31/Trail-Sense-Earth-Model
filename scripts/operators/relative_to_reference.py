from .interfaces import ImageOperator
import numpy as np


class RelativeToReference(ImageOperator):
    """
    Treats consecutive pairs of [magnitude, angle (degrees)] images as vectors, and replaces some vectors with their
    ratio to another (reference) vector: the magnitude becomes the ratio of the magnitudes (at most max_ratio) and the
    angle the difference of the angles (-180 to 180). References are the given vectors, never ratios.

    references: the index of each relative vector (in pairs) to the index of its reference
    """

    def __init__(self, references, max_ratio, invalid_value=-999):
        self.references = references
        self.max_ratio = max_ratio
        self.invalid_value = invalid_value

    def apply(self, images):
        output = list(images)
        for index, reference in self.references.items():
            magnitude, angle = images[2 * index], images[2 * index + 1]
            reference_magnitude, reference_angle = images[2 * reference], images[2 * reference + 1]
            valid = (magnitude != self.invalid_value) & (reference_magnitude != self.invalid_value)
            ratio = magnitude / np.maximum(np.where(valid, reference_magnitude, 1), 1e-6)
            difference = (angle - reference_angle + 180) % 360 - 180
            output[2 * index] = np.where(valid, np.minimum(ratio, self.max_ratio), self.invalid_value)
            output[2 * index + 1] = np.where(valid, difference, self.invalid_value)
        return output, {}

import cv2
import numpy as np

from backend.services.preprocessing import preprocess


def test_preprocess_scales_longest_dimension_to_maximum_size():
    image = np.full((1200, 2400, 3), 127, dtype=np.uint8)

    result = preprocess(image)

    assert result.shape == (800, 1600, 3)


def test_preprocess_preserves_small_image_shape_and_color_channels():
    image = np.zeros((120, 80, 3), dtype=np.uint8)
    image[:, :, 0] = 220
    image[:, :, 1] = 110
    image[:, :, 2] = 30

    result = preprocess(image)

    assert result.shape == (120, 80, 3)
    assert result.dtype == np.uint8
    assert result.ndim == 3 and result.shape[2] == 3


def test_preprocess_returns_uint8_analysis_copy_without_mutating_input():
    image = np.random.default_rng(42).integers(
        0, 256, size=(96, 128, 3), dtype=np.uint8
    )
    original = image.copy()

    result = preprocess(image)

    assert result.dtype == np.uint8
    assert result.shape == image.shape
    assert result is not image
    np.testing.assert_array_equal(image, original)

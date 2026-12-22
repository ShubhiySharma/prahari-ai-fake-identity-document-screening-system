import time

import cv2
import numpy as np

from backend.services.forensics import analyze_tampering, localize_regions


def test_generated_patch():
    image = np.full((259, 263, 3), 128, dtype=np.uint8)
    rng = np.random.default_rng(17)
    image[64:128, 96:160] = rng.integers(0, 256, (64, 64, 3), dtype=np.uint8)
    result, overlay = analyze_tampering(image)
    regions = result["suspicious_regions"]
    assert any(r["x"] <= 96 and r["y"] <= 64
               and r["x"] + r["width"] >= 160
               and r["y"] + r["height"] >= 128 for r in regions)
    assert result == analyze_tampering(image)[0]
    assert overlay.shape == image.shape
    assert len(regions) <= 5
    assert [r["rank"] for r in regions] == list(range(1, len(regions) + 1))
    assert [r["strength"] for r in regions] == sorted(
        (r["strength"] for r in regions), reverse=True)
    for r in regions:
        assert 0 <= r["x"] < r["x"] + r["width"] <= image.shape[1]
        assert 0 <= r["y"] < r["y"] + r["height"] <= image.shape[0]
        assert 0 <= r["strength"] <= 1
    _, encoded = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 88])
    energy = cv2.cvtColor(cv2.absdiff(image, cv2.imdecode(encoded, cv2.IMREAD_COLOR)), cv2.COLOR_BGR2GRAY)
    expected = round(min(0.85, float(np.mean(energy)) / 18), 2)
    assert result["tamper_probability"] == result["tamper_probability_estimate"] == expected
    assert result["prediction"] == ("TAMPERED" if expected >= 0.35 else "REAL")


def test_clean_uniform_image():
    image = np.full((257, 259, 3), 128, dtype=np.uint8)
    assert analyze_tampering(image)[0]["suspicious_regions"] == []


def test_partial_blocks_and_region_cap():
    energy = np.zeros((257, 259), dtype=np.uint8)
    for y in (0, 64, 128):
        for x in (0, 64, 128):
            energy[y:y+32, x:x+32] = 20
    assert len(localize_regions(energy)) == 5
    energy[:] = 0
    energy[-1, -3:] = 30
    assert localize_regions(energy)[0]["width"] == 3
    assert localize_regions(energy)[0]["height"] == 1


def test_large_generated_image_runtime():
    image = np.full((2000, 2000, 3), 128, dtype=np.uint8)
    image[512:768, 512:768] = np.random.default_rng(17).integers(
        0, 256, (256, 256, 3), dtype=np.uint8)
    start = time.perf_counter()
    analyze_tampering(image)
    elapsed = time.perf_counter() - start
    print(f"2000x2000 localization: {elapsed:.3f}s")
    assert elapsed < 10

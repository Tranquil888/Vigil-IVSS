import numpy as np

from vigil.analysis.detection import detect_faces


class ScaleAwareBackend:
    """Fake detector that only sees small faces after upscaling."""

    def __init__(self):
        self.calls = 0
        self.sizes = []

    def detect(self, image):
        self.calls += 1
        self.sizes.append(tuple(image.shape[:2]))
        height, width = image.shape[:2]
        if width >= 160 and height >= 160:
            return [(40, 50, 70, 70)]
        return []


class TileAwareBackend:
    """Fake detector that finds a face only inside a tile crop."""

    def __init__(self):
        self.calls = 0

    def detect(self, image):
        self.calls += 1
        height, width = image.shape[:2]
        if width <= 1200 and height <= 1200:
            return [(10, 12, 30, 30)]
        return []


class Hoglback:
    """Fake backend with a HOG fallback only."""

    def detect(self, image):
        return []

    def detect_hog(self, image, upsample=0):
        if upsample >= 1:
            return [(5, 6, 20, 20)]
        return []


def test_small_image_is_upscaled_and_rect_mapped_back():
    backend = ScaleAwareBackend()
    image = np.zeros((100, 100, 3), dtype=np.uint8)

    rects = detect_faces(backend, image)

    assert rects == [(20, 25, 35, 35)]
    assert backend.calls >= 2
    assert any(size[0] > 100 for size in backend.sizes)


def test_large_image_is_scanned_in_tiles_and_rect_mapped_back():
    backend = TileAwareBackend()
    image = np.zeros((2000, 2000, 3), dtype=np.uint8)

    rects = detect_faces(backend, image)

    assert rects
    x, y, width, height = rects[0]
    assert 0 <= x < 2000 and 0 <= y < 2000
    assert width == 30 and height == 30


def test_hog_fallback_runs_when_configured_detector_finds_nothing():
    rects = detect_faces(Hoglback(), np.zeros((90, 90, 3), dtype=np.uint8))
    assert rects == [(5, 6, 20, 20)]


def test_duplicate_rectangles_are_collapsed():
    class DuplicateBackend:
        def detect(self, image):
            return [(10, 10, 50, 50), (11, 11, 49, 49), (200, 200, 20, 20)]

    rects = detect_faces(DuplicateBackend(), np.zeros((300, 300, 3), dtype=np.uint8))
    assert len(rects) == 2

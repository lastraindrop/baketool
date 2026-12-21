"""Foreground-only smoke check. Run in a dedicated factory-startup process."""
import sys
from pathlib import Path

import bpy
import numpy as np


def main():
    if bpy.app.background or not bpy.app.factory_startup or bpy.data.filepath:
        raise RuntimeError("Use a fresh foreground Blender with --factory-startup.")
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from baketool.core.engine import BakePostProcessor
    from baketool.core.math_utils import get_image_pixels_as_numpy

    scenes = set(bpy.data.scenes)
    groups = set(bpy.data.node_groups)
    cameras = set(bpy.data.cameras)
    images = {i for i in bpy.data.images if i.source != "VIEWER"}
    for size, floating, space in [(64, True, "Non-Color"), (128, False, "sRGB"), (64, False, "Non-Color")]:
        image = bpy.data.images.new("DenoiseProbe", size, size, float_buffer=floating)
        try:
            image.colorspace_settings.name = space
            pixels = np.ones((size * size, 4), dtype=np.float32)
            pixels[:, :3] = (0.65, 0.35, 0.18)
            image.pixels.foreach_set(pixels.ravel())
            image.update()
            before = get_image_pixels_as_numpy(image)
            BakePostProcessor.apply_denoise(bpy.context, image)
            actual = get_image_pixels_as_numpy(image)
            if floating and np.array_equal(before, actual):
                raise AssertionError("Float probe was unchanged; check for skipped denoising.")
            # OIDN can change edge pixels even for a uniform input.
            np.testing.assert_allclose(actual.mean(axis=0), pixels[0], atol=0.05)
            print("Denoise:", size, floating, space, actual.mean(axis=0))
        finally:
            bpy.data.images.remove(image)
    assert scenes == set(bpy.data.scenes)
    assert groups == set(bpy.data.node_groups)
    assert cameras == set(bpy.data.cameras)
    assert images == {i for i in bpy.data.images if i.source != "VIEWER"}
    print("FOREGROUND DENOISE PASSED", flush=True)
    # Let Blender finish startup before requesting shutdown.
    def close_test_window():
        bpy.ops.wm.quit_blender()

    bpy.app.timers.register(close_test_window, first_interval=0.25)


if __name__ == "__main__":
    main()

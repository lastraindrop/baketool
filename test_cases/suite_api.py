
"""Public API smoke tests."""
import unittest
import bpy
from .helpers import cleanup_scene, create_test_object
from ..core import api

class SuiteAPI(unittest.TestCase):
    """
    Public API Contract Verification.
    Ensures that the external interface (api.py) is stable and correct.
    """

    def setUp(self):
        cleanup_scene()
        self.obj = create_test_object("ApiObj")

    def tearDown(self):
        cleanup_scene()

    def test_udim_detection_api(self):
        # Default 1001
        self.assertEqual(api.get_udim_tiles([self.obj]), [1001])

        # Shift to 1003
        uv_layer = self.obj.data.uv_layers.active.data
        for loop in uv_layer:
            loop.uv[0] += 2.0
        self.assertEqual(api.get_udim_tiles([self.obj]), [1003])

    def test_udim_api_distinguishes_boundary_from_covered_tile(self):
        bpy.ops.mesh.primitive_plane_add()
        plane = bpy.context.active_object
        self.assertEqual(api.get_udim_tiles([plane]), [1001])
        for loop in plane.data.uv_layers.active.data:
            loop.uv.x += 0.5
        self.assertEqual(api.get_udim_tiles([plane]), [1001, 1002])

    def test_validation_api(self):
        # Invalid job (no objects)
        class MockJob:
            def __init__(self):
                self.name = "BadJob"
                class MockS:
                    def __init__(self):
                        self.bake_objects = []
                        self.bake_mode = 'SINGLE_OBJECT'
                self.setting = MockS()

        res = api.validate_settings(MockJob())
        self.assertFalse(res.success)
        self.assertIn("skipped", res.message)

    def test_bake_trigger_api(self):
        """Verify API can initialize and attempt a bake without crashing."""
        # In headless/cross-version, cli_runner.py registers the addon.
        # We just ensure BakeJobs is available before calling the API.
        if not hasattr(bpy.context.scene, "BakeJobs"):
            self.fail("BakeJobs property not registered - addon init failed")

        # Ensure we have a valid job set up
        scene = bpy.context.scene
        if not scene.BakeJobs.jobs:
            scene.BakeJobs.jobs.add()

        from ..core.common import reset_channels_logic

        setting = scene.BakeJobs.jobs[0].setting
        reset_channels_logic(setting)
        for channel in setting.channels:
            channel.enabled = channel.id == "color"
        setting.device = "CPU"
        setting.res_x = setting.res_y = 16
        self.obj.active_material.node_tree.nodes.get("Principled BSDF").inputs["Base Color"].default_value = (1, 0, 0, 1)
        self.assertTrue(api.bake([self.obj], use_selection=False))
        img = next(img for img in bpy.data.images if img.get("is_bt_result"))
        pixels = img.pixels[:]
        self.assertGreater(max(pixels[0::4]), 0.95)
        self.assertLess(max(pixels[1::4]), 0.05)

if __name__ == '__main__':
    unittest.main()

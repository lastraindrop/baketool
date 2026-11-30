
"""Scene cleanup and resource leak tests."""
import unittest
import bpy
import os
import sys
from unittest.mock import patch

# Ensure addon is in path
addon_dir = os.path.dirname(os.path.dirname(__file__))
if addon_dir not in sys.path:
    sys.path.append(addon_dir)

import baketool
from baketool.test_cases.helpers import cleanup_scene

class SuiteCleanup(unittest.TestCase):
    def setUp(self):
        cleanup_scene()

    def test_register_unregister_idempotency(self):
        """Test that unregistering and re-registering doesn't crash or leak properties."""
        # Unregister (should be registered already by CLI runner)
        try:
            baketool.unregister()
        except Exception as e:
            self.fail(f"Unregister failed: {e}")

        # Check properties are gone
        self.assertFalse(hasattr(bpy.types.Scene, "BakeJobs"), "BakeJobs property should be removed")

        # Register again
        try:
            baketool.register()
        except Exception as e:
            self.fail(f"Register failed: {e}")

        # Check properties exist
        self.assertTrue(hasattr(bpy.types.Scene, "BakeJobs"), "BakeJobs property should be restored")

    def test_thumbnail_cleanup(self):
        """Test that all preview collections are cleared on unregister."""
        from baketool.core import thumbnail_manager
        # Ensure a collection exists
        thumbnail_manager.get_preview_collection("test_leak")
        self.assertIn("test_leak", thumbnail_manager._preview_collections)

        # Unregister
        baketool.unregister()

        # Check collections are gone
        self.assertEqual(len(thumbnail_manager._preview_collections), 0, "All preview collections should be cleared on unregister")

        # Restore for other tests
        baketool.register()

    def test_failed_registration_rolls_back(self):
        baketool.unregister()
        try:
            with patch.object(
                baketool.preset_handler.UpdateCrashCacheHandler,
                "register", side_effect=RuntimeError("registration failed"),
            ):
                with self.assertRaisesRegex(RuntimeError, "registration failed"):
                    baketool.register()
            self.assertFalse(hasattr(bpy.types.Scene, "BakeJobs"))
            handler = baketool.preset_handler.AutoLoadHandler.load_default_preset
            self.assertNotIn(handler, bpy.app.handlers.load_post)
        finally:
            baketool.register()

    def test_cleanup_preserves_user_data(self):
        from .helpers import JobBuilder, create_test_object
        from ..core.bake_types import BakeTask
        from ..core.engine import BakePassExecutor
        from ..core.node_manager import NodeGraphHandler

        obj = create_test_object("KeepAttributes")
        obj.data.attributes.new("BT_ATTR_ELEMENT", "FLOAT", "POINT")
        image = bpy.data.images.new("BT_Protection_Dummy", 2, 2)
        artwork = bpy.data.images.new("BT_TEMP_UserArtwork", 2, 2)
        image.use_fake_user = True
        setting = JobBuilder("Protect data").setting
        with NodeGraphHandler([]) as nodes:
            name = BakePassExecutor._ensure_attributes(
                BakeTask([obj], [], obj, obj.name, obj.name), setting, nodes, "ID_ele"
            )
            self.assertNotEqual(name, "BT_ATTR_ELEMENT")
        self.assertNotIn(name, obj.data.attributes)
        scene = bpy.context.scene
        scene.is_baking = True
        try:
            self.assertFalse(bpy.ops.baketool.emergency_cleanup.poll())
        finally:
            scene.is_baking = False
        bpy.ops.baketool.emergency_cleanup()
        self.assertEqual(obj.data.attributes["BT_ATTR_ELEMENT"].data_type, "FLOAT")
        self.assertEqual(bpy.data.images.get(image.name), image)
        self.assertEqual(bpy.data.images.get(artwork.name), artwork)

if __name__ == '__main__':
    unittest.main()

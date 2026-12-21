
"""Preset serialization round-trip tests."""
import unittest
import bpy
from bpy import props
from .helpers import cleanup_scene, create_test_object, JobBuilder, ensure_cycles
from ..preset_handler import PropertyIO, load_preset_into_jobs_manager
from ..state_manager import BakeStateManager
from ..core.common import reset_channels_logic

class SuitePresetAndState(unittest.TestCase):
    """Tests for preset serialization and state management."""

    @classmethod
    def setUpClass(cls):
        ensure_cycles()

    def setUp(self):
        cleanup_scene()

    def tearDown(self):
        cleanup_scene()

    # --- Preset Roundtrip ---
    def test_preset_roundtrip(self):
        """Serialize ?Deserialize ?Verify consistency."""
        obj = create_test_object("PresetObj")
        builder = JobBuilder("RoundtripJob")
        builder.add_objects(obj).mode('SINGLE_OBJECT').type('BSDF')
        builder.setting.res_x = 512
        builder.setting.res_y = 256
        builder.setting.sample = 4
        builder.enable_channel('color')
        builder.enable_channel('normal')

        bj = bpy.context.scene.BakeJobs
        io = PropertyIO(exclude_props={'active_channel_index'})
        data = io.to_dict(bj)

        # Verify export
        self.assertIn('jobs', data)
        self.assertGreater(len(data['jobs']), 0)
        job_data = data['jobs'][0]
        self.assertIn('setting', job_data)
        self.assertEqual(job_data['setting']['res_x'], 512)
        self.assertEqual(job_data['setting']['res_y'], 256)

        # Clear and reimport
        bj.jobs.clear()
        self.assertEqual(len(bj.jobs), 0)

        io2 = PropertyIO()
        io2.from_dict(bj, data)

        # Verify import
        self.assertEqual(len(bj.jobs), 1)
        s = bj.jobs[0].setting
        self.assertEqual(s.res_x, 512)
        self.assertEqual(s.res_y, 256)
        self.assertEqual(s.sample, 4)

    def test_single_job_preset_loads_into_jobs_manager(self):
        """Single-job exports should remain reusable for startup/library presets."""
        obj = create_test_object("SingleJobPresetObj")
        builder = JobBuilder("SingleJobPreset")
        builder.add_objects(obj).mode('SINGLE_OBJECT').type('BSDF')
        builder.setting.res_x = 768
        builder.setting.res_y = 384
        builder.enable_channel('color')

        bj = bpy.context.scene.BakeJobs
        job_data = PropertyIO().to_dict(bj.jobs[0])

        bj.jobs.clear()
        loaded = load_preset_into_jobs_manager(bj, job_data)

        self.assertTrue(loaded)
        self.assertEqual(len(bj.jobs), 1)
        self.assertEqual(bj.jobs[0].name, "SingleJobPreset")
        self.assertEqual(bj.jobs[0].setting.res_x, 768)
        self.assertEqual(bj.jobs[0].setting.res_y, 384)

    def test_property_io_preserves_object_pointers(self):
        """Object pointers should round-trip by stable ID reference."""
        low = create_test_object("PointerLow")
        high = create_test_object("PointerHigh", location=(2, 0, 0))
        cage = create_test_object("PointerCage", location=(4, 0, 0))

        builder = JobBuilder("PointerJob")
        builder.add_objects([high]).mode('SELECT_ACTIVE').type('BSDF')
        builder.setting.active_object = low
        builder.setting.cage_object = cage

        bj = bpy.context.scene.BakeJobs
        data = PropertyIO().to_dict(bj)

        active_ref = data["jobs"][0]["setting"]["active_object"]["__id_pointer__"]
        cage_ref = data["jobs"][0]["setting"]["cage_object"]["__id_pointer__"]
        bake_ref = data["jobs"][0]["setting"]["bake_objects"][0]["bakeobject"]["__id_pointer__"]
        self.assertEqual(active_ref["name"], low.name)
        self.assertEqual(cage_ref["name"], cage.name)
        self.assertEqual(bake_ref["name"], high.name)

        bj.jobs.clear()
        PropertyIO().from_dict(bj, data)

        setting = bj.jobs[0].setting
        self.assertEqual(setting.active_object, low)
        self.assertEqual(setting.cage_object, cage)
        self.assertEqual(setting.bake_objects[0].bakeobject, high)

    def test_property_io_preserves_image_pointers(self):
        """Image pointers on result items should survive round-trip load."""
        img = bpy.data.images.new("PresetImagePointer", 8, 8)
        result = bpy.context.scene.baked_image_results.add()
        result.image = img
        result.channel_type = "Color"

        data = PropertyIO().to_dict(result)
        self.assertEqual(data["image"]["__id_pointer__"]["name"], img.name)

        restored = bpy.context.scene.baked_image_results.add()
        PropertyIO().from_dict(restored, data)
        self.assertEqual(restored.image, img)

    def test_property_io_preserves_material_pointers(self):
        """Generic Material pointer properties should also resolve on load."""
        class BT_TEST_PG_MaterialPointer(bpy.types.PropertyGroup):
            material: props.PointerProperty(type=bpy.types.Material)

        attr_name = "bt_test_material_pointer"
        try:
            bpy.utils.register_class(BT_TEST_PG_MaterialPointer)
            setattr(
                bpy.types.Scene,
                attr_name,
                props.PointerProperty(type=BT_TEST_PG_MaterialPointer),
            )

            prop_group = getattr(bpy.context.scene, attr_name)
            material = bpy.data.materials.new("PresetMaterialPointer")
            prop_group.material = material

            data = PropertyIO().to_dict(prop_group)
            prop_group.material = None
            PropertyIO().from_dict(prop_group, data)

            self.assertEqual(prop_group.material, material)
        finally:
            if hasattr(bpy.types.Scene, attr_name):
                delattr(bpy.types.Scene, attr_name)
            try:
                bpy.utils.unregister_class(BT_TEST_PG_MaterialPointer)
            except RuntimeError:
                pass

    # --- State Manager Lifecycle ---
    def test_state_manager_lifecycle(self):
        """start ?update ?finish ?verify cleanup."""
        mgr = BakeStateManager()
        # Ensure clean start
        mgr.finish_session()

        mgr.start_session(10, "TestJob")
        self.assertTrue(mgr.has_crash_record())

        data = mgr.read_log()
        self.assertEqual(data["status"], "STARTED")
        self.assertEqual(data["total_steps"], 10)

        mgr.update_step(3, "Cube", "Normal", queue_idx=1)
        data = mgr.read_log()
        self.assertEqual(data["status"], "RUNNING")
        self.assertEqual(data["current_step"], 3)

        mgr.finish_session()
        self.assertFalse(mgr.has_crash_record())

    # --- Channel Reset Completeness ---
    def test_channel_reset_bsdf_populates_channels(self):
        """Verify reset_channels_logic populates correct channels for BSDF type."""
        from ..constants import BAKE_CHANNEL_INFO
        from ..core import compat
        builder = JobBuilder("ChannelTest").type('BSDF')
        s = builder.setting
        channel_ids = [c.id for c in s.channels if c.valid_for_mode]
        bsdf_key = 'BSDF_4' if (compat.is_blender_4() or compat.is_blender_5()) else 'BSDF_3'
        required = [ch['id'] for ch in BAKE_CHANNEL_INFO[bsdf_key] if ch.get('defaults', {}).get('enabled')]
        for req in required:
            self.assertIn(req, channel_ids, f"Missing required channel: {req}")

    def test_channel_reset_basic_populates_channels(self):
        """Verify reset_channels_logic populates correct channels for BASIC type."""
        from ..constants import BAKE_CHANNEL_INFO
        builder = JobBuilder("BasicTest").type('BASIC')
        s = builder.setting
        channel_ids = [c.id for c in s.channels if c.valid_for_mode]
        required = [ch['id'] for ch in BAKE_CHANNEL_INFO['BASIC'] if ch.get('defaults', {}).get('enabled')]
        for req in required:
            self.assertIn(req, channel_ids, f"Missing required channel: {req}")

    # --- Register/Unregister Symmetry ---
    def test_registered_scene_properties_exist(self):
        """Verify all expected Scene properties are registered."""
        scene = bpy.context.scene
        expected = ['BakeJobs', 'baked_image_results', 'baked_image_results_index',
                    'is_baking', 'bake_progress', 'bake_status', 'bake_error_log',
                    'last_test_info', 'test_pass']
        for prop in expected:
            self.assertTrue(hasattr(scene, prop), f"Missing Scene property: {prop}")

    def test_migration_conflict_keys_no_crash(self):
        """Verify that PRESET_MIGRATION_MAP conflict keys (diff_dir -> use_direct) load without crashing."""
        bj = bpy.context.scene.BakeJobs
        io = PropertyIO()
        job_name = "MigrateJob"
        data = {
            "jobs": [{
                "name": job_name,
                "setting": {
                    "diff_dir": True,
                    "gloss_dir": False,
                    "tranb_dir": True
                }
            }]
        }

        try:
            io.from_dict(bj, data)
            job = next((j for j in bj.jobs if j.name == job_name), None)
            self.assertIsNotNone(job)
        except Exception as e:
            self.fail(f"Migration conflict caused crash: {e}")

    def test_from_dict_channel_order_consistent(self):
        """Verify that loading from dict maintains consistent channel order."""
        bj = bpy.context.scene.BakeJobs
        io = PropertyIO()
        bj.jobs.add()
        job = bj.jobs[-1]
        job.setting.bake_type = 'BSDF'
        reset_channels_logic(job.setting)
        orig_ids = [c.id for c in job.setting.channels]
        data = io.to_dict(bj)
        bj.jobs.clear()
        io.from_dict(bj, data)

        new_job = bj.jobs[0]
        new_ids = [c.id for c in new_job.setting.channels]
        # TB-2: Assert order is identical
        self.assertEqual(orig_ids, new_ids, "Channel order corrupted after preset roundtrip")

    def test_migration_conflict_last_value_wins(self):
        """Verify that when multiple old keys map to the same new key, the last one wins."""
        # 'diff_dir', 'gloss_dir', 'tranb_dir' all map to 'use_direct'
        data = {
            "jobs": [{
                "setting": {
                    "diff_dir": False,
                    "gloss_dir": True # This is later in alphabetical sort usually, or we check implementation
                }
            }]
        }
        bj = bpy.context.scene.BakeJobs
        io = PropertyIO()
        io.from_dict(bj, data)
        # Since gloss_dir: True was processed, use_direct should be True
        self.assertTrue(bj.jobs[0].setting.use_direct)

    def test_property_io_stats_accumulate(self):
        """Verify that stats counters increment correctly during IO."""
        io = PropertyIO()
        bj = bpy.context.scene.BakeJobs
        bj.jobs.clear()

        # Trigger an error by passing garbage to a simple integer property
        corrupt_data = {"jobs": [{"setting": {"res_x": "NotAnInt"}}]}
        io.from_dict(bj, corrupt_data)
        # res_x is IntProperty, setattr with string should fail and increment stats['error']
        self.assertGreater(io.stats['error'], 0)

    def test_preset_keeps_extension_channel_and_empty_collections(self):
        """Snapshot loading must preserve extension settings and clear empty lists."""
        builder = JobBuilder("ExtensionPreset")
        setting = builder.setting
        setting.use_extension_map = True
        channel = next(c for c in setting.channels if c.id == "node_group")
        channel.enabled = True
        channel.extension_settings.node_group = "TestNodeGroup"

        data = PropertyIO().to_dict(builder.job)
        bpy.context.scene.BakeJobs.jobs.clear()
        restored = bpy.context.scene.BakeJobs.jobs.add()
        PropertyIO().from_dict(restored, data)
        restored_channel = next(
            c for c in restored.setting.channels if c.id == "node_group"
        )
        self.assertTrue(restored_channel.enabled)
        self.assertEqual(restored_channel.extension_settings.node_group, "TestNodeGroup")

        restored.custom_bake_channels.add()
        PropertyIO().from_dict(restored, data)
        self.assertEqual(len(restored.custom_bake_channels), 0)

    def test_library_keeps_reset_and_chinese_enum_strings(self):
        """A populated library needs both a reset item and persistent RNA strings."""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from .. import property as props_module

        with TemporaryDirectory() as temp:
            path = Path(temp) / "样例.json"
            path.write_text("{}", encoding="utf8")
            addon = SimpleNamespace(preferences=SimpleNamespace(library_path=temp))
            prefs = SimpleNamespace(addons={props_module.__package__: addon})
            context = SimpleNamespace(preferences=prefs)
            items = props_module.get_library_preset_items(None, context)
            again = props_module.get_library_preset_items(None, context)
            self.assertEqual([item[0] for item in items], ["NONE", str(path.resolve())])
            self.assertEqual([item[-1] for item in items], [0, 1])
            for index in range(3):
                self.assertIs(items[1][index], again[1][index])

    def test_from_dict_preserves_non_ascii_channel_names(self):
        """Non-ASCII names must survive a round-trip on both channel collections."""
        bj = bpy.context.scene.BakeJobs
        bj.jobs.clear()
        io = PropertyIO()

        io.from_dict(bj, {"jobs": [
            {
                "name": "任务甲",
                "setting": {
                    "channels": [
                        {"id": "color", "name": "基础色"},
                        {"id": "normal", "name": "法线"},
                    ]
                },
                "custom_bake_channels": [
                    {"name": "自定义一"},
                    {"name": "自定义二"},
                ],
            },
            {
                "name": "任务乙",
                "setting": {
                    "channels": [
                        {"id": "color", "name": "固有色"},
                        {"id": "rough", "name": "粗糙度"},
                    ]
                },
                "custom_bake_channels": [
                    {"name": "自定义三"},
                ],
            },
        ]})

        expected_jobs = ["任务甲", "任务乙"]
        expected_channels = [["基础色", "法线"], ["固有色", "粗糙度"]]
        expected_custom = [["自定义一", "自定义二"], ["自定义三"]]
        self.assertEqual([job.name for job in bj.jobs], expected_jobs)

        data = io.to_dict(bj)
        self.assertEqual(
            [[c["name"] for c in item["setting"]["channels"]] for item in data["jobs"]],
            expected_channels
        )
        self.assertEqual(
            [[c["name"] for c in item["custom_bake_channels"]] for item in data["jobs"]],
            expected_custom
        )

        bj.jobs.clear()
        io.from_dict(bj, data)

        self.assertEqual([job.name for job in bj.jobs], expected_jobs)
        for job, names, custom in zip(bj.jobs, expected_channels, expected_custom):
            self.assertEqual([c.name for c in job.setting.channels], names)
            self.assertEqual([c.name for c in job.custom_bake_channels], custom)

    def test_failed_preset_preserves_jobs_and_other_jobs_own_their_sources(self):
        first = JobBuilder("Keep first")
        manager = bpy.context.scene.BakeJobs
        second = manager.jobs.add()
        second.name = "Keep second"
        first.enable_channel("rough")
        first.setting.pack_r = "rough"
        manager.job_index = len(manager.jobs) - 1
        self.assertEqual(first.setting.pack_r, "rough")
        names = [job.name for job in manager.jobs]
        index = manager.job_index
        self.assertFalse(load_preset_into_jobs_manager(
            manager, {"jobs": [{"name": "valid"}, {"setting": {"res_x": "bad"}}]}
        ))
        self.assertEqual([job.name for job in manager.jobs], names)
        self.assertEqual(manager.job_index, index)
        self.assertEqual(first.setting.pack_r, "rough")

if __name__ == '__main__':
    unittest.main()

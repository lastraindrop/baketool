
"""End-to-end production workflow tests."""
import unittest
import bpy
import os
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch
from .helpers import cleanup_scene, create_test_object, JobBuilder, ensure_cycles, assert_no_leak
from ..core.engine import JobPreparer, BakeStepRunner

class SuiteProductionWorkflow(unittest.TestCase):
    """
    High-level Integration Tests verifying the actual E2E engine execution.
    NO MOCK DATA. This runs the real blender bake pipeline at ultra-low res.
    """

    @classmethod
    def setUpClass(cls):
        ensure_cycles()
        cls.temp_dir = tempfile.mkdtemp(prefix="bt_test_e2e_")

    @classmethod
    def tearDownClass(cls):
        if os.path.exists(cls.temp_dir):
            shutil.rmtree(cls.temp_dir)

    def setUp(self):
        cleanup_scene()

    def tearDown(self):
        cleanup_scene()

    def color_job(self, obj):
        builder = JobBuilder("Audit").resolution(16).add_objects(obj)
        builder.setting.device = "CPU"
        builder.setting.name_setting = "OBJECT"
        for ch in builder.setting.channels:
            ch.enabled = ch.id == "color"
        return builder.job

    def run_job(self, job):
        errors = []
        queue = JobPreparer.prepare_execution_queue(bpy.context, [job], errors=errors)
        self.assertTrue(queue, errors)
        results = BakeStepRunner(bpy.context).run(queue[0], errors=errors)
        self.assertFalse(errors)
        self.assertTrue(results)
        return results[0]["image"]

    def sentinel(self, material):
        tree = material.node_tree
        tex = tree.nodes.new("ShaderNodeTexImage")
        image = bpy.data.images.new("UserArt", 16, 16)
        image.generated_color = (0, 0, 1, 1)
        tex.image = image
        tree.nodes.active = tex
        return image

    def test_node_bake_isolates_selection_and_slots(self):
        other = create_test_object("Other")
        obj = create_test_object("Target", mat_count=2)
        other.select_set(True)
        obj.data.polygons[0].material_index = 1
        images = [self.sentinel(m) for m in (other.active_material, obj.data.materials[1])]
        before = [im.pixels[:] for im in images]
        tree = obj.active_material.node_tree
        tree.nodes.active = tree.nodes.new("ShaderNodeRGB")
        settings = bpy.context.scene.BakeJobs.node_bake_settings
        settings.res_x = settings.res_y = 16
        settings.use_external_save = False
        self.assertIn("FINISHED", bpy.ops.baketool.selected_node_bake())
        self.assertEqual([im.pixels[:] for im in images], before)
        self.assertEqual(set(bpy.context.selected_objects), {obj, other})

    def test_stale_target_and_missing_output(self):
        other = create_test_object("Other")
        obj = create_test_object("Real")
        image = self.sentinel(other.active_material)
        before = image.pixels[:]
        job = self.color_job(obj)
        job.setting.active_object = other
        job.setting.bake_mode = "COMBINE_OBJECT"
        self.assertEqual(self.run_job(job).name, "Real_color")
        self.assertEqual(image.pixels[:], before)
        job.setting.bake_mode = "SINGLE_OBJECT"
        tree = obj.active_material.node_tree
        tree.nodes.remove(tree.get_output_node("CYCLES"))
        self.sentinel(obj.active_material)
        self.assertFalse(JobPreparer.prepare_execution_queue(bpy.context, [job]))

    def test_surface_and_native_bake_state(self):
        scene = bpy.context.scene
        obj = create_test_object("Surface", color=(1, 0, 0, 1))
        tree = obj.active_material.node_tree
        shader = tree.nodes.new("ShaderNodeBsdfPrincipled")
        shader.inputs["Base Color"].default_value = (0, 1, 0, 1)
        tree.links.new(shader.outputs[0], tree.get_output_node("CYCLES").inputs[0])
        tree.links.new(tree.nodes.new("ShaderNodeValue").outputs[0], shader.inputs["Metallic"]).is_muted = True
        native = scene.render.bake
        original = native.use_selected_to_active, scene.cycles.bake_type
        try:
            native.use_selected_to_active = True
            scene.cycles.bake_type = "NORMAL"
            image = self.run_job(self.color_job(obj))
            self.assertGreater(max(image.pixels[:][1::4]), 0.95)
            self.assertLess(max(image.pixels[:][0::4]), 0.05)
            self.assertTrue(shader.inputs["Metallic"].links[0].is_muted)
            self.assertTrue(native.use_selected_to_active)
            self.assertEqual(scene.cycles.bake_type, "NORMAL")
        finally:
            native.use_selected_to_active, scene.cycles.bake_type = original

    def test_failed_rebake_and_name_collision(self):
        from ..core.engine import BakePassExecutor
        obj = create_test_object("Rebake", color=(1, 0, 0, 1))
        job = self.color_job(obj)
        s = job.setting
        s.use_external_save, s.external_save_path = True, self.temp_dir
        image = self.run_job(job)
        path = Path(image.filepath)
        before = image.pixels[:], path.read_bytes()
        step = JobPreparer.prepare_execution_queue(bpy.context, [job])[0]
        for target in (patch.object(BakePassExecutor, "_execute_blender_bake_op", return_value=False),
                       patch.object(Path, "replace", side_effect=OSError("injected"))):
            errors = []
            with target:
                self.assertFalse(BakeStepRunner(bpy.context).run(step, errors=errors))
            self.assertTrue(errors)
            self.assertEqual((image.pixels[:], path.read_bytes()), before)
        for ch in s.channels:
            ch.enabled = ch.id in {"color", "rough"}
            ch.suffix = "_same"
        self.assertFalse(JobPreparer.prepare_execution_queue(bpy.context, [job]))

    def test_smart_uv_survives_on_copy_only(self):
        obj = create_test_object("Smart")
        obj.data.uv_layers.remove(obj.data.uv_layers.active)
        other = create_test_object("Selected")
        job = self.color_job(obj)
        job.setting.apply_to_scene = job.setting.use_auto_uv = True
        self.run_job(job)
        self.assertFalse(obj.data.uv_layers)
        self.assertEqual(set(bpy.context.selected_objects), {other})
        self.assertEqual(bpy.context.active_object, other)
        layer = bpy.data.objects["Smart_Baked"].data.uv_layers.active
        self.assertTrue(layer.active_render)
        self.assertGreater(len({tuple(d.uv) for d in layer.data}), 2)

    def test_usd_export_writes_model(self):
        if bpy.app.version < (4, 2):
            self.skipTest("Extension USD export requires Blender 4.2+")
        job = self.color_job(create_test_object("RealUSD"))
        s = job.setting
        s.use_external_save, s.external_save_path = True, self.temp_dir
        s.export_model, s.export_format = True, "USD"
        for bind in (True, False):
            s.export_textures_with_model = bind
            self.run_job(job)
            path = Path(self.temp_dir) / "RealUSD.usd"
            self.assertGreater(path.stat().st_size, 0)
            path.unlink()

    def test_cage_preserves_existing_point_attribute(self):
        from ..core.cage_analyzer import CageAnalyzer
        low = create_test_object("Low")
        high = create_test_object("High")
        attrs = low.data.color_attributes
        layer = attrs.new(name="BT_CAGE_ERROR", type="BYTE_COLOR", domain="POINT")
        layer.data[0].color = (0, 0, 1, 1)
        self.assertTrue(CageAnalyzer.run_raycast_analysis(bpy.context, low, [high])[0])
        self.assertEqual(tuple(attrs["BT_CAGE_ERROR"].data[0].color), (0, 0, 1, 1))

    def test_invalid_output_settings(self):
        job = self.color_job(create_test_object("Path"))
        job.setting.use_external_save = True
        self.assertFalse(JobPreparer.prepare_execution_queue(bpy.context, [job]))
        job.setting.use_external_save = False
        job.setting.bake_motion = True
        self.assertFalse(JobPreparer.prepare_execution_queue(bpy.context, [job]))

    def test_cancel_between_channels_restores_scene(self):
        from types import SimpleNamespace
        from ..core.execution import BakeModalOperator
        scene = bpy.context.scene
        obj = create_test_object("Interrupt")
        job = self.color_job(obj)
        for ch in job.setting.channels:
            ch.enabled = ch.id in {"color", "rough"}
        job.setting.apply_to_scene = True
        op = BakeModalOperator()
        op.bake_queue = JobPreparer.prepare_execution_queue(bpy.context, [job])
        op.total_steps = len(op.bake_queue)
        op._step_images, op._step_errors, op._channel_index = {}, [], 0
        op._original_scene = scene
        op._original_frame, op._original_subframe = scene.frame_current, scene.frame_subframe
        scene.is_baking = True
        try:
            for key in ("TIMER", "ESC", "Y"):
                status = op.modal(bpy.context, SimpleNamespace(type=key, value="PRESS"))
            self.assertEqual(status, {"CANCELLED"})
            self.assertFalse(scene.is_baking)
            self.assertEqual(len(op._step_images), 1)
            self.assertNotIn("Interrupt_Baked", bpy.data.objects)
            self.assertEqual(len(obj.data.uv_layers), 1)
            self.assertFalse(any(n.get("is_bt_temp") for n in obj.active_material.node_tree.nodes))
        finally:
            scene.is_baking = False

    def test_preset_cannot_request_exit(self):
        from ..preset_handler import load_preset_into_jobs_manager
        jobs = bpy.context.scene.BakeJobs
        self.assertTrue(load_preset_into_jobs_manager(jobs, {"setting": {"save_and_quit": True}}))
        self.assertFalse(getattr(jobs.jobs[0].setting, "save_and_quit", False))

    def test_non_udim_add_skips_mesh_scan(self):
        from ..core.common import manage_objects_logic
        obj = create_test_object("NoScan")
        s = JobBuilder().setting
        with patch("baketool.core.udim_utils.detect_object_udim_tile") as scan:
            manage_objects_logic(s, "ADD", [obj])
            scan.assert_not_called()

    def test_modal_preview_and_saved_pixels_match(self):
        from ..core.execution import BakeModalOperator

        scene = bpy.context.scene
        obj = create_test_object("PreviewSaved", color=(1, 0, 0, 1))
        builder = JobBuilder("Preview saved").resolution(16).add_objects(obj).save_to(self.temp_dir)
        for channel in builder.setting.channels:
            channel.enabled = channel.id == "color"
        builder.setting.device = "CPU"
        material = obj.active_material
        builder.setting.use_preview = True
        queue = JobPreparer.prepare_execution_queue(bpy.context, [builder.job])
        self.assertEqual(obj.active_material, material)
        op = BakeModalOperator()
        op.total_steps = len(queue)
        op._process_single_step(bpy.context, queue[0])
        self.assertFalse(op.failed_steps)
        result = scene.baked_image_results[-1]
        disk = bpy.data.images.load(result.filepath, check_existing=False)
        try:
            self.assertGreater(max(result.image.pixels[:][0::4]), 0.95)
            self.assertEqual(list(result.image.pixels[:]), list(disk.pixels[:]))
        finally:
            bpy.data.images.remove(disk)

    def test_synchronous_partial_bake_preserves_output_but_fails(self):
        from ..core.engine import BakePassExecutor
        from ..core.execution import run_synchronously

        obj = create_test_object("Partial", color=(1, 0, 0, 1))
        builder = JobBuilder("Partial").resolution(8).add_objects(obj).save_to(self.temp_dir)
        builder.setting.name_setting = "OBJECT"
        builder.setting.device = "CPU"
        for channel in builder.setting.channels:
            channel.enabled = channel.id in {"color", "rough"}
        queue = JobPreparer.prepare_execution_queue(bpy.context, [builder.job])
        execute = BakePassExecutor.execute

        def bake_pass(context, setting, task, channel, *args):
            if channel["id"] == "rough":
                return None
            return execute(context, setting, task, channel, *args)

        errors = []
        with patch.object(BakePassExecutor, "execute", side_effect=bake_pass):
            self.assertFalse(run_synchronously(bpy.context, queue, errors))
        self.assertEqual(len(errors), 1)
        self.assertFalse(bpy.context.scene.is_baking)
        self.assertTrue(list(Path(self.temp_dir).glob("Partial*.png")))

    def test_texture_encoding_is_independent_of_view_transform(self):
        from ..core.image_manager import save_image, set_image

        scene = bpy.context.scene
        view = scene.view_settings
        original = (view.view_transform, view.look, view.exposure, view.gamma)
        alternate = "AgX" if bpy.app.version >= (4, 0, 0) else "Filmic"
        try:
            for space, floating, value in (("sRGB", False, 0.18), ("Non-Color", True, 0.5)):
                image = set_image(f"Encoding_{space}", 4, 4, full=floating, space=space)
                image.pixels[:] = [value, value, value, 1] * 16
                samples = []
                for transform in ("Standard", alternate):
                    view.view_transform = transform
                    view.exposure = 1.25
                    path = save_image(image, self.temp_dir, save_copy=True)
                    self.assertTrue(path)
                    self.assertEqual(view.view_transform, transform)
                    self.assertEqual(view.exposure, 1.25)
                    loaded = bpy.data.images.load(path, check_existing=False)
                    try:
                        loaded.colorspace_settings.name = space
                        samples.append(loaded.pixels[0])
                    finally:
                        bpy.data.images.remove(loaded)
                for sample in samples:
                    self.assertAlmostEqual(sample, value, delta=1 / 255)
        finally:
            view.view_transform, view.look, view.exposure, view.gamma = original

    def test_udim_tiles_contain_distinct_baked_pixels(self):
        if bpy.app.version < (3, 4, 0):
            self.skipTest("Tiled pixel verification requires Blender 3.4 or newer")
        red = create_test_object("TileRed", color=(1, 0, 0, 1))
        green = create_test_object("TileGreen", location=(3, 0, 0), color=(0, 1, 0, 1))
        for loop in green.data.uv_layers.active.data:
            loop.uv.x += 1
        red.select_set(True)
        bpy.ops.object.join()
        obj = bpy.context.active_object
        builder = JobBuilder("Two tiles").mode("UDIM").resolution(16).add_objects(obj).save_to(self.temp_dir)
        builder.setting.device = "CPU"
        for channel in builder.setting.channels:
            channel.enabled = channel.id == "color"
        queue = JobPreparer.prepare_execution_queue(bpy.context, [builder.job])
        errors = []
        results = BakeStepRunner(bpy.context).run(queue[0], errors=errors)
        self.assertFalse(errors)
        self.assertEqual(len(results), 1)
        for tile, component in ((1001, 0), (1002, 1)):
            path = results[0]["path"].replace("<UDIM>", str(tile))
            image = bpy.data.images.load(path, check_existing=False)
            try:
                pixels = image.pixels[:]
                self.assertGreater(max(pixels[component::4]), 0.95)
                self.assertLess(max(pixels[1 - component::4]), 0.05)
            finally:
                bpy.data.images.remove(image)

    def test_modal_animation_finishes_and_restores_frame(self):
        from ..core.execution import BakeModalOperator

        scene = bpy.context.scene
        obj = create_test_object("Sequence")
        base = obj.active_material.node_tree.nodes.get("Principled BSDF").inputs["Base Color"]
        base.default_value = (1, 0, 0, 1)
        base.keyframe_insert("default_value", frame=1)
        base.default_value = (0, 1, 0, 1)
        base.keyframe_insert("default_value", frame=2)

        builder = JobBuilder("Sequence").resolution(8).add_objects(obj).save_to(self.temp_dir)
        setting = builder.setting
        for channel in setting.channels:
            channel.enabled = channel.id == "color"
        setting.device = "CPU"
        setting.bake_motion = setting.bake_motion_use_custom = True
        setting.bake_motion_start, setting.bake_motion_last = 1, 2
        scene.frame_set(9, subframe=0.25)
        op = BakeModalOperator()
        op._original_frame, op._original_subframe = 9, 0.25
        op.bake_queue = JobPreparer.prepare_execution_queue(bpy.context, [builder.job])
        op.total_steps = len(op.bake_queue)
        self.assertEqual(op.total_steps, 2)
        for op.current_step_idx, step in enumerate(op.bake_queue):
            op._process_single_step(bpy.context, step)
        self.assertFalse(op.failed_steps)
        image, info = next(iter(op.sequence_tracking.items()))
        op.finish(bpy.context)
        self.assertEqual(scene.bake_status, "Finished")
        self.assertEqual((scene.frame_current, scene.frame_subframe), (9, 0.25))
        self.assertEqual(image.source, "SEQUENCE")
        for index, component in ((1, 0), (2, 1)):
            path = info["first_path"].replace("_0001.png", f"_{index:04}.png")
            frame = bpy.data.images.load(path, check_existing=False)
            try:
                pixels = frame.pixels[:]
                self.assertGreater(max(pixels[component::4]), 0.95)
                self.assertLess(max(pixels[1 - component::4]), 0.05)
            finally:
                bpy.data.images.remove(frame)

    def test_full_pipeline_execution(self):
        """
        [E2E] Run complete bake loops for major architectures.
        Verifies: Builder -> Preparer -> Runner -> Result IO.
        """
        # Test Cases: (Mode, Architecture Name, Mat Count)
        test_cases = [
            ('SINGLE_OBJECT', "Single_E2E", 1),
            ('SELECT_ACTIVE', "HiLow_E2E", 1),
            ('UDIM', "UDIM_E2E", 1),
            ('SINGLE_OBJECT', "MultiMat_E2E", 3)
        ]

        for mode, name, mat_count in test_cases:
            # UDIM baking is notoriously unstable in background mode for 3.3.
            # We skip it for 3.3 in E2E to achieve stable CI signaling for production-ready core.
            if mode == 'UDIM' and bpy.app.version < (3, 4, 0):
                continue

            with self.subTest(mode=mode):
                with assert_no_leak(self):
                    cleanup_scene() # Fresh start

                    # 1. Setup Scene Data
                    obj = create_test_object(name, color=(1, 0, 0, 1), mat_count=mat_count)
                    objs = [obj]

                    if mode == 'SELECT_ACTIVE':
                        high = create_test_object(f"{name}_High", location=(0,0,0.1), color=(0, 1, 0, 1))
                        objs = [high] # High poly is the source

                    # 2. Build Job
                    builder = JobBuilder(name)
                    builder.mode(mode).type('BASIC').resolution(32)
                    builder.add_objects(objs)
                    builder.save_to(self.temp_dir, format='PNG')

                    if mode == 'UDIM':
                        builder.setting.use_udim = True

                    builder.setting.name_setting = 'CUSTOM'
                    builder.setting.custom_name = name

                    if mode == 'SELECT_ACTIVE':
                        builder.setting.active_object = obj # Low poly is target

                    job = builder.build()

                    # 3. Prepare & Execute Engine
                    queue = JobPreparer.prepare_execution_queue(bpy.context, [job])
                    self.assertGreater(len(queue), 0, f"Preparation failed for {mode}")

                    runner = BakeStepRunner(bpy.context)
                    for i, step in enumerate(queue):
                        results = runner.run(step, queue_idx=i)
                        from ..core.execution import add_bake_result_to_ui
                        for res in results:
                            add_bake_result_to_ui(bpy.context, res['image'], res['type'], res['obj'], res['path'], res.get('meta'))

                    # 4. Final Assertions
                    scene = bpy.context.scene
                    self.assertGreater(len(scene.baked_image_results), 0, "No result added to UI list")

                    res = scene.baked_image_results[-1]
                    self.assertEqual(res.res_x, 32)
                    self.assertIsNotNone(res.image, "Baked image is None")
                    self.assertTrue(res.duration > 0, "Duration was not tracked")

                    # File existence check
                    abs_path = bpy.path.abspath(res.filepath)
                    if "<UDIM>" in abs_path:
                        found = any(os.path.exists(abs_path.replace("<UDIM>", str(t))) for t in [1001, 1002])
                        self.assertTrue(found, f"UDIM tiles not found on disk: {res.filepath}")
                    else:
                        self.assertTrue(os.path.exists(abs_path), f"File not found on disk: {res.filepath}")

                    if mode != 'SELECT_ACTIVE':
                        self.assertIn(name, res.image.name)

                    # Ensure cleanup happens BEFORE checking for leaks
                    cleanup_scene()

    def test_export_formats(self):
        """Verify different export formats are rendered and written correctly."""
        formats_to_test = ['PNG', 'JPEG', 'OPEN_EXR', 'TIFF']
        for fmt in formats_to_test:
            with self.subTest(format=fmt):
                with assert_no_leak(self):
                    cleanup_scene()
                    obj = create_test_object(f"Fmt_{fmt}")
                    builder = JobBuilder(f"Job_{fmt}")
                    builder.mode('SINGLE_OBJECT').type('BASIC').resolution(16)
                    builder.add_objects([obj])
                    builder.save_to(self.temp_dir, format=fmt)
                    builder.enable_channel('diff')
                    job = builder.build()

                    queue = JobPreparer.prepare_execution_queue(bpy.context, [job])
                    runner = BakeStepRunner(bpy.context)
                    for i, step in enumerate(queue):
                        runner.run(step, queue_idx=i)

                    files = os.listdir(self.temp_dir)
                    ext_map = {'PNG': '.png', 'JPEG': '.jpg', 'OPEN_EXR': '.exr', 'TIFF': '.tif'}
                    target_ext = ext_map.get(fmt, '.png')
                    found = any(f.endswith(target_ext) or f.endswith(target_ext + 'f') for f in files)
                    self.assertTrue(found, f"Output file for format {fmt} not generated. Dir contents: {files}")

                    # Cleanup WITHIN the leak context to avoid false positives
                    cleanup_scene()

    def test_denoise_integration_trigger(self):
        """Verify that use_denoise=True triggers the denoise post-processor."""
        from ..core.engine import BakePostProcessor

        call_count = 0
        original_apply = BakePostProcessor.apply_denoise

        def mock_apply(context, image, **kwargs):
            nonlocal call_count
            call_count += 1
            return original_apply(context, image, **kwargs)

        BakePostProcessor.apply_denoise = mock_apply

        try:
            with assert_no_leak(self):
                cleanup_scene()
                obj = create_test_object("DenoiseTest")
                builder = JobBuilder("DenoiseJob")
                builder.mode('SINGLE_OBJECT').resolution(16).add_objects([obj])
                builder.denoise(True)
                builder.enable_channel('diff')
                job = builder.build()

                queue = JobPreparer.prepare_execution_queue(bpy.context, [job])
                runner = BakeStepRunner(bpy.context)
                for i, step in enumerate(queue):
                    runner.run(step, queue_idx=i)

                self.assertGreater(call_count, 0, "BakePostProcessor.apply_denoise was NOT called despite use_denoise=True")

                cleanup_scene()
        finally:
            BakePostProcessor.apply_denoise = original_apply

    def test_full_gltf_export_loop(self):
        """[E2E] Verify the Zero-Friction Delivery Pipeline (GLB Exporter)."""
        try:
            import addon_utils
            addon_utils.enable("io_scene_gltf2")
        except Exception:
            self.skipTest("GLTF2 addon not available in this environment")

        if not hasattr(bpy.ops.export_scene, "gltf"):
            self.skipTest("GLTF export operator not available")

        with self.subTest("GLB_Export_Textures"):
            with assert_no_leak(self):
                cleanup_scene()
                obj = create_test_object("GLB_Export_Test", color=(0, 0, 1, 1), mat_count=1)

                builder = JobBuilder("Job_GLB")
                builder.mode('SINGLE_OBJECT').type('BASIC').resolution(16)
                builder.add_objects([obj])

                # Setup specific export flags
                s = builder.setting
                s.use_external_save = True
                s.external_save_path = self.temp_dir
                s.apply_to_scene = False # Crucial: do not apply to scene, test isolation
                s.export_model = True
                s.export_format = 'GLB'
                s.export_textures_with_model = True
                s.create_new_folder = False
                s.name_setting = 'OBJECT' # Force consistent filename for test assertion

                builder.enable_channel('diff')
                job = builder.build()

                queue = JobPreparer.prepare_execution_queue(bpy.context, [job])
                runner = BakeStepRunner(bpy.context)
                for i, step in enumerate(queue):
                    runner.run(step, queue_idx=i)

                # Verify export existence
                expected_filepath = os.path.join(self.temp_dir, "GLB_Export_Test.glb")
                self.assertTrue(os.path.exists(expected_filepath), "GLB File was not exported!")

                # Check size to ensure it's not a tiny mesh without textures (typically > 300 bytes)
                size = os.path.getsize(expected_filepath)
                self.assertGreater(size, 200, "GLB File seems too small to contain a mesh + embedded PBR textures")

                # Also verify the original object did NOT get a baked material since apply_to_scene=False
                mat_name = obj.material_slots[0].material.name if obj.material_slots else ""
                self.assertNotIn("Baked", mat_name, "Original object was polluted despite apply_to_scene=False!")

                cleanup_scene()

    def test_output_subfolder_creation(self):
        """Verify that create_new_folder correctly nests output files."""
        with assert_no_leak(self):
            cleanup_scene()
            obj = create_test_object("FolderTest")
            builder = JobBuilder("FolderJob")
            builder.mode('SINGLE_OBJECT').resolution(16).add_objects([obj])
            builder.save_to(self.temp_dir)
            builder.folder("my_subfolder")
            builder.enable_channel('diff')
            job = builder.build()

            queue = JobPreparer.prepare_execution_queue(bpy.context, [job])
            runner = BakeStepRunner(bpy.context)
            for i, step in enumerate(queue):
                runner.run(step, queue_idx=i)

            subfolder_path = os.path.join(self.temp_dir, "my_subfolder")
            self.assertTrue(os.path.isdir(subfolder_path), f"Subfolder was not created: {subfolder_path}")

            files = os.listdir(subfolder_path)
            self.assertGreater(len(files), 0, f"No files found in subfolder: {subfolder_path}")

            cleanup_scene()

    def test_crash_recovery_resilience(self):
        with assert_no_leak(self):
            from ..state_manager import BakeStateManager
            mgr = BakeStateManager()
            mgr.finish_session()

        # Write a malformed log file and verify reads stay safe.
        mgr._write({'invalid': 'data', 'status': 'CORRUPTED'})
        self.assertTrue(mgr.has_crash_record())
        try:
            data = mgr.read_log()
            self.assertIsNotNone(data)
            mgr.finish_session()
        except Exception as e:
            self.fail(f"State manager crashed with malformed data: {e}")

    def test_animation_bake_2_frames(self):
        """[E2E] Verify sequential animation baking for 2 frames."""
        with assert_no_leak(self):
            cleanup_scene()
            obj = create_test_object("AnimObj")
            builder = JobBuilder("AnimJob")
            builder.mode('SINGLE_OBJECT').resolution(16)
            builder.add_objects([obj])
            builder.save_to(self.temp_dir)

            s = builder.setting
            s.bake_motion = True
            s.bake_motion_use_custom = True
            s.bake_motion_start = 1
            s.bake_motion_last = 2
            s.bake_motion_digit = 4
            s.bake_motion_separator = '_'

            builder.enable_channel('diff')
            job = builder.build()

            queue = JobPreparer.prepare_execution_queue(bpy.context, [job])
            self.assertEqual(len(queue), 2)

            runner = BakeStepRunner(bpy.context)
            for i, step in enumerate(queue):
                runner.run(step, queue_idx=i)

            files = os.listdir(self.temp_dir)
            self.assertTrue(any("0001" in f for f in files), f"Frame 1 not found: {files}")
            self.assertTrue(any("0002" in f for f in files), f"Frame 2 not found: {files}")

            cleanup_scene()

    def test_split_material_3_mats_e2e(self):
        """[E2E] Verify SPLIT_MATERIAL mode with 3 materials."""
        with assert_no_leak(self):
            cleanup_scene()
            obj = create_test_object("SplitObj", mat_count=3)
            builder = JobBuilder("SplitJob")
            builder.mode('SPLIT_MATERIAL').resolution(16)
            builder.add_objects([obj])
            builder.save_to(self.temp_dir)
            builder.enable_channel('diff')
            job = builder.build()

            queue = JobPreparer.prepare_execution_queue(bpy.context, [job])
            self.assertEqual(len(queue), 3)

            runner = BakeStepRunner(bpy.context)
            for i, step in enumerate(queue):
                runner.run(step, queue_idx=i)

            # Precise search: only match files starting with SplitObj_Mat_SplitObj and containing 'color'
            files = [f for f in os.listdir(self.temp_dir) if "color" in f.lower() and f.startswith("SplitObj_Mat_SplitObj")]
            self.assertEqual(len(files), 3, f"Expected 3 color files for Split Material, found: {files}. Total in dir: {os.listdir(self.temp_dir)}")

            cleanup_scene()

    def test_combine_objects_2_objs_e2e(self):
        """[E2E] Verify COMBINE_OBJECT mode with 2 objects generates combined queue."""
        with assert_no_leak(self):
            cleanup_scene()
            obj1 = create_test_object("CombineObj1", location=(0, 0, 0))
            obj2 = create_test_object("CombineObj2", location=(0, 1, 0))
            builder = JobBuilder("CombineJob")
            builder.mode('COMBINE_OBJECT').resolution(16)
            builder.add_objects([obj1, obj2])
            builder.save_to(self.temp_dir)
            builder.enable_channel('diff')
            job = builder.build()

            queue = JobPreparer.prepare_execution_queue(bpy.context, [job])
            # COMBINE_OBJECT merges objects into one bake pass per channel
            self.assertGreater(len(queue), 0, "Preparation failed for COMBINE_OBJECT")

            runner = BakeStepRunner(bpy.context)
            for i, step in enumerate(queue):
                runner.run(step, queue_idx=i)

            files = os.listdir(self.temp_dir)
            self.assertTrue(
                any('CombineObj1' in f or 'CombineObj2' in f for f in files),
                f"No output files found for combined objects: {files}",
            )

            cleanup_scene()

    def test_library_material_protection_skip(self):
        """Verify that objects with Library materials handle protection setup safely."""
        with assert_no_leak(self):
            cleanup_scene()
            obj = create_test_object("LibObj")
            from ..core.node_manager import NodeGraphHandler
            try:
                with NodeGraphHandler([obj]) as h:
                    h.setup_protection()
            except Exception as e:
                self.fail(f"NodeGraphHandler protection failed: {e}")

            cleanup_scene()

if __name__ == '__main__':
    unittest.main()

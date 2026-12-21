"""Core bake engine: context, execution, pass orchestration, and model export."""
import bpy
import logging
import tempfile
import time
import numpy as np
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from .common import (
    get_safe_base_name,
    check_objects_uv,
    safe_context_override,
    SceneSettingsContext,
    ValidationResult,
    apply_baked_result,
    log_error,
)
from .image_manager import commit_image, link_saved_image, output_filename, result_name, set_image, save_image
from .math_utils import (
    get_image_pixels_as_numpy,
    process_pbr_numpy,
    setup_mesh_attribute,
    pack_channels_numpy,
    calculate_cage_proximity,
)
from .uv_manager import (
    get_active_uv_udim_tiles,
    UDIMPacker,
    UVLayoutManager,
)
from .shading import remove_preview
from .bake_types import BakeStep, BakeTask
from .udim_utils import detect_object_udim_tile
from .node_manager import NodeGraphHandler
from ..constants import (
    UI_MESSAGES,
    CHANNEL_BAKE_INFO,
    CHANNEL_MESH_TYPE_MAP,
    DATA_BAKE_FORCE_SINGLE_SAMPLE,
    SYSTEM_NAMES,
)
from . import compat

logger = logging.getLogger(__name__)

# --- Runtime Proxies (For Quick Bake) ---
class RuntimeBakeObject:
    """Runtime proxy for BakeObject without modifying scene data."""

    def __init__(self, obj: bpy.types.Object, tile: int = 1001):
        """Initialize runtime bake object proxy.

        Args:
            obj: Blender object being proxied.
            tile: UDIM tile number.
        """
        self.bakeobject = obj
        self.udim_tile = tile
        self.override_size = False
        self.udim_width = 1024
        self.udim_height = 1024


class RuntimeJobSettingProxy:
    """Runtime proxy for BakeJobSetting that wraps an object list.

    Allows Quick Bake to use a different object list without modifying
    the actual job settings.
    """

    def __init__(
        self,
        original_setting: Any,
        override_objects: List[bpy.types.Object],
        override_active: Optional[bpy.types.Object],
    ):
        self._orig = original_setting
        self.bake_objects = [
            RuntimeBakeObject(
                o, detect_object_udim_tile(o) if original_setting.bake_mode == "UDIM" else 1001
            )
            for o in override_objects
        ]
        self.active_object = override_active

    def __getattr__(self, name):
        if "_orig" not in self.__dict__:
            raise AttributeError(name)
        return getattr(self._orig, name)


class RuntimeJobProxy:
    """Runtime proxy for BakeJob that wraps a setting proxy.

    Provides a job-like interface for Quick Bake without modifying
    the actual job settings.
    """

    def __init__(self, original_job: Any, setting_proxy: RuntimeJobSettingProxy):
        self._orig = original_job
        self.setting = setting_proxy
        self.name = original_job.name + " (Quick)"
        self.custom_bake_channels = original_job.custom_bake_channels

    def __getattr__(self, name):
        if "_orig" not in self.__dict__:
            raise AttributeError(name)
        return getattr(self._orig, name)


# --- Logic Classes ---


class BakePostProcessor:
    """Post-processing operations for baked images.

    Handles high-level image manipulation after the core Blender bake process
    is complete, such as denoising using the Cycles compositor.
    """

    @staticmethod
    def apply_denoise(
        context: bpy.types.Context,
        image: bpy.types.Image,
        reuse_scene: Optional[bpy.types.Scene] = None
    ) -> None:
        """Apply denoising to a baked image using Cycles compositor.

        Optimized image denoising. Reuses scene if provided to avoid high overhead
        of scene creation/deletion.

        Args:
            context: Blender context.
            image: Baked image to denoise.
            reuse_scene: Optional existing temp scene to reuse (avoids overhead).
        """
        if not image:
            return

        if bpy.app.background:
            logger.warning("BakeNexus: Denoise is unavailable in background mode.")
            return

        # Blender 3.6 has known crashes with denoise compositor
        # Skip denoise on this version to prevent access violation
        if compat.is_blender_3():
            logger.warning(
                "BakeNexus: Skipping denoise on Blender 3.6 (known crash issue)"
            )
            return

        # 1. Ensure temporary scene exists
        is_temp = reuse_scene is None or not reuse_scene.get("is_bt_denoise")
        tmp_scene = bpy.data.scenes.new(name=SYSTEM_NAMES["DENOISE_SCENE"]) if is_temp else reuse_scene
        try:
            tmp_scene.render.engine = "CYCLES"
            tmp_scene.cycles.samples = 1
            tmp_scene.render.resolution_x = image.size[0]
            tmp_scene.render.resolution_y = image.size[1]
            tmp_scene.render.resolution_percentage = 100
            # Use version-safe compositor tree accessor
            tree = compat.get_compositor_tree(tmp_scene)

            if not tree:
                raise RuntimeError("Could not create compositor node tree for denoising.")

            nodes = tree.nodes
            links = tree.links
            nodes.clear()

            # 2. Setup nodes
            n_img = nodes.new("CompositorNodeImage")
            n_img.image = image

            n_denoise = nodes.new("CompositorNodeDenoise")

            # --- B5.0 COMPOSITE NODE FIX ---
            comp_type = "CompositorNodeComposite"
            if compat.is_blender_5():
                comp_type = "NodeGroupOutput"

            n_comp = nodes.new(comp_type)

            links.new(n_img.outputs[0], n_denoise.inputs[0])
            links.new(n_denoise.outputs[0], n_comp.inputs[0])

            if tmp_scene.camera is None:
                cam_data = bpy.data.cameras.new(SYSTEM_NAMES["DENOISE_CAMERA"])
                cam_obj = bpy.data.objects.new(SYSTEM_NAMES["DENOISE_CAMERA"], cam_data)
                tmp_scene.collection.objects.link(cam_obj)
                tmp_scene.camera = cam_obj

            # Blender 5.3 can leave Viewer Node at its initial 256², even after
            # FINISHED. Read only this render, never a stale global viewer.
            fmt = tmp_scene.render.image_settings
            srgb_bytes = not image.is_float and image.colorspace_settings.name == "sRGB"
            fmt.file_format = "PNG" if srgb_bytes else "OPEN_EXR"
            fmt.color_mode = "RGBA"
            fmt.color_depth = "8" if srgb_bytes else "32"
            if srgb_bytes:
                tmp_scene.view_settings.view_transform = "Standard"
                tmp_scene.render.dither_intensity = 0
            with tempfile.TemporaryDirectory(prefix="bt-denoise-") as directory:
                path = Path(directory) / ("result.png" if srgb_bytes else "result.exr")
                tmp_scene.render.filepath = str(path)
                with context.temp_override(scene=tmp_scene):
                    if "FINISHED" not in bpy.ops.render.render(scene=tmp_scene.name, write_still=True):
                        raise RuntimeError("Denoise render cancelled.")
                result = bpy.data.images.load(str(path), check_existing=False)
                try:
                    if tuple(result.size) != tuple(image.size):
                        raise RuntimeError("Incompatible denoise render size.")
                    pixels = get_image_pixels_as_numpy(result)
                finally:
                    bpy.data.images.remove(result)
            image.pixels.foreach_set(pixels.ravel())
            image.update()

        finally:
            if is_temp:
                BakePostProcessor.cleanup_scene(tmp_scene)

    @staticmethod
    def cleanup_scene(scene):
        group = getattr(scene, "compositing_node_group", None)
        camera = scene.camera
        bpy.data.scenes.remove(scene, do_unlink=True)
        if group and not group.users:
            bpy.data.node_groups.remove(group)
        if camera and not camera.users:
            data = camera.data
            bpy.data.objects.remove(camera)
            if not data.users:
                bpy.data.cameras.remove(data)


class BakeStepRunner:
    """Executes a single bake step with full context management.

    Handles context switching, UV layout setup, node graph manipulation,
    bake execution, result saving, and channel packing. Orchestrates the
    entire lifecycle of a single channel bake.
    """

    def __init__(
        self,
        context: Optional[bpy.types.Context] = None,
        scene: Optional[bpy.types.Scene] = None,
    ):
        """Initialize bake step runner.

        Args:
            context: Blender context. Uses bpy.context if None.
            scene: Target scene. Uses context.scene if None.
        """
        self.context = context if context else bpy.context
        self.scene = scene if scene else self.context.scene

    def run(self, step: BakeStep, state_mgr: Any = None, queue_idx: int = 0, *,
            errors=None, channel_index=None, baked_images=None) -> List[Dict[str, Any]]:
        """Execute a single Step and return the generated results.

        Args:
            step: The bake step configuration (namedtuple).
            state_mgr: Optional state manager for progress tracking.
            queue_idx: Index of the step in the execution queue.
            channel_index: Modal callers run one channel per timer event.
            baked_images: Completed channel images shared across modal events.

        Returns:
            List[Dict[str, Any]]: List of dicts containing image data and metadata.
        """
        job, task, channels, f_info = (
            step.job,
            step.task,
            step.channels,
            step.frame_info,
        )
        scene = self.scene
        if errors is None:
            errors = []
        if f_info:
            scene.frame_set(f_info["frame"])

        results: List[Dict[str, Any]] = []
        if baked_images is None:
            baked_images = {}
        final = channel_index is None or channel_index == len(channels) - 1
        array_cache: Dict[bpy.types.Image, np.ndarray] = {}

        uv_objects = [task.active_obj] if job.setting.bake_mode == "SELECT_ACTIVE" else list(task.objects)
        baked_uv = None

        with ExitStack() as stack:
            stack.enter_context(BakeContextManager(self.context, job.setting))
            stack.enter_context(UVLayoutManager(uv_objects, job.setting, self.context))
            if job.setting.use_auto_uv and (job.setting.apply_to_scene or job.setting.export_model):
                layer = task.active_obj.data.uv_layers.active
                baked_uv = np.empty(len(layer.data) * 2, dtype=np.float32)
                layer.data.foreach_get("uv", baked_uv)
            stack.enter_context(
                safe_context_override(self.context, task.active_obj, task.objects)
            )

            udim_tiles = (
                get_active_uv_udim_tiles(task.objects)
                if job.setting.bake_mode == "UDIM" else None
            )
            if udim_tiles and len(udim_tiles) > 1 and JobPreparer._uses_pixel_postprocessing(job.setting, channels):
                errors.append(f"{job.name}: post-processing is unsupported for multiple UDIM tiles.")
                return results
            handler = stack.enter_context(NodeGraphHandler(task.materials))

            handler.setup_protection(uv_objects, task.materials)

            # Persistent denoise scene for the duration of this step
            denoise_scene = None
            if job.setting.use_denoise and not bpy.app.background:
                denoise_scene = bpy.data.scenes.new(name=SYSTEM_NAMES["DENOISE_SCENE"])
                denoise_scene["is_bt_denoise"] = True
                stack.callback(BakePostProcessor.cleanup_scene, denoise_scene)

            total_ch = len(channels)
            indices = range(total_ch) if channel_index is None else (channel_index,)
            for i in indices:
                c = channels[i]
                # Update UI status with channel info
                scene.bake_status = (
                    f"[{i + 1}/{total_ch}] Baking {c['name']} - {task.base_name}"
                )

                start_time = time.time()

                if state_mgr:
                    try:
                        state_mgr.update_step(
                            i, task.active_obj.name, c["name"], queue_idx
                        )
                    except (AttributeError, RuntimeError) as e:
                        logger.debug(f"Failed to update state: {e}")

                try:
                    img = BakePassExecutor.execute(
                        self.context, job.setting, task, c, handler, baked_images,
                        udim_tiles, array_cache,
                    )
                except (RuntimeError, ValueError) as error:
                    errors.append(f"{job.name} / {task.base_name} / {c['name']}: {error}")
                    continue
                bake_duration = time.time() - start_time

                if img:
                    try:
                        if job.setting.use_denoise:
                            scene.bake_status = f"[{i + 1}/{total_ch}] Denoising {c['name']}..."
                            BakePostProcessor.apply_denoise(self.context, img, reuse_scene=denoise_scene)
                        save_start = time.time()
                        path = self._handle_save(job.setting, task, img, f_info)
                    except (RuntimeError, ValueError, TypeError, OSError) as error:
                        BakePassExecutor._cleanup_failed_image(img, True)
                        errors.append(f"{job.name} / {task.base_name} / {c['name']}: {error}")
                        continue
                    baked_images[BakePassExecutor.get_result_key(c)] = img
                    save_duration = time.time() - save_start

                    total_duration = bake_duration + save_duration

                    # Package metadata
                    results.append(
                        {
                            "image": img,
                            "type": c["name"],
                            "obj": task.active_obj.name,
                            "path": path,
                            "meta": {
                                "res_x": img.size[0],
                                "res_y": img.size[1],
                                "samples": (
                                    1
                                    if c["id"] in DATA_BAKE_FORCE_SINGLE_SAMPLE
                                    else int(job.setting.sample)
                                ),
                                "duration": total_duration,
                                "bake_time": bake_duration,
                                "save_time": save_duration,
                                "bake_type": str(job.setting.bake_type),
                                "device": str(job.setting.device),
                            },
                        }
                    )
                else:
                    errors.append(f"{job.name} / {task.base_name}: no image for {c['name']}.")

            if final and job.setting.use_packing:
                scene.bake_status = f"Packing Channels... - {task.base_name}"
                try:
                    packed_res = self._handle_channel_packing(
                        job.setting, task, baked_images, f_info, array_cache, udim_tiles
                    )
                except RuntimeError as error:
                    packed_res = None
                    logger.error("Could not save packed image: %s", error)
                if packed_res:
                    results.append(packed_res)
                else:
                    errors.append(f"{job.name} / {task.base_name}: channel packing failed.")

        if final and not errors:
            try:
                applied = self._handle_post_bake(job, task, baked_images, f_info, baked_uv)
            except RuntimeError as error:
                applied = False
                logger.exception("Could not apply baked result: %s", error)
            if not applied:
                errors.append(f"{job.name} / {task.base_name}: could not apply or export the baked result.")

        if final and not f_info and job.setting.use_external_save:
            for image in baked_images.values():
                link_saved_image(image)
        return results

    def _handle_save(self, s: Any, task: BakeTask, img: bpy.types.Image, f_info: Optional[Dict]) -> str:
        """Internal helper to save a baked image.

        Args:
            s: BakeJobSetting object.
            task: Current bake task.
            img: Image to save.
            f_info: Animation frame info if applicable.

        Returns:
            String path to the saved file.
        """
        path = ""
        if s.use_external_save:
            path = save_image(
                img,
                s.external_save_path,
                folder=s.create_new_folder,
                folder_name=s.folder_name if s.create_new_folder else task.folder_name,
                file_format=s.external_save_format,
                motion=bool(f_info),
                frame=f_info["save_idx"] if f_info else 0,
                fillnum=f_info["digits"] if f_info else 4,
                separator=s.bake_motion_separator,
                save=True,
                color_depth=s.color_depth,
                color_mode=s.color_mode,
                quality=s.quality,
                exr_code=s.exr_code,
                tiff_codec=s.tiff_codec,
                scene=self.scene,
            )
            if not path:
                raise RuntimeError(f"Failed to save baked image '{img.name}'.")
        else:
            img.pack()
        commit_image(img)
        return path

    def _handle_channel_packing(
        self, s: Any, task: BakeTask, baked_images: Dict[str, bpy.types.Image],
        f_info: Optional[Dict], array_cache: Dict,
        udim_tiles: Optional[List[int]] = None,
    ) -> Optional[Dict]:
        """Internal helper to pack multiple channels into one image.

        Args:
            s: BakeJobSetting object.
            task: Current bake task.
            baked_images: Collection of already baked channel images.
            f_info: Animation frame info.
            array_cache: Cache for NumPy arrays to avoid redundant conversions.

        Returns:
            Result dict for the packed image or None.
        """
        pack_map = {}
        for idx, source in enumerate((s.pack_r, s.pack_g, s.pack_b, s.pack_a)):
            src_id = BakePassExecutor.normalize_source_id(source, baked_images)
            if src_id == "NONE":
                continue
            if src_id not in baked_images:
                return None
            pack_map[idx] = baked_images[src_id]

        if not pack_map:
            return None

        start_time = time.time()
        pack_name = f"{task.base_name}{s.pack_suffix}"
        pack_img = set_image(
            pack_name, s.res_x, s.res_y, alpha=True, space="Non-Color",
            use_udim=(s.bake_mode == "UDIM"), udim_tiles=udim_tiles, setting=s, stage=True
        )

        if pack_channels_numpy(pack_img, pack_map, array_cache):
            bake_duration = time.time() - start_time

            save_start = time.time()
            try:
                path = self._handle_save(s, task, pack_img, f_info)
            except (RuntimeError, ValueError, TypeError, OSError):
                BakePassExecutor._cleanup_failed_image(pack_img, True)
                raise
            save_duration = time.time() - save_start

            baked_images["PACKED"] = pack_img
            return {
                "image": pack_img,
                "type": "Packed",
                "obj": task.active_obj.name,
                "path": path,
                "meta": {
                    "res_x": pack_img.size[0],
                    "res_y": pack_img.size[1],
                    "samples": 0,  # Packing doesn't use samples
                    "duration": bake_duration + save_duration,
                    "bake_time": bake_duration,
                    "save_time": save_duration,
                    "bake_type": "NUMPY_PACK",
                    "device": "CPU",
                },
            }
        BakePassExecutor._cleanup_failed_image(pack_img, True)
        return None

    def _handle_post_bake(self, job: Any, task: BakeTask, baked_images: Dict, f_info: Optional[Dict], baked_uv=None) -> bool:
        """Handle apply to scene and export model after baking is done.

        Args:
            job: The bake job object.
            task: The completed bake task.
            baked_images: Collection of generated images.
            f_info: Animation frame info (post-bake only for static).
        """
        if f_info or not (job.setting.apply_to_scene or job.setting.export_model):
            return True

        setting = job.setting
        self.scene.bake_status = f"Preparing Material... - {task.base_name}"
        res_obj = apply_baked_result(
            self.context, task.active_obj, baked_images, setting, task.base_name,
            temporary=not setting.apply_to_scene,
            baked_uv=baked_uv,
        )
        if not res_obj:
            return False
        try:
            if not setting.export_model:
                return True
            self.scene.bake_status = f"Exporting Model... - {task.base_name}"
            return ModelExporter.export(
                self.context, res_obj, setting,
                folder_name=setting.folder_name if setting.create_new_folder else task.folder_name,
                file_name=task.base_name,
            )
        finally:
            if not setting.apply_to_scene:
                mesh = res_obj.data
                materials = set(mat for mat in mesh.materials if mat)
                bpy.data.objects.remove(res_obj, do_unlink=True)
                bpy.data.meshes.remove(mesh)
                for mat in materials:
                    if mat.users == 0:
                        bpy.data.materials.remove(mat)


class TaskBuilder:
    """Builds bake tasks from settings and object lists.

    Converts BakeJob settings into a list of BakeTask objects that
    represent individual baking operations (per-object or per-material).
    """

    @staticmethod
    def build(
        context: bpy.types.Context,
        setting: Any,
        objects: List[bpy.types.Object],
        active_obj: bpy.types.Object,
    ) -> List[BakeTask]:
        """Construct task objects for a job.

        Args:
            context: Blender context.
            setting: BakeJobSetting object.
            objects: List of objects to bake.
            active_obj: Primary target object.

        Returns:
            List of constructed BakeTask objects.
        """
        mode = setting.bake_mode
        tasks = []

        def get_primary_mat(target_obj):
            return (
                target_obj.material_slots[0].material
                if target_obj and target_obj.material_slots
                else None
            )

        def get_all_materials(obj_list) -> List[bpy.types.Material]:
            mats = set()
            for obj in obj_list:
                mats.update(ms.material for ms in obj.material_slots if ms.material)
            return sorted(list(mats), key=lambda m: m.name)

        if mode == "SINGLE_OBJECT":
            is_batch = len(objects) > 1
            for obj in objects:
                mats = [ms.material for ms in obj.material_slots if ms.material]
                if not mats:
                    logger.warning(
                        f"BakeNexus: Object '{obj.name}' has no materials. Skipping."
                    )
                    log_error(
                        context, f"Object '{obj.name}' skipped: No materials assigned."
                    )
                    continue
                name = get_safe_base_name(
                    setting, obj, mat=(mats[0] if mats else None), is_batch=is_batch
                )
                tasks.append(BakeTask([obj], mats, obj, name, name))

        elif mode in {"COMBINE_OBJECT", "UDIM"}:
            primary = (
                get_primary_mat(active_obj)
                if active_obj
                else (get_primary_mat(objects[0]) if objects else None)
            )
            base_name = (
                "UDIM_Bake"
                if (mode == "UDIM" and setting.name_setting != "CUSTOM")
                else (
                    get_safe_base_name(setting, active_obj, mat=primary)
                    if active_obj
                    else "Combined"
                )
            )
            tasks.append(
                BakeTask(
                    objects,
                    get_all_materials(objects),
                    active_obj,
                    base_name,
                    base_name,
                )
            )

        elif mode == "SELECT_ACTIVE":
            if active_obj:
                primary = get_primary_mat(active_obj)
                name = get_safe_base_name(setting, active_obj, mat=primary)
                all_mats = list(
                    set(get_all_materials(objects) + get_all_materials([active_obj]))
                )
                tasks.append(BakeTask(objects, all_mats, active_obj, name, name))

        elif mode == "SPLIT_MATERIAL":
            for obj in objects:
                mats_in_obj = [ms.material for ms in obj.material_slots if ms.material]
                for mat in mats_in_obj:
                    name = get_safe_base_name(setting, obj, mat, is_batch=True)
                    tasks.append(BakeTask([obj], [mat], obj, name, name))

        return tasks


class JobPreparer:
    """Prepares and validates bake jobs for execution.

    Handles job validation, execution queue construction, and
    frame list building for animation bakes.
    """

    @staticmethod
    def prepare_execution_queue(
        context: bpy.types.Context, jobs: List[Any], *, errors=None
    ) -> List[BakeStep]:
        """Create a list of bake steps to be executed.

        Args:
            context: Blender context.
            jobs: List of BakeJob objects to process.

        Returns:
            Flattened list of BakeStep objects.
        """
        queue = []
        for job in jobs:
            s = job.setting
            objs = [o.bakeobject for o in s.bake_objects if o.bakeobject]
            active = s.active_object if s.bake_mode == "SELECT_ACTIVE" else next(iter(objs), None)
            queue.extend(JobPreparer._prepare_job(context, job, objs, active, errors))

        return JobPreparer._check_outputs(context, queue, errors)

    @staticmethod
    def _check_outputs(context, queue, errors):
        owners, files, models = {}, set(), set()
        try:
            for step in queue:
                s, task, frame = step.job.setting, step.task, step.frame_info
                names = [BakePassExecutor.image_name(task, c) for c in step.channels]
                if s.use_packing:
                    names.append(result_name(task.base_name + s.pack_suffix))
                if s.use_external_save:
                    directory = Path(bpy.path.abspath(s.external_save_path)).resolve()
                    if s.create_new_folder:
                        directory /= bpy.path.clean_name(s.folder_name).strip("._ ") or "BakeNexus_Output"
                    if s.export_model:
                        model = directory / f"{bpy.path.clean_name(task.base_name)}.{s.export_format.lower()}"
                        if model in files:
                            raise ValueError(f"Duplicate model path: {model}")
                        files.add(model)
                if s.apply_to_scene:
                    if task.base_name in models:
                        raise ValueError(f"Duplicate result object: {task.base_name}_Baked")
                    models.add(task.base_name)
                if len(set(names)) != len(names):
                    raise ValueError(f"{task.base_name}: duplicate channel output. Change prefix or suffix.")
                for name in names:
                    # Each frame of one task shares one image, but never a file.
                    if owners.setdefault(name, task) is not task:
                        raise ValueError(f"Duplicate bake image: {name}. Change naming or suffix.")
                    if s.use_external_save:
                        filename = output_filename(
                            name, s.external_save_format, bool(frame), frame["save_idx"] if frame else 0,
                            frame["digits"] if frame else 4, s.bake_motion_separator, s.bake_mode == "UDIM",
                        )
                        path = directory / filename
                        if path in files:
                            raise ValueError(f"Duplicate bake path: {path}")
                        files.add(path)
        except (OSError, ValueError) as exc:
            log_error(context, str(exc))
            if errors is not None:
                errors.append(str(exc))
            return []
        return queue

    @staticmethod
    def _prepare_job(context, job, objects, active, errors):
        result = JobPreparer.validate_job(job, context.scene, context.view_layer)
        if not result.success:
            message = result.message
        elif not all(remove_preview(obj) for obj in dict.fromkeys([*objects, active])):
            message = f"{job.name}: could not restore preview materials."
        else:
            setting = job.setting
            tasks = TaskBuilder.build(context, setting, objects, active)
            channels = JobPreparer._collect_channels(job)
            frames = JobPreparer._build_frame_list(setting, context.scene)
            post_bake = setting.apply_to_scene or setting.export_model
            if post_bake and (any(frames) or setting.bake_mode in {"COMBINE_OBJECT", "UDIM", "SPLIT_MATERIAL"}):
                message = f"{job.name}: applying or exporting a model is unsupported for this bake mode."
            elif setting.export_model and not setting.use_external_save:
                message = f"{job.name}: model export requires external save."
            elif (
                setting.bake_mode == "UDIM"
                and JobPreparer._uses_pixel_postprocessing(setting, channels)
                and len(BakePassExecutor.get_udim_configuration(setting, objects)) > 1
            ):
                message = f"{job.name}: post-processing is unsupported for multiple UDIM tiles."
            elif tasks and channels and frames:
                if errors is not None and setting.bake_mode == "SINGLE_OBJECT" and len(tasks) < len(objects):
                    errors.append(f"{job.name}: some objects have no material.")
                return [
                    BakeStep(job, task, channels, frame)
                    for frame in frames
                    for task in tasks
                ]
            else:
                message = f"{job.name}: no bake tasks, frames, or enabled channels."
        log_error(context, message)
        if errors is not None:
            errors.append(message)
        return []

    @staticmethod
    def _uses_pixel_postprocessing(setting, channels):
        return setting.use_packing or setting.use_denoise or any(
            channel["id"] == "CUSTOM" or channel["id"].startswith("pbr_conv_")
            for channel in channels
        )

    @staticmethod
    def validate_job(
        job: Any,
        scene: bpy.types.Scene,
        view_layer: Optional[bpy.types.ViewLayer] = None,
    ) -> "ValidationResult":
        """Standalone validation logic for CLI and UI usage.

        Args:
            job: BakeJob to validate.
            scene: Target scene for properties check.
            view_layer: Active Blender view layer used for operator execution.

        Returns:
            ValidationResult with success flag and message.
        """
        s = job.setting
        objs = [o.bakeobject for o in s.bake_objects if o.bakeobject]
        if not objs:
            return ValidationResult(
                False, UI_MESSAGES["JOB_SKIPPED_NO_OBJS"].format(job.name), job.name
            )
        if s.use_external_save and not s.external_save_path.strip():
            return ValidationResult(False, f"{job.name}: choose an output directory.", job.name)
        if s.bake_motion and not s.use_external_save:
            return ValidationResult(False, f"{job.name}: animation requires external save.", job.name)
        if any(o.type != "MESH" for o in objs):
            return ValidationResult(False, f"{job.name}: bake objects must be meshes.", job.name)

        if s.bake_mode == "UDIM" and len(objs) > 1:
            return ValidationResult(
                False, f"{job.name}: UDIM baking requires a single mesh object.", job.name
            )

        if s.bake_mode == "SELECT_ACTIVE":
            if not s.active_object or s.active_object.type != "MESH" or s.active_object in objs:
                return ValidationResult(
                    False,
                    UI_MESSAGES["JOB_SKIPPED_NO_TARGET"].format(job.name),
                    job.name,
                )

        missing_from_view_layer = JobPreparer._get_objects_outside_view_layer(
            objs,
            view_layer=view_layer,
            active_object=s.active_object if s.bake_mode == "SELECT_ACTIVE" else None,
            cage_object=s.cage_object if s.bake_mode == "SELECT_ACTIVE" else None,
        )
        if missing_from_view_layer:
            return ValidationResult(
                False,
                UI_MESSAGES["JOB_SKIPPED_NOT_IN_VIEW_LAYER"].format(
                    job.name, ", ".join(missing_from_view_layer)
                ),
                job.name,
            )

        if s.bake_mode == "SELECT_ACTIVE":
            if not s.use_auto_uv and (missing_uvs := check_objects_uv([s.active_object])):
                return ValidationResult(
                    False,
                    UI_MESSAGES["JOB_SKIPPED_MISSING_UV"].format(
                        job.name, s.active_object.name
                    ),
                    job.name,
                )
        else:
            if not s.use_auto_uv and (missing_uvs := check_objects_uv(objs)):
                return ValidationResult(
                    False,
                    UI_MESSAGES["JOB_SKIPPED_MISSING_UV"].format(
                        job.name, ", ".join(missing_uvs)
                    ),
                    job.name,
                )

        for obj in dict.fromkeys([*objs, s.active_object] if s.bake_mode == "SELECT_ACTIVE" else objs):
            if not obj.material_slots and s.bake_mode != "SINGLE_OBJECT":
                return ValidationResult(False, f"{job.name}: no materials on {obj.name}.", job.name)
            for slot in obj.material_slots:
                mat = slot.material
                if (not mat or mat.library or not mat.use_nodes or not mat.node_tree
                        or not mat.node_tree.get_output_node("CYCLES")):
                    return ValidationResult(False, f"{job.name}: invalid or read-only material on {obj.name}.", job.name)

        return ValidationResult(True, "", job.name)

    @staticmethod
    def _get_objects_outside_view_layer(
        objects: List[bpy.types.Object],
        view_layer: Optional[bpy.types.ViewLayer] = None,
        active_object: Optional[bpy.types.Object] = None,
        cage_object: Optional[bpy.types.Object] = None,
    ) -> List[str]:
        """Return object names that are not available in the active view layer."""
        if view_layer is None:
            view_layer = getattr(bpy.context, "view_layer", None)
        if view_layer is None:
            return []

        try:
            visible_names = {obj.name for obj in view_layer.objects}
        except (AttributeError, RuntimeError):
            return []

        missing = []
        seen = set()
        for obj in list(objects) + [active_object, cage_object]:
            if not obj:
                continue
            try:
                obj_name = obj.name
            except ReferenceError:
                continue
            if obj_name in seen:
                continue
            seen.add(obj_name)
            if obj_name not in visible_names:
                missing.append(obj_name)
        return missing

    @staticmethod
    def prepare_quick_bake_queue(
        context: bpy.types.Context,
        reference_job: Any,
        selected_objects: List[bpy.types.Object],
        active_object: Optional[bpy.types.Object],
        *,
        errors=None,
    ) -> List[BakeStep]:
        """Construct a temporary execution queue for current selection.

        Uses the provided reference_job as a template for settings.

        Args:
            context: Blender context.
            reference_job: Template job.
            selected_objects: Active viewport selection.
            active_object: Active object in viewport.

        Returns:
            Execution queue.
        """
        if not reference_job:
            return []

        # Create Runtime Proxies
        bake_objs = []
        for o in selected_objects:
            if (
                reference_job.setting.bake_mode == "SELECT_ACTIVE"
                and o == active_object
            ):
                continue
            bake_objs.append(o)

        runtime_setting = RuntimeJobSettingProxy(
            reference_job.setting, bake_objs, active_object
        )
        runtime_job = RuntimeJobProxy(reference_job, runtime_setting)

        active = active_object if runtime_setting.bake_mode == "SELECT_ACTIVE" else (
            active_object if active_object in bake_objs else next(iter(bake_objs), None)
        )
        queue = JobPreparer._prepare_job(context, runtime_job, bake_objs, active, errors)
        return JobPreparer._check_outputs(context, queue, errors)

    @staticmethod
    def _build_frame_list(setting: Any, scene: bpy.types.Scene) -> List[Optional[Dict]]:
        """Build animation frame info list. Returns [None] for static bakes."""
        if not (setting.bake_motion and setting.use_external_save):
            return [None]
        start = int(
            setting.bake_motion_start
            if setting.bake_motion_use_custom
            else scene.frame_start
        )
        dur = int(
            setting.bake_motion_last
            if setting.bake_motion_use_custom
            else (scene.frame_end - start + 1)
        )

        base_idx = setting.bake_motion_startindex

        return [
            {
                "frame": start + i,
                "save_idx": base_idx + i,
                "digits": setting.bake_motion_digit,
            }
            for i in range(dur)
        ]

    @staticmethod
    def _collect_channels(job: Any) -> List[Dict]:
        """Collect and sort enabled channels for a job."""
        s = job.setting
        chans = []
        for c in s.channels:
            if c.enabled and c.valid_for_mode:
                info = CHANNEL_BAKE_INFO.get(c.id, {})
                chans.append(
                    {
                        "id": c.id,
                        "name": c.name,
                        "prop": c,
                        "bake_pass": info.get("bake_pass", "EMIT"),
                        "info": info,
                        "prefix": c.prefix,
                        "suffix": c.suffix,
                    }
                )

        if s.use_custom_map:
            for c in job.custom_bake_channels:
                chans.append(
                    {
                        "id": "CUSTOM",
                        "name": c.name,
                        "prop": c,
                        "bake_pass": "EMIT",
                        "info": {"cat": "DATA", "def_cs": c.color_space},
                        "prefix": c.prefix,
                        "suffix": c.suffix,
                    }
                )

        def sort_key(x):
            if x["id"].startswith("ID"):
                return 0
            if x["id"] == "CUSTOM":
                return 3
            if x["info"].get("cat") == "EXTENSION":
                return 2
            return 1

        chans.sort(key=sort_key)
        return chans


class BakeContextManager:
    """Context manager for temporary scene/render settings during baking.

    Saves and restores scene, cycles, image, and color management
    settings around bake operations.
    """

    def __init__(self, context: bpy.types.Context, setting: Any):
        """Initialize context manager with job settings.

        Args:
            context: Blender context.
            setting: BakeJobSetting object.
        """
        self._stack = None
        self.context = context
        self.configs = [
            (
                "scene",
                {
                    "res_x": int(setting.res_x),
                    "res_y": int(setting.res_y),
                    "res_pct": 100,
                    "engine": "CYCLES",
                },
            ),
            ("cycles", {"samples": int(setting.sample), "device": str(setting.device)}),
            (
                "image",
                {
                    "file_format": str(setting.external_save_format or "PNG"),
                    "color_depth": str(setting.color_depth),
                    "color_mode": str(setting.color_mode),
                    "quality": int(setting.quality),
                    "exr_codec": str(setting.exr_code),
                },
            ),
            ("cm", {"view_transform": "Standard"}),
        ]

    def __enter__(self):
        scene = self.context.scene if self.context else bpy.context.scene
        with ExitStack() as stack:
            for ctx_type, params in self.configs:
                ctx = SceneSettingsContext(ctx_type, params, scene=scene)
                stack.enter_context(ctx)
            self._stack = stack.pop_all()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self._stack.__exit__(exc_type, exc_val, exc_tb)
        return False


class BakePassExecutor:
    """Executes a single bake pass (channel) with NumPy and Blender paths.

    Handles image creation, mesh attribute setup, bake type configuration,
    and orchestrates either NumPy-based PBR conversion or standard
    Blender bake pipeline.
    """

    CUSTOM_SOURCE_PREFIX = "BT_CUSTOM_"
    _CHANNEL_INDEX = {"r": 0, "g": 1, "b": 2, "a": 3}

    @classmethod
    def execute(
        cls,
        context: bpy.types.Context,
        setting: Any,
        task: BakeTask,
        c_config: Dict,
        handler: NodeGraphHandler,
        current_results: Dict,
        udim_tiles: Optional[List[int]] = None,
        array_cache: Optional[Dict] = None,
    ) -> Optional[bpy.types.Image]:
        """Main entry point for single channel baking execution.

        Args:
            context: Blender context.
            setting: Job settings.
            task: Current bake task.
            c_config: Channel configuration.
            handler: Node graph handler for the current materials.
            current_results: Map of already baked channel images.
            udim_tiles: List of UDIM tiles if in UDIM mode.
            array_cache: Cache for NumPy arrays.

        Returns:
            The generated Blender image or None.
        """
        chan_id = c_config["id"]
        prop = c_config["prop"]

        # 1. Prepare Target Image
        img, cleanup_on_failure = cls._create_target_image(
            setting, task, c_config, udim_tiles
        )

        try:
            if chan_id == "CUSTOM":
                if cls._try_custom_channel(chan_id, prop, img, current_results, array_cache):
                    return img
            elif chan_id.startswith("pbr_conv_"):
                if cls._try_numpy_pbr(chan_id, prop, img, current_results, array_cache):
                    return img
            else:
                return cls._run_blender_bake_pipeline(
                    context, setting, task, c_config, handler, img, cleanup_on_failure
                )
        except Exception:
            cls._cleanup_failed_image(img, remove_datablock=cleanup_on_failure)
            raise
        cls._cleanup_failed_image(img, remove_datablock=cleanup_on_failure)
        return None

    @staticmethod
    def image_name(task, c_config):
        custom_name = f"_{c_config['name']}" if c_config["id"] == "CUSTOM" else ""
        return result_name(f"{c_config['prefix']}{task.base_name}{custom_name}{c_config['suffix']}")

    @classmethod
    def _create_target_image(cls, setting, task, c_config, udim_tiles):
        prop = c_config["prop"]
        target_cs, is_float = cls._get_color_settings(setting, prop, c_config)
        img_name = cls.image_name(task, c_config)

        tile_resolutions = {}
        if setting.bake_mode == "UDIM":
            tile_resolutions = {
                bo.udim_tile: (bo.udim_width, bo.udim_height)
                for bo in setting.bake_objects
                if bo.bakeobject and bo.override_size
            }

        img = set_image(
            img_name,
            setting.res_x,
            setting.res_y,
            alpha=setting.use_alpha,
            full=is_float,
            space=target_cs,
            clear=setting.use_clear_image,
            basiccolor=setting.color_base,
            use_udim=(setting.bake_mode == "UDIM"),
            udim_tiles=udim_tiles,
            tile_resolutions=tile_resolutions,
            setting=setting,
            stage=True,
        )
        return img, True

    @classmethod
    def _run_blender_bake_pipeline(
        cls,
        context,
        setting,
        task,
        c_config,
        handler,
        img,
        cleanup_on_failure=False,
    ):
        chan_id = c_config["id"]
        prop = c_config["prop"]
        mesh_type = cls._get_mesh_type(chan_id)
        attr_name = cls._ensure_attributes(task, setting, handler, chan_id)

        is_data_pass = chan_id in DATA_BAKE_FORCE_SINGLE_SAMPLE
        orig_samples = context.scene.cycles.samples

        try:
            if is_data_pass:
                context.scene.cycles.samples = 1
            handler.setup_for_pass(
                c_config["bake_pass"],
                chan_id,
                img,
                mesh_type=mesh_type,
                attr_name=attr_name,
                channel_settings=prop,
            )
            success = cls._execute_blender_bake_op(
                context, setting, task, prop, c_config["bake_pass"], mesh_type, chan_id
            )
            if success:
                return img
            cls._cleanup_failed_image(img, remove_datablock=cleanup_on_failure)
            return None
        finally:
            if is_data_pass:
                context.scene.cycles.samples = orig_samples

    @staticmethod
    def _cleanup_failed_image(
        image: Optional[bpy.types.Image], remove_datablock: bool = False
    ) -> None:
        """Remove a newly created target image after a failed bake attempt."""
        if not image or not remove_datablock:
            return

        try:
            image.use_fake_user = False
        except (AttributeError, ReferenceError, RuntimeError):
            pass

        try:
            bpy.data.images.remove(image, do_unlink=True)
        except (ReferenceError, RuntimeError):
            pass

    @staticmethod
    def _execute_blender_bake_op(
        context, setting, task, prop, bake_pass, mesh_type, chan_id
    ):
        scene = context.scene
        try:
            is_special = (mesh_type is not None) or (chan_id == "CUSTOM")
            bake_type = "EMIT" if is_special else bake_pass

            params = {
                "type": bake_type,
                "margin": setting.margin,
                "use_clear": setting.use_clear_image,
                "target": compat.get_bake_target(),
                "use_selected_to_active": setting.bake_mode == "SELECT_ACTIVE",
                "use_cage": False,
            }

            if bake_type == "NORMAL":
                normal_settings = prop.normal_settings
                params.update(normal_r="POS_X", normal_g="POS_Y", normal_b="POS_Z")
                params["normal_space"] = (
                    "OBJECT" if normal_settings.object_space else "TANGENT"
                )
                if normal_settings.type == "DIRECTX":
                    params["normal_g"] = "NEG_Y"
                elif normal_settings.type == "CUSTOM":
                    params.update(
                        {
                            "normal_r": normal_settings.X,
                            "normal_g": normal_settings.Y,
                            "normal_b": normal_settings.Z,
                        }
                    )

            if setting.bake_mode == "SELECT_ACTIVE":
                params.update(
                    {
                        "use_selected_to_active": True,
                        "use_cage": bool(setting.cage_object),
                        "cage_object": setting.cage_object.name
                        if setting.cage_object
                        else "",
                        "cage_extrusion": BakePassExecutor._resolve_cage_extrusion(
                            task, setting
                        ),
                    }
                )

            bake_settings = BakePassExecutor._get_pass_filter_settings(
                setting, prop, bake_type
            )
            with SceneSettingsContext("bake", bake_settings, scene=scene), \
                    SceneSettingsContext("cycles", {"bake_type": bake_type}, scene=scene):
                result = bpy.ops.object.bake(**params)
            if "FINISHED" not in result:
                log_error(context, f"Bake Error {chan_id}: Blender cancelled the bake.")
                return False
            return True
        except (RuntimeError, AttributeError, TypeError, ValueError) as e:
            log_error(context, f"Bake Error {chan_id}: {e}", include_traceback=True)
            return False

    @staticmethod
    def _resolve_cage_extrusion(task, setting):
        if setting.auto_cage_mode == "PROXIMITY" and not setting.cage_object:
            exts = calculate_cage_proximity(
                task.active_obj, task.objects, setting.auto_cage_margin
            )
            if exts is not None:
                return float(sum(exts) / len(exts))
        return setting.extrusion

    @staticmethod
    def _get_color_settings(setting, prop, c):
        chan_id = c["id"]
        if chan_id == "CUSTOM":
            return prop.color_space, setting.use_float32
        target_cs = (
            prop.custom_cs
            if prop.override_defaults
            else c["info"].get("def_cs", "sRGB")
        )
        is_float = setting.use_float32 or chan_id in {
            "position",
            "normal",
        }
        return target_cs, is_float

    @staticmethod
    def _try_numpy_pbr(chan_id, prop, img, current_results, array_cache):
        if not chan_id.startswith("pbr_conv_") or not current_results:
            return False
        spec, diff = current_results.get("specular"), current_results.get("color")
        threshold = prop.extension_settings.threshold if prop else 0.04
        if spec and process_pbr_numpy(img, spec, diff, chan_id, threshold, array_cache):
            return True
        return False

    @classmethod
    def _try_custom_channel(cls, chan_id, prop, img, current_results, array_cache):
        if chan_id != "CUSTOM" or not prop:
            return False
        current_results = current_results or {}

        width, height = img.size
        num_pixels = width * height
        result = np.zeros((num_pixels, 4), dtype=np.float32)
        result[:, 3] = 1.0

        if getattr(prop, "bw", False):
            bw_arr = cls._resolve_custom_source_array(
                getattr(prop, "bw_settings", None),
                current_results,
                array_cache,
                "bw",
                num_pixels,
            )
            result[:, 0] = bw_arr
            result[:, 1] = bw_arr
            result[:, 2] = bw_arr
        else:
            for channel_name, idx in cls._CHANNEL_INDEX.items():
                result[:, idx] = cls._resolve_custom_source_array(
                    getattr(prop, f"{channel_name}_settings", None),
                    current_results,
                    array_cache,
                    channel_name,
                    num_pixels,
                )

        img.pixels.foreach_set(np.clip(result, 0.0, 1.0).ravel())
        img.update()
        return True

    @classmethod
    def _resolve_custom_source_array(
        cls,
        source_settings,
        current_results,
        array_cache,
        target_channel,
        num_pixels,
    ):
        fallback_default = 1.0 if target_channel == "a" else 0.0
        default_value = getattr(source_settings, "default_value", fallback_default)
        default_arr = np.full(num_pixels, default_value, dtype=np.float32)
        if not source_settings or not getattr(source_settings, "use_map", False):
            return default_arr

        source_id = cls.normalize_source_id(
            getattr(source_settings, "source", "NONE"), current_results
        )
        src_img = current_results.get(source_id)
        if not src_img:
            logger.debug("Custom channel source '%s' is unavailable", source_id)
            return default_arr

        src_arr = array_cache.get(src_img) if array_cache is not None else None
        if src_arr is None:
            src_arr = get_image_pixels_as_numpy(src_img)
            if array_cache is not None and src_arr is not None:
                array_cache[src_img] = src_arr

        if src_arr is None or src_arr.shape[0] != num_pixels:
            logger.debug(
                "Custom channel source '%s' has incompatible resolution", source_id
            )
            return default_arr

        if getattr(source_settings, "sep_col", False):
            chan_index = {"R": 0, "G": 1, "B": 2, "A": 3}.get(
                getattr(source_settings, "col_chan", "R"),
                0,
            )
            values = src_arr[:, chan_index].copy()
        elif target_channel in cls._CHANNEL_INDEX:
            chan_index = cls._CHANNEL_INDEX[target_channel]
            values = src_arr[:, chan_index].copy()
            if target_channel == "a" and np.allclose(values, 1.0):
                values = src_arr[:, 0].copy()
        else:
            weights = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
            values = np.dot(src_arr[:, :3], weights)

        if getattr(source_settings, "invert", False):
            values = 1.0 - values
        return np.clip(values, 0.0, 1.0)

    @classmethod
    def get_result_key(cls, c_config):
        """Return the storage key for a channel's baked result."""
        if c_config["id"] == "CUSTOM":
            return f"{cls.CUSTOM_SOURCE_PREFIX}{c_config['name']}"
        return c_config["id"]

    @classmethod
    def normalize_source_id(cls, source_id, current_results=None):
        """Resolve a channel source ID, handling the custom channel prefix."""
        if not source_id:
            return "NONE"
        if source_id.startswith(cls.CUSTOM_SOURCE_PREFIX):
            return source_id
        if current_results and source_id in current_results:
            return source_id

        custom_id = f"{cls.CUSTOM_SOURCE_PREFIX}{source_id}"
        if current_results and custom_id in current_results:
            return custom_id
        return source_id

    @staticmethod
    def _get_pass_filter_settings(setting, prop, bake_type):
        if bake_type in {"DIFFUSE", "GLOSSY", "TRANSMISSION"}:
            pass_settings = getattr(prop, "pass_settings", None)
            return {
                "use_pass_direct": getattr(
                    pass_settings,
                    "use_direct",
                    getattr(setting, "use_direct", True),
                ),
                "use_pass_indirect": getattr(
                    pass_settings,
                    "use_indirect",
                    getattr(setting, "use_indirect", True),
                ),
                "use_pass_color": getattr(
                    pass_settings,
                    "use_color",
                    getattr(setting, "use_color", True),
                ),
            }

        if bake_type == "COMBINED":
            combine_settings = getattr(prop, "combine_settings", None)
            return {
                "use_pass_direct": getattr(combine_settings, "use_direct", True),
                "use_pass_indirect": getattr(combine_settings, "use_indirect", True),
                "use_pass_diffuse": getattr(combine_settings, "use_diffuse", True),
                "use_pass_glossy": getattr(combine_settings, "use_glossy", True),
                "use_pass_transmission": getattr(
                    combine_settings, "use_transmission", True
                ),
                "use_pass_emit": getattr(combine_settings, "use_emission", True),
            }

        return {}

    @staticmethod
    def _get_mesh_type(chan_id):
        if chan_id in CHANNEL_MESH_TYPE_MAP:
            return CHANNEL_MESH_TYPE_MAP[chan_id]
        return "ID" if chan_id.startswith("ID_") else None

    @staticmethod
    def _ensure_attributes(task, setting, handler, chan_id):
        if not chan_id.startswith("ID_"):
            return None
        type_key = {
            "ID_mat": "MAT",
            "ID_ele": "ELEMENT",
            "ID_UVI": "UVI",
            "ID_seam": "SEAM",
        }.get(chan_id, "ELEMENT")
        attr_name = setup_mesh_attribute(
            task.active_obj,
            type_key,
            setting.id_start_color,
            setting.id_manual_start_color,
            setting.id_seed,
        )
        if attr_name:
            handler.temp_attributes.append((task.active_obj, attr_name))
        return attr_name

    @staticmethod
    def get_udim_configuration(setting, objects):
        """Return sorted UDIM tile list for the bake mode, or None if not a UDIM bake."""
        if setting.bake_mode != "UDIM":
            return None
        if setting.udim_mode == "DETECT":
            return get_active_uv_udim_tiles(objects)
        if setting.udim_mode == "REPACK":
            assignments = UDIMPacker.calculate_repack(objects)
            tiles = set(assignments.values())
        else:
            tiles = {bo.udim_tile for bo in setting.bake_objects if bo.bakeobject}
        return sorted(list(tiles)) if tiles else [1001]


class ModelExporter:
    """Safe model export with visibility handling and format support.

    Handles hidden object visibility, temporary copies for non-destructive
    export, and FBX/GLB/USD format export. Ensures that the scene state
    is restored after the export process.
    """

    @staticmethod
    def export(
        context: bpy.types.Context,
        obj: bpy.types.Object,
        setting: Any,
        folder_name: str = "",
        file_name: str = ""
    ) -> bool:
        """Main export entry point with state management.

        Args:
            context: Blender context.
            obj: Target object to export.
            setting: Export configuration settings.
            folder_name: Subfolder name for export.
            file_name: Base filename.
        """
        if not obj or not setting.external_save_path:
            return False

        target_dir = ModelExporter._prepare_dir(setting, folder_name)
        if not target_dir:
            return False

        final_file_name = bpy.path.clean_name(file_name if file_name else obj.name)
        file_path_base = target_dir / final_file_name

        prev_sel = context.selected_objects[:]
        prev_act = context.active_object
        orig_hide_states = {}
        export_obj = None
        is_temp = False

        try:
            if context.object and context.object.mode != "OBJECT":
                bpy.ops.object.mode_set(mode="OBJECT")

            orig_hide_states[obj.name] = {
                "hidden": obj.hide_get(),
                "hide_viewport": getattr(obj, "hide_viewport", False),
            }
            try:
                obj.hide_set(False)
                obj.hide_viewport = False
            except (ReferenceError, AttributeError):
                pass

            export_obj, is_temp = ModelExporter._prepare_export_obj(context, obj, setting)

            bpy.ops.object.select_all(action="DESELECT")
            export_obj.select_set(True)
            context.view_layer.objects.active = export_obj

            abs_filepath = str(file_path_base.resolve())
            if ModelExporter._execute_format_export(abs_filepath, setting):
                logger.info(f"Exported: {setting.export_format} -> {abs_filepath}")
                return True
            return False
        except (RuntimeError, IOError, TypeError, ValueError) as e:
            logger.exception(f"Export Error: {e}")
            return False
        finally:
            if is_temp and export_obj:
                mesh_ref = export_obj.data
                try:
                    bpy.data.objects.remove(export_obj, do_unlink=True)
                    if mesh_ref and hasattr(mesh_ref, 'users') and mesh_ref.users == 0:
                        bpy.data.meshes.remove(mesh_ref, do_unlink=True)
                except (ReferenceError, RuntimeError):
                    pass
            ModelExporter._restore_state(context, prev_sel, prev_act, orig_hide_states)

    @staticmethod
    def _prepare_dir(setting: Any, folder_name: str) -> Optional[Path]:
        base_path = Path(bpy.path.abspath(setting.external_save_path))
        target_dir = base_path
        if folder_name and setting.create_new_folder:
            target_dir = base_path / bpy.path.clean_name(folder_name)

        try:
            target_dir.mkdir(parents=True, exist_ok=True)
            return target_dir
        except OSError as e:
            logger.error(f"Failed to create export directory {target_dir}: {e}")
            return None

    @staticmethod
    def _prepare_export_obj(context: bpy.types.Context, obj: bpy.types.Object, setting: Any) -> Tuple[bpy.types.Object, bool]:
        use_tex = getattr(setting, "export_textures_with_model", True)
        if not use_tex:
            export_obj = obj.copy()
            export_obj.data = obj.data.copy()
            for slot in export_obj.material_slots:
                slot.material = None
            context.collection.objects.link(export_obj)
            return export_obj, True
        return obj, False

    @staticmethod
    def _execute_format_export(abs_filepath: str, setting: Any) -> bool:
        fmt = setting.export_format
        use_tex = getattr(setting, "export_textures_with_model", True)

        if fmt == "FBX":
            if hasattr(bpy.ops.export_scene, "fbx"):
                path_mode = "COPY" if use_tex else "AUTO"
                result = bpy.ops.export_scene.fbx(
                    filepath=f"{abs_filepath}.fbx",
                    use_selection=True,
                    path_mode=path_mode,
                    embed_textures=use_tex,
                    mesh_smooth_type="FACE",
                )
                return "FINISHED" in result
            logger.error("BakeNexus: FBX Export failed - Addon 'io_scene_fbx' is disabled.")
            return False
        if fmt == "GLB":
            if hasattr(bpy.ops.export_scene, "gltf"):
                result = bpy.ops.export_scene.gltf(
                    filepath=f"{abs_filepath}.glb",
                    use_selection=True,
                    export_format="GLB",
                )
                return "FINISHED" in result
            logger.error("BakeNexus: GLB Export failed - Addon 'io_scene_gltf2' is disabled.")
            return False
        if fmt == "USD":
            if hasattr(bpy.ops.wm, "usd_export"):
                usd_params = {
                    "filepath": f"{abs_filepath}.usd",
                    "export_materials": use_tex,
                }
                props = bpy.ops.wm.usd_export.get_rna_type().properties
                if "export_textures_mode" in props:
                    usd_params["export_textures_mode"] = "NEW" if use_tex else "KEEP"
                elif "export_textures" in props:
                    usd_params["export_textures"] = use_tex
                if "selected_objects_only" in props:
                    usd_params["selected_objects_only"] = True
                return "selected_objects_only" in usd_params and "FINISHED" in bpy.ops.wm.usd_export(**usd_params)
            logger.error("BakeNexus: USD Export failed - Not supported in this Blender build or addon disabled.")
        return False

    @staticmethod
    def _restore_state(context, prev_sel, prev_act, hide_states):
        try:
            bpy.ops.object.select_all(action="DESELECT")
            for o in prev_sel:
                try:
                    if o and o.name in bpy.data.objects:
                        o.select_set(True)
                except (ReferenceError, AttributeError):
                    pass
            if prev_act and prev_act.name in bpy.data.objects:
                try:
                    context.view_layer.objects.active = prev_act
                except (AttributeError, RuntimeError):
                    pass
            for name, state in hide_states.items():
                try:
                    obj_by_name = bpy.data.objects.get(name)
                    if obj_by_name:
                        obj_by_name.hide_set(state.get("hidden", False))
                        if hasattr(obj_by_name, "hide_viewport"):
                            obj_by_name.hide_viewport = state.get(
                                "hide_viewport", False
                            )
                except (ReferenceError, AttributeError):
                    pass
        except (ReferenceError, AttributeError, RuntimeError) as e:
            logger.error(f"Failed to restore state: {e}")

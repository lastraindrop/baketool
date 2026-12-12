"""
Bake Execution Logic
Contains the modal operator mixin and execution flow management.
Extracted from ops.py for better separation of concerns.
"""
import os
import bpy
import logging
import time
from typing import Any, Dict, List, Optional, Set
from ..state_manager import BakeStateManager
from .engine import BakeStepRunner
from .common import log_error

logger = logging.getLogger(__name__)


def run_synchronously(context, queue, errors):
    """Execute a batch for non-modal callers and restore its original frame."""
    scene = context.scene
    frame, subframe = scene.frame_current, scene.frame_subframe
    scene.is_baking = True
    runner = BakeStepRunner(context)
    try:
        for index, step in enumerate(queue):
            step_errors = []
            if not runner.run(step, queue_idx=index, errors=step_errors) and not step_errors:
                step_errors.append(f"{step.job.name}: no bake results were produced.")
            errors.extend(step_errors)
    except Exception as error:
        logger.exception("Bake batch stopped")
        errors.append(str(error))
    finally:
        scene.is_baking = False
        scene.frame_set(frame, subframe=subframe)
    return not errors


def add_bake_result_to_ui(
    context: bpy.types.Context,
    img: bpy.types.Image,
    type_name: str,
    obj_name: str,
    path: str,
    meta: Optional[Dict[str, Any]] = None,
) -> Optional[Any]:
    """
    Standardized utility to add a bake result to the scene's UI collection
    and populate metadata (resolution, time, file size).
    """
    results = context.scene.baked_image_results
    item = next((r for r in results if r.image == img), None)
    if item is None:
        item = results.add()
    item.image = img
    item.channel_type = type_name
    item.object_name = obj_name
    item.filepath = path or ""

    # Apply metadata if available
    if meta:
        item.res_x = meta.get('res_x', 0)
        item.res_y = meta.get('res_y', 0)
        item.samples = meta.get('samples', 0)
        item.duration = meta.get('duration', 0.0)
        item.bake_time = meta.get('bake_time', 0.0)
        item.save_time = meta.get('save_time', 0.0)
        item.bake_type = meta.get('bake_type', 'UNKNOWN')
        item.device = meta.get('device', 'UNKNOWN')

        # Calculate file size if path exists
        if path and os.path.exists(path):
            size_bytes = os.path.getsize(path)
            if size_bytes < 1024:
                item.file_size = f"{size_bytes} B"
            elif size_bytes < 1048576:
                item.file_size = f"{size_bytes/1024:.1f} KB"
            else:
                item.file_size = f"{size_bytes/1048576:.1f} MB"
        else:
            item.file_size = "N/A (Memory)"
    return item

class BakeModalOperator:
    """
    Mixin class providing robust modal execution logic, progress tracking,
    and crash recovery for any bake operation.
    Subclasses must populate `self.bake_queue` in `invoke`.
    """

    def __init__(self):
        """Initialize core state attributes for early-exit protection."""
        self._timer: Optional[Any] = None
        self.state_mgr: Optional[BakeStateManager] = None
        self.bake_queue: List[Any] = []
        self.current_step_idx: int = 0
        self.total_steps: int = 0
        self.sequence_tracking: Dict[Any, Any] = {}
        self.failed_steps: int = 0
        self.waiting_confirmation: bool = False

    def init_modal(self, context: bpy.types.Context, preparation_errors=()) -> Set[str]:
        """Initialize state and start modal timer."""
        # Initialize instance variables defensively
        self._timer = None
        self.state_mgr = BakeStateManager()
        self._original_frame = context.scene.frame_current
        self._original_scene = context.scene
        self._original_subframe = context.scene.frame_subframe

        if not hasattr(self, "bake_queue") or self.bake_queue is None:
            self.bake_queue = []

        self.total_steps = len(self.bake_queue)
        self.current_step_idx = 0
        self.sequence_tracking = {}
        self.failed_steps = len(preparation_errors)
        self._channel_index = 0
        self._step_images = {}
        self._step_errors = []

        context.scene.is_baking = True
        context.scene.bake_progress = (self.current_step_idx / max(1, self.total_steps)) * 100.0
        context.scene.bake_status = "Initializing..."

        # HI-04: Append session separator instead of clearing history
        timestamp = time.strftime('%H:%M:%S')
        context.scene.bake_error_log += f"\n--- New bake session {timestamp} ---\n"

        # Extract job names for logging
        job_names = list(set(step.job.name for step in self.bake_queue))
        self.state_mgr.start_session(self.total_steps, ",".join(job_names))

        try:
            self._timer = context.window_manager.event_timer_add(0.1, window=context.window)
            context.window_manager.modal_handler_add(self)
        except RuntimeError as error:
            self._handle_step_error(context, error)
            self.cancel(context)
            return {'CANCELLED'}
        return {'RUNNING_MODAL'}

    def modal(self, context: bpy.types.Context, event: bpy.types.Event) -> Set[str]:
        if getattr(self, "_original_scene", context.scene) != context.scene:
            self.cancel(context)
            return {'CANCELLED'}
        # C-03: Cancel Confirmation Logic
        if hasattr(self, "waiting_confirmation") and self.waiting_confirmation:
            if event.value == 'PRESS' and event.type in {'RET', 'NUMPAD_ENTER', 'Y'}:
                self.cancel(context)
                return {'CANCELLED'}
            elif event.value == 'PRESS' and event.type in {'ESC', 'N', 'BACK_SPACE'}:
                self.waiting_confirmation = False
                context.scene.bake_status = getattr(self, "_last_status", "Resuming...")
                return {'RUNNING_MODAL'}
            return {'RUNNING_MODAL'}

        if event.type == 'TIMER':
            if self.current_step_idx >= self.total_steps:
                self.finish(context)
                return {'CANCELLED'} if self.failed_steps else {'FINISHED'}

            try:
                # Check cancellation flag (from UI button)
                if not context.scene.is_baking:
                    self.cancel(context)
                    return {'CANCELLED'}

                if self.current_step_idx >= len(self.bake_queue):
                    raise IndexError(
                        "Bake queue changed while the modal bake was running."
                    )
                step = self.bake_queue[self.current_step_idx]
                self._process_single_step(context, step, self._channel_index)
                self._channel_index += 1
                if self._channel_index < len(step.channels):
                    fraction = self._channel_index / len(step.channels)
                    context.scene.bake_progress = (self.current_step_idx + fraction) * 100 / self.total_steps
                    return {'RUNNING_MODAL'}
                self._channel_index = 0
                self._step_images.clear()
                self._step_errors.clear()

            except Exception as e:
                self.failed_steps += 1
                self._handle_step_error(context, e)
                self.cancel(context)
                return {'CANCELLED'}

            self.current_step_idx += 1
            context.scene.bake_progress = (self.current_step_idx / max(1, self.total_steps)) * 100.0
            return {'RUNNING_MODAL'}

        elif event.type == 'ESC' and event.value == 'PRESS':
            self.waiting_confirmation = True
            self._last_status = context.scene.bake_status
            context.scene.bake_status = bpy.app.translations.pgettext("!! STOP BAKING? Press Y/Enter to Stop, N/Esc to Resume !!")
            return {'RUNNING_MODAL'}

        return {'PASS_THROUGH'}

    def _process_single_step(self, context, step, channel_index=None):
        task, f_info = step.task, step.frame_info
        context.scene.bake_status = f"[{self.current_step_idx+1}/{self.total_steps}] {task.base_name}"

        runner = BakeStepRunner(context)
        errors = [] if channel_index is None else self._step_errors
        previous = len(errors)
        results = runner.run(
            step, self.state_mgr, self.current_step_idx, errors=errors, channel_index=channel_index,
            baked_images=None if channel_index is None else self._step_images,
        )
        if len(errors) == previous and not results:
            errors.append("No bake results were produced.")
        if errors and not previous:
            self.failed_steps += 1
        for message in errors[previous:]:
            log_error(context, message, self.state_mgr)

        for res in results:
            add_bake_result_to_ui(context, res['image'], res['type'], res['obj'], res['path'], res.get('meta'))

            if f_info and res['path']:
                self._track_sequence(res['image'], res['path'], f_info['save_idx'])

    def _track_sequence(self, img, path, idx):
        # Each successful frame replaces its staged predecessor.
        for old, info in list(self.sequence_tracking.items()):
            if info.get("name") == img.name and old != img:
                del self.sequence_tracking[old]
                self.sequence_tracking[img] = info
                break
        if img not in self.sequence_tracking:
            self.sequence_tracking[img] = {'name': img.name, 'count': 0, 'first_path': path, 'min_frame': idx}
        t = self.sequence_tracking[img]
        t['count'] += 1
        if idx < t['min_frame']:
            t['min_frame'] = idx
            t['first_path'] = path

    def _handle_step_error(self, context, e):
        err_msg = f"[Error] Step {self.current_step_idx+1}: {str(e)}"
        log_error(context, err_msg, self.state_mgr, include_traceback=True)

    def _cleanup_state(self, context, status="Finished"):
        if self.state_mgr:
            self.state_mgr.finish_session()
        self._remove_timer(context)
        scene = getattr(self, "_original_scene", context.scene)
        if not scene:
            return
        scene.is_baking = False
        scene.bake_status = status
        scene.bake_progress = 0.0
        if hasattr(self, "_original_frame"):
            try:
                scene.frame_set(self._original_frame, subframe=self._original_subframe)
            except (RuntimeError, AttributeError):
                pass

    def finish(self, context: bpy.types.Context) -> None:
        """Complete the bake session and link saved sequences."""
        # Do not convert a partial sequence into a supposedly complete result.
        sequence_errors = 0
        for img, info in self.sequence_tracking.items():
            if self.failed_steps:
                break
            try:
                img.filepath = info['first_path']
                img.source = 'SEQUENCE'
                img.reload()
            except (AttributeError, ReferenceError, RuntimeError) as e:
                sequence_errors += 1
                log_error(context, f"Failed to reload sequence: {e}", self.state_mgr)
        self.sequence_tracking.clear()

        self.failed_steps += sequence_errors
        status = "Finished" if not self.failed_steps else f"Finished ({self.failed_steps} errors)"
        self._cleanup_state(context, status)

    def cancel(self, context: bpy.types.Context) -> None:
        """Cancel the bake session and clean up state."""
        try:
            from .image_manager import link_saved_image
            for image in getattr(self, "_step_images", {}).values():
                if image.filepath_raw and not image.packed_file:
                    link_saved_image(image)
        finally:
            self._cleanup_state(context, "Cancelled")

    def _remove_timer(self, context: bpy.types.Context) -> None:
        if self._timer:
            try:
                context.window_manager.event_timer_remove(self._timer)
            except (AttributeError, RuntimeError):
                pass
            self._timer = None

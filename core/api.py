"""
BakeNexus Public API

This module provides a stable, minimal public interface for external
scripts and other add-ons to interact with BakeNexus programmatically.
"""
import bpy
import logging
from typing import Any, Optional, List
from .engine import JobPreparer
from .execution import run_synchronously
from .uv_manager import get_active_uv_udim_tiles
from .common import ValidationResult

logger = logging.getLogger(__name__)

def bake(
    objects: Optional[List[bpy.types.Object]] = None,
    use_selection: bool = True,
    context: Optional[bpy.types.Context] = None,
) -> bool:
    """
    Main entry point for programmatic baking.

    Args:
        objects: List of objects to bake (if use_selection=False).
        use_selection: If True, uses current viewport selection.
        context: Optional Blender context (uses bpy.context if None).

    Returns:
        bool: True if the requested bake completed successfully.
    """
    ctx = context if context is not None else bpy.context
    if use_selection:
        objects = [o for o in ctx.selected_objects if o.type == 'MESH']

    if not objects:
        logger.error("API Error: No objects provided for baking.")
        return False

    if not hasattr(ctx.scene, "BakeJobs"):
        logger.error("API Error: BakeNexus properties not registered.")
        return False

    if ctx.scene.is_baking:
        return False

    jobs_manager = ctx.scene.BakeJobs
    if not jobs_manager.jobs:
        jobs_manager.jobs.add()
        jobs_manager.jobs[0].name = "API_Auto_Job"
        from .common import reset_channels_logic
        reset_channels_logic(jobs_manager.jobs[0].setting)

    from .common import get_active_job

    job = get_active_job(jobs_manager)
    active_obj = (
        ctx.active_object
        if (ctx.active_object and ctx.active_object.type == 'MESH')
        else None
    )

    errors = []
    queue = JobPreparer.prepare_quick_bake_queue(ctx, job, objects, active_obj, errors=errors)
    if not queue:
        logger.warning("API Warning: No bake steps generated for the given objects.")
        return False

    success = run_synchronously(ctx, queue, errors)
    for error in errors:
        logger.error(error)
    return success


def get_udim_tiles(objects: List[bpy.types.Object]) -> List[int]:
    """Returns a list of unique UDIM tiles used by the given objects."""
    return get_active_uv_udim_tiles(objects) if objects else []

def validate_settings(
    job: Any, context: Optional[bpy.types.Context] = None
) -> "ValidationResult":
    """Programmatically validate a BakeJob's settings."""
    ctx = context if context is not None else bpy.context
    return JobPreparer.validate_job(job, ctx.scene, ctx.view_layer)

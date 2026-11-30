"""Emergency cleanup operations for BakeNexus.

Provides functionality to remove temporary data (images, nodes, UV layers)
left behind after interrupted bake sessions or crashes.
"""

import bpy
import logging
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)


def log_cleanup_detail(message: str) -> None:
    """Log details to a persistent file in the system temp directory.

    Args:
        message: The status message or detailed report to log.
    """
    try:
        log_dir = Path(bpy.app.tempdir) / "bakenexus_logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / "cleanup_history.log"

        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(log_path, "a", encoding="utf-8") as f:
            if "\n" in message:
                f.write(f"\n--- Cleanup Session: {timestamp} ---\n{message}\n")
            else:
                f.write(f"[{timestamp}] {message}\n")
    except (OSError, IOError, PermissionError) as e:
        logger.error(f"Failed to write cleanup log: {e}")


class BAKETOOL_OT_EmergencyCleanup(bpy.types.Operator):
    """Remove marked temporary bake nodes and unreferenced temporary images."""

    bl_idname = "baketool.emergency_cleanup"
    bl_label = "Clean Up Bake Junk"
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        """Ensure we have a valid context for cleanup."""
        return bool(context and context.scene and not context.scene.is_baking)

    def execute(self, context: bpy.types.Context) -> set[str]:
        """Execute the emergency cleanup process.

        Scans the current blend file for marked temporary nodes and images.

        Args:
            context: Blender context.

        Returns:
            set[str]: {'FINISHED'}.
        """
        count_images = 0
        count_nodes = 0

        details = []
        details.append("--- Manual Cleanup Started ---")

        for mat in bpy.data.materials:
            if mat.library or not mat.use_nodes or not mat.node_tree:
                continue

            for n in [node for node in mat.node_tree.nodes if node.get("is_bt_temp")]:
                mat_name = mat.name
                try:
                    mat.node_tree.nodes.remove(n)
                    count_nodes += 1
                    details.append(
                        f"Removed Protection Node from Material '{mat_name}'"
                    )
                except (ReferenceError, RuntimeError) as e:
                    logger.debug(
                        f"Could not remove node from material '{mat_name}': {e}"
                    )

        for img in list(bpy.data.images):
            if img.get("is_bt_temp") and not img.library and img.users == 0:
                img_name = img.name
                try:
                    bpy.data.images.remove(img)
                    count_images += 1
                    details.append(f"Removed Temp/Protection Image '{img_name}'")
                except (ReferenceError, RuntimeError) as e:
                    logger.debug(f"Could not remove image '{img_name}': {e}")

        # 5. Reset UI States using central manager
        from ..state_manager import BakeStateManager

        BakeStateManager.reset_ui_state(context)

        summary = f"Summary: {count_nodes} Nodes, {count_images} Images cleaned."
        details.append(summary)
        details.append("--- Cleanup Finished ---")

        # Write to log file in a single batch operation for performance
        log_cleanup_detail("\n".join(details))

        logger.info(summary)
        self.report({"INFO"}, summary)
        return {"FINISHED"}

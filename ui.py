"""UI Panel and List definitions for BakeNexus.

This module handles all visual elements of the BakeNexus sidebar, including
job management, target selection, channel configuration, and result inspection.
"""

import bpy
from typing import Any, Tuple
from bpy.app.translations import pgettext
from .core.common import get_active_job
from .constants import (
    FORMAT_SETTINGS,
    CAT_MESH,
    CAT_LIGHT,
    CAT_DATA,
    CAT_EXTENSION,
    CHANNEL_BAKE_INFO,
    CHANNEL_UI_LAYOUT,
)


def draw_header(layout: bpy.types.UILayout, text: str, icon: str = "NONE") -> None:
    """Draw a section header with optional icon.

    Args:
        layout: UI layout to draw in.
        text: Header text.
        icon: Optional Blender icon name.
    """
    row = layout.row()
    row.alignment = "LEFT"
    row.label(text=pgettext(text), icon=icon)


def draw_file_path(
    layout: bpy.types.UILayout, setting: Any, path_prop: str, location: int
) -> None:
    """Draw a path property with a home button.

    Args:
        layout: UI layout to draw in.
        setting: Settings object containing the path property.
        path_prop: Name of the path property.
        location: Location index for the home button (0=job, 2=node).
    """
    row = layout.row(align=True)
    row.prop(setting, path_prop, text="", icon="FILE_FOLDER")
    op = row.operator("baketool.set_save_local", text="", icon="HOME")
    op.save_location = location


def draw_template_list_ops(layout: bpy.types.UILayout, basic_name: str) -> None:
    """Draw standard list operation buttons (Add, Delete, Up, Down, Clear).

    Args:
        layout: UI layout to draw in.
        basic_name: Target name for the generic channel operator.
    """
    col = layout.column(align=True)
    icons = {
        "ADD": "ADD",
        "DELETE": "REMOVE",
        "UP": "TRIA_UP",
        "DOWN": "TRIA_DOWN",
        "CLEAR": "TRASH",
    }
    for item in ["ADD", "DELETE", "UP", "DOWN", "CLEAR"]:
        ops = col.operator("baketool.generic_channel_op", text="", icon=icons[item])
        ops.action_type = item
        ops.target = basic_name


def draw_image_format_options(
    layout: bpy.types.UILayout, setting: Any, prefix: str = ""
) -> None:
    """Draw image format dropdown with conditional quality/codec options.

    Args:
        layout: UI layout to draw in.
        setting: Settings object with format properties.
        prefix: Optional property name prefix.
    """
    q_p = f"{prefix}quality"
    e_p = f"{prefix}exr_code"
    t_p = f"{prefix}tiff_codec"
    d_p = f"{prefix}color_depth"
    f_p = f"{prefix}external_save_format"

    fmt = getattr(setting, f_p)
    fs = FORMAT_SETTINGS.get(fmt, {})

    row = layout.row(align=True)
    row.prop(setting, f_p, text="")

    if fs.get("quality"):
        row.prop(setting, q_p, text="Quality", slider=True)
    elif fs.get("codec"):
        row.prop(setting, e_p, text="")
    elif fs.get("tiff_codec"):
        row.prop(setting, t_p, text="")

    row = layout.row(align=True)
    if "depths" in fs and len(fs["depths"]) > 0:
        row.prop(setting, d_p, text="Depth")


# --- Specific Channel UI Drawers ---


def draw_active_channel_properties(
    layout: bpy.types.UILayout, channel: Any, setting: Any
) -> None:
    """Draw properties for the currently selected bake channel.

    Handles naming, overrides, and pass-specific logic using a
    data-driven approach.

    Args:
        layout: UI layout to draw in.
        channel: Selected channel object.
        setting: Parent settings object.
    """

    box = layout.box()
    row = box.row()
    row.label(
        text=f"{pgettext(channel.name)}{pgettext('Settings Suffix')}",
        icon="PREFERENCES",
    )

    # Minimal public properties
    col = box.column(align=True)
    row = col.split(factor=0.3)
    row.label(text=pgettext("Naming") + ":")
    sub = row.row(align=True)
    sub.prop(channel, "prefix", text=pgettext("Pre"))
    sub.prop(channel, "suffix", text=pgettext("Suf"))

    col.separator()
    col.prop(channel, "override_defaults", toggle=True)
    if channel.override_defaults:
        sub = col.box()
        sub.prop(channel, "custom_cs", text="Space")

    box.separator()

    # Data-driven drawing logic
    config = CHANNEL_UI_LAYOUT.get(channel.id)
    if not config:
        return

    layout_type = config.get("type")
    col = box.column(align=True)

    if "header" in config:
        draw_header(col, config["header"], config.get("icon", "NONE"))

    if layout_type == "TOGGLES":
        r = col.row(align=True)
        for prop_data in config.get("props", []):
            prop_path, display_name = prop_data[0], prop_data[1]
            target, prop_name = _get_nested_attr(channel, prop_path)
            r.prop(target, prop_name, text=display_name, toggle=True)

    elif layout_type == "PROPS":
        for prop_data in config.get("props", []):
            prop_path, display_name = prop_data[0], prop_data[1]
            icon = prop_data[2] if len(prop_data) > 2 else "NONE"
            target, prop_name = _get_nested_attr(channel, prop_path)
            col.prop(target, prop_name, text=display_name, icon=icon)


def _get_nested_attr(obj: Any, path: str) -> Tuple[Any, str]:
    """Resolve a dotted property path to (target, property_name).

    Args:
        obj: Object to start from.
        path: Dot-separated property path.

    Returns:
        Tuple of (parent_object, property_name).
    """
    parts = path.split(".")
    target = obj
    for part in parts[:-1]:
        target = getattr(target, part)
    return target, parts[-1]


def draw_results(scene: bpy.types.Scene, layout: bpy.types.UILayout, bj: Any) -> None:
    """Draw the baked results list with metadata inspector.

    Provides a comprehensive overview of already baked images with
    performance metrics and export options.

    Args:
        scene: Current scene.
        layout: UI layout to draw in.
        bj: BakeJobs manager object.
    """
    row = layout.row()
    row.template_list(
        "BAKE_UL_BakedImageResults",
        "",
        scene,
        "baked_image_results",
        scene,
        "baked_image_results_index",
        rows=5,
    )

    col = row.column(align=True)
    col.operator("baketool.delete_result", text="", icon="TRASH")
    col.operator("baketool.delete_all_results", text="", icon="X")

    col.separator()
    col.operator("baketool.export_result", text="", icon="EXPORT")
    col.operator("baketool.export_all_results", text="", icon="FILE_FOLDER")

    # H-04: Expose the emergency cleanup entry point in the UI
    row = layout.row()
    row.alignment = "RIGHT"
    row.operator(
        "baketool.emergency_cleanup",
        text=pgettext("Clean Up Bake Junk"),
        icon="BRUSH_DATA",
    )

    # Detailed Metadata Inspector
    if (
        scene.baked_image_results
        and 0 <= scene.baked_image_results_index < len(scene.baked_image_results)
    ):
        res = scene.baked_image_results[scene.baked_image_results_index]
        box = layout.box()

        row = box.row()
        row.label(text=f"{pgettext('Detail')}: {pgettext(res.channel_type)}", icon="INFO")
        row.label(text=f"{pgettext('Obj')}: {res.object_name}", icon="OBJECT_DATA")

        inner = box.column(align=True)

        # Row 1: File Info
        r = inner.row(align=True)
        r.label(text=res.file_size, icon="DISK_DRIVE")
        r.prop(res, "filepath", text="")

        # Keep the requested device visible even in a narrow sidebar.
        row = inner.row(align=True)
        row.label(text=f"{res.res_x} x {res.res_y}", icon="FULLSCREEN_ENTER")
        dur_str = f"{res.duration:.2f} s" if res.duration is not None else "N/A"
        row.label(text=f"{pgettext('Total')}: {dur_str}", icon="TIME")

        row = inner.row(align=True)
        bake_str = f"{res.bake_time:.2f}s" if res.bake_time is not None else "N/A"
        save_str = f"{res.save_time:.2f}s" if res.save_time is not None else "N/A"
        row.label(text=f"{pgettext('Bake')}: {bake_str}")
        row.label(text=f"{pgettext('Save')}: {save_str}")
        # Cycles can fall back to CPU even when GPU was selected.
        inner.label(text=f"{res.bake_type} · {pgettext('Requested')}: {res.device}", icon="NODE_COMPOSITING")

    layout.separator()
    box = layout.box()
    draw_header(box, "Export Settings", "OUTPUT")
    col = box.column(align=True)

    col.prop(bj.bake_result_settings, "external_save_path", text="")
    draw_image_format_options(col, bj.bake_result_settings.image_settings, "")


def draw_crash_report(layout: bpy.types.UILayout, context: bpy.types.Context) -> None:
    """Display diagnostics for an unfinished bake session.

    Args:
        layout: UI layout to draw in.
        context: Blender context for accessing cached scene properties.
    """
    scene = context.scene
    has_crash = getattr(scene, "baketool_has_crash_record", False)
    crash_data = getattr(scene, "baketool_crash_data_cache", None)

    if has_crash and crash_data:
        # T-02: Use translated messages for crash report
        msg_check = bpy.app.translations.pgettext("Check this object's UV/Mesh complexity")

        if isinstance(crash_data, str):
            try:
                import json
                data = json.loads(crash_data)
            except json.JSONDecodeError:
                return
        elif isinstance(crash_data, dict):
            data = crash_data
        else:
            return
    else:
        return

    box = layout.box()
    box.alert = True
    row = box.row()
    row.label(text=bpy.app.translations.pgettext("Detected Unexpected Exit (Crash)"), icon="ERROR")
    row.operator("baketool.clear_crash_log", text="", icon="X")

    col = box.column()
    col.scale_y = 0.8

    t = data.get("start_time", "?")
    obj = data.get("current_object", "Unknown")
    curr = data.get("current_step", 0)
    total = data.get("total_steps", "?")
    err = data.get("last_error", "")

    col.label(text=f"{pgettext('Time')}: {t}")
    col.label(text=f"{pgettext('Last Object')}: {obj}")
    col.label(text=f"{pgettext('Progress')}: {curr} / {total}")

    if err:
        col.label(text=f"{pgettext('Last Error')}: {err}")
    else:
        col.label(text=msg_check)

class BAKE_UL_ObjectList(bpy.types.UIList):
    """Custom UI list for displaying and managing bake target objects."""

    def draw_item(
        self, context, layout, data, item, icon, active_data, active_propname, index
    ):
        row = layout.row(align=True)
        if item.bakeobject:
            obj = item.bakeobject
            has_uv = True
            if obj.type == "MESH":
                has_uv = len(obj.data.uv_layers) > 0

            row.label(text=obj.name, icon="OBJECT_DATA" if has_uv else "ERROR")
            if not has_uv:
                row.label(text=pgettext("(No UV!)"), icon="NONE")
        else:
            row.label(text=pgettext("Missing"), icon="ERROR")

        # Contextual UI for Custom UDIM
        scene = context.scene
        if (
            hasattr(scene, "BakeJobs")
            and scene.BakeJobs.jobs
            and 0 <= scene.BakeJobs.job_index < len(scene.BakeJobs.jobs)
        ):
            job = scene.BakeJobs.jobs[scene.BakeJobs.job_index]
            s = job.setting
            if s.bake_mode == "UDIM":
                if s.udim_mode in {"CUSTOM", "REPACK"}:
                    row.prop(item, "udim_tile", text=pgettext("Tile"), emboss=False)

                # Resolution Override UI
                row.separator()
                row.prop(item, "override_size", text="", icon="FULLSCREEN_ENTER")
                if item.override_size:
                    row.prop(item, "udim_width", text="W")
                    row.prop(item, "udim_height", text="H")


class BAKE_UL_ChannelList(bpy.types.UIList):
    """Custom UI list for displaying and selecting bake channels."""

    def filter_items(self, context, data, propname):
        channels = getattr(data, propname)
        flt_flags = []
        flt_neworder = []

        for i, item in enumerate(channels):
            if item.valid_for_mode:
                flt_flags.append(self.bitflag_filter_item)
            else:
                flt_flags.append(0)

        return flt_flags, flt_neworder

    def draw_item(
        self, context, layout, data, item, icon, active_data, active_propname, index
    ):
        info = CHANNEL_BAKE_INFO.get(item.id, {})
        cat = info.get("cat", "DATA")
        icon_map = {
            CAT_MESH: "MESH_DATA",
            CAT_LIGHT: "RENDERLAYERS",
            CAT_DATA: "MATERIAL",
            CAT_EXTENSION: "NODETREE",
        }
        ic = icon_map.get(cat, "TEXTURE")

        row = layout.row(align=True)
        row.prop(item, "enabled", text="")
        row.label(text=pgettext(item.name), icon=ic)


class BAKE_UL_JobsList(bpy.types.UIList):
    """Custom UI list for managing multiple bake jobs."""

    def draw_item(
        self, context, layout, data, item, icon, active_data, active_propname, index
    ):
        row = layout.row(align=True)
        row.prop(item, "enabled", text="")
        row.label(text=item.name or f"Job {index}", icon="PREFERENCES")


class BAKE_UL_CustomBakeChannelList(bpy.types.UIList):
    """Custom UI list for user-defined channel map logic."""

    def draw_item(
        self, context, layout, data, item, icon, active_data, active_propname, index
    ):
        layout.label(text=item.name or f"Ch {index}", icon="NODE_COMPOSITING")


class BAKE_UL_BakedImageResults(bpy.types.UIList):
    """Custom UI list for inspecting and exporting baked results."""

    def draw_item(
        self, context, layout, data, item, icon, active_data, active_propname, index
    ):
        row = layout.row(align=True)
        if item.image:
            row.prop(item, "image", text="", emboss=False, icon="IMAGE_DATA")
        else:
            row.label(text="", icon="IMAGE_DATA")
        row.label(text=item.channel_type or pgettext("(Empty)"))

        if item.res_x > 0:
            row.label(text=f"{item.res_x}x{item.res_y}", icon="NONE")


def draw_env_status(layout: bpy.types.UILayout, setting: Any) -> None:
    """Check for and display environment issues (missing addons, invalid paths).

    Args:
        layout: UI layout to draw in.
        setting: Job settings object.
    """
    any_issue = False

    # 1. Check Export Addons
    if setting.export_model:
        op_map = {"FBX": "fbx", "GLB": "gltf", "USD": "usd_export"}
        target_op = op_map.get(setting.export_format)

        has_addon = False
        if target_op == "fbx":
            has_addon = hasattr(bpy.ops.export_scene, "fbx")
        elif target_op == "gltf":
            has_addon = hasattr(bpy.ops.export_scene, "gltf")
        elif target_op == "usd_export":
            has_addon = hasattr(bpy.ops.wm, "usd_export")

        if not has_addon:
            box = layout.box()
            box.alert = True
            row = box.row()
            row.label(text=f"{setting.export_format} {pgettext('Addon is disabled!')}", icon="ERROR")
            row.operator("baketool.open_addon_prefs", text=pgettext("Fix"), icon="SETTINGS")
            any_issue = True

    # 2. Check Path Validity (Cached in RNA property, updated via update callback)
    if setting.use_external_save or setting.export_model:
        if not setting.path_valid:
            box = layout.box()
            box.alert = True
            box.label(text=pgettext("Invalid Export Path!"), icon="ERROR")
            any_issue = True

    if any_issue:
        layout.separator()


class BAKE_PT_NodePanel(bpy.types.Panel):
    """Bake panel for the Shader Node Editor."""

    bl_label = "Node Bake"
    bl_idname = "BAKE_PT_NodePanel"
    bl_space_type = "NODE_EDITOR"
    bl_region_type = "UI"
    bl_category = "Baking"

    @classmethod
    def poll(cls, context: bpy.types.Context) -> bool:
        """Only show in shader editor with a valid tree."""
        space = getattr(context, "space_data", None)
        if space is None:
            return False
        return getattr(space, "tree_type", None) == "ShaderNodeTree"

    def draw(self, context: bpy.types.Context) -> None:
        """Draw the node-specific bake options."""
        layout = self.layout
        bj = context.scene.BakeJobs
        nbs = bj.node_bake_settings

        b = layout.box()
        draw_header(b, "Res & Save", "PREFERENCES")

        r = b.row(align=True)
        r.prop(nbs, "res_x", text="X")
        r.prop(nbs, "res_y", text="Y")

        b.prop(nbs, "use_external_save", text="To Disk", icon="DISK_DRIVE")
        if nbs.use_external_save:
            draw_file_path(b, nbs, "external_save_path", 2)
            draw_image_format_options(b, nbs.image_settings, "")

        layout.operator("baketool.selected_node_bake", text="Bake Node", icon="RENDER_STILL")


class BAKE_PT_BakePanel(bpy.types.Panel):
    """Main BakeNexus control panel in the 3D Viewport sidebar."""

    bl_label = "Baking Tool"
    bl_idname = "BAKE_PT_BakePanel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Baking"

    def draw(self, context: bpy.types.Context) -> None:
        """Draw the main UI dashboard."""
        layout = self.layout
        scene = context.scene
        bj = scene.BakeJobs

        # Get active job setting safely for top-level quick actions
        s = None
        if bj.jobs and 0 <= bj.job_index < len(bj.jobs):
            s = bj.jobs[bj.job_index].setting

        # --- 1. Top Dashboard (Crash Recover & Dev Zone) ---
        draw_crash_report(layout, context)

        # Dev Zone - More subtle UI
        if bj.debug_mode:
            col = layout.column(align=True)
            box = col.box()
            row = box.row(align=True)
            row.label(text="DEV MODE", icon="CONSOLE")
            row.operator(
                "baketool.run_dev_tests", text="Run Safety Audit", icon="CHECKBOX_HLT"
            )

            if scene.last_test_info:
                sub = box.row()
                sub.scale_y = 0.8
                sub.alert = not scene.test_pass
                sub.label(
                    text=scene.last_test_info,
                    icon="INFO" if scene.test_pass else "ERROR",
                )
            layout.separator()

        # --- 2. Preset & Quick Actions ---
        col = layout.column(align=True)
        col.enabled = not scene.is_baking
        row = col.row(align=True)
        row.scale_y = 1.2
        addon = context.preferences.addons.get(__package__)
        if addon and addon.preferences.library_path:
            row.template_icon_view(bj, "library_preset", show_labels=True, scale=2.5)
        else:
            row.label(text="Preset Library", icon="PRESET")
        sub = row.row(align=True)
        sub.operator("baketool.refresh_presets", text="", icon="FILE_REFRESH")
        sub.operator("baketool.one_click_pbr", text="", icon="MATERIAL")
        if s:
            sub.prop(s, "use_preview", text="", icon="HIDE_OFF", toggle=True)
        sub.prop(bj, "debug_mode", text="", icon="CONSOLE", toggle=True)

        layout.separator(factor=0.5)

        # --- 3. Job Manager Sub-Panel ---
        main_box = layout.box()
        row = main_box.row()
        row.label(text="JOB MANAGER", icon="PREFERENCES")

        row = main_box.row(align=True)
        row.template_list("BAKE_UL_JobsList", "", bj, "jobs", bj, "job_index", rows=2)

        side_col = row.column(align=True)
        draw_template_list_ops(side_col, "jobs_channel")

        footer = main_box.row(align=True)
        footer.operator("baketool.save_setting", text="Export", icon="EXPORT")
        footer.operator("baketool.load_setting", text="Import", icon="IMPORT")

        if not bj.jobs:
            layout.label(text="Create a job to define bake parameters", icon="INFO")
            return

        # --- 4. Detailed Configuration (Active Job) ---
        job = get_active_job(bj, sync_index=True)
        # s is already defined above, but we ensure it matches the active job
        s = job.setting

        # Env Status Warnings
        draw_env_status(layout, s)

        # Active Job Config
        col = layout.column(align=True)
        col.enabled = not scene.is_baking
        col.prop(job, "name", text="Config Name", icon="FILE_REFRESH")

        self.draw_inputs(context, col, bj, s)
        self.draw_channels(context, col, bj, s)
        self.draw_saves(context, col, bj, s)
        self.draw_others(context, col, bj, s)

        # --- 5. Main Execution ---
        layout.separator(factor=1.5)

        if scene.is_baking:
            status_box = layout.box()
            col = status_box.column(align=True)
            col.label(text=scene.bake_status, icon="RENDER_STILL")
            col.prop(scene, "bake_progress", text="", slider=True)
        else:
            if scene.bake_status != "Idle":
                layout.label(text=pgettext(scene.bake_status), icon="INFO")
            row = layout.row()
            row.scale_y = 2.0
            row.operator("baketool.execute", text="START BAKE PIPELINE", icon="PLAY")

    def draw_inputs(self, context: bpy.types.Context, layout: bpy.types.UILayout, bj: Any, s: Any) -> None:
        """Draw Setup & Targets section."""
        row = layout.row(align=True)
        row.prop(
            bj,
            "open_inputs",
            text="1. SETUP & TARGETS",
            icon="DISCLOSURE_TRI_DOWN" if bj.open_inputs else "DISCLOSURE_TRI_RIGHT",
            emboss=False,
        )
        if not bj.open_inputs:
            return

        col = layout.column(align=True)
        r = col.row(align=True)
        r.prop(s, "res_x", text="X")
        r.prop(s, "res_y", text="Y")
        r.prop(s, "use_float32", text="HDR", toggle=True)

        r = col.row(align=True)
        r.prop(s, "sample", text="Samples")
        r.prop(s, "margin", text="Margin")
        r.prop(s, "device", text="")

        r = col.row(align=True)
        r.prop(s, "bake_type", text="")
        r.prop(s, "bake_mode", text="")

        if s.bake_mode in {"SINGLE_OBJECT", "COMBINE_OBJECT", "SELECT_ACTIVE"}:
            r = col.row(align=True)
            r.prop(s, "use_clear_image", text="Clear", toggle=True)
            r.prop(s, "color_base", text="")

        if s.bake_mode == "UDIM":
            r = col.row(align=True)
            r.prop(s, "udim_mode", text="UDIM")

        # Targets Area
        sub = col.box()
        r = sub.row()
        r.label(text="Bake Objects", icon="OUTLINER_OB_MESH")
        if len(s.bake_objects) == 0:
            r.label(text=pgettext("(Empty)"), icon="ERROR")

        r = sub.row(align=True)
        r.template_list(
            "BAKE_UL_ObjectList", "", s, "bake_objects", s, "active_object_index", rows=3
        )

        c = r.column(align=True)
        c.operator("baketool.manage_objects", icon="ADD", text="").action = "ADD"
        c.operator("baketool.manage_objects", icon="REMOVE", text="").action = "REMOVE"
        c.operator("baketool.manage_objects", icon="TRASH", text="").action = "CLEAR"

        # Smart UV
        r = col.row(align=True)
        r.prop(s, "use_auto_uv", text="Auto Smart UV", toggle=True)
        if s.use_auto_uv:
            r.prop(s, "auto_uv_angle", text="Angle")
            r.prop(s, "auto_uv_margin", text="Margin")

        if s.bake_mode == "UDIM":
            col.operator(
                "baketool.refresh_udim_locations",
                icon="FILE_REFRESH",
                text="Sync UDIM Tiles",
            )

        if s.bake_mode == "SELECT_ACTIVE":
            sub = col.box()
            r = sub.row(align=True)
            r.prop(s, "active_object", text="Target")
            r.operator(
                "baketool.manage_objects", icon="EYEDROPPER", text=""
            ).action = "SET_ACTIVE"
            sub.row(align=True).prop(s, "cage_object", text="Cage")
            sub.operator(
                "baketool.manage_objects",
                text="Smart Match (High -> Low)",
                icon="PIVOT_ACTIVE",
            ).action = "SMART_SET"

    def draw_channels(self, context: bpy.types.Context, layout: bpy.types.UILayout, bj: Any, s: Any) -> None:
        """Draw Bake Channels section."""
        row = layout.row(align=True)
        row.prop(
            bj,
            "open_channels",
            text="2. BAKE CHANNELS",
            icon="DISCLOSURE_TRI_DOWN" if bj.open_channels else "DISCLOSURE_TRI_RIGHT",
            emboss=False,
        )
        if not bj.open_channels:
            return

        col = layout.column(align=True)
        r = col.row(align=True)
        r.template_list(
            "BAKE_UL_ChannelList",
            "",
            s,
            "channels",
            s,
            "active_channel_index",
            rows=4,
        )
        r.column(align=True).operator(
            "baketool.reset_channels", icon="FILE_REFRESH", text=""
        )

        if s.channels and 0 <= s.active_channel_index < len(s.channels):
            draw_active_channel_properties(col, s.channels[s.active_channel_index], s)

        r = col.row(align=True)
        r.scale_y = 0.8
        r.prop(s, "use_light_map", text="Light", toggle=True)
        r.prop(s, "use_mesh_map", text="Mesh", toggle=True)
        r.prop(s, "use_extension_map", text="PBR", toggle=True)

    def draw_saves(self, context: bpy.types.Context, layout: bpy.types.UILayout, bj: Any, s: Any) -> None:
        """Draw Output & Export section."""
        row = layout.row(align=True)
        row.prop(
            bj,
            "open_saves",
            text="3. OUTPUT & EXPORT",
            icon="DISCLOSURE_TRI_DOWN" if bj.open_saves else "DISCLOSURE_TRI_RIGHT",
            emboss=False,
        )
        if not bj.open_saves:
            return

        col = layout.column(align=True)

        # --- Common Job Settings (always visible) ---
        r = col.row(align=True)
        r.prop(s, "apply_to_scene", text="Auto-Apply", icon="MATERIAL", toggle=True)
        r.prop(s, "use_denoise", text="Denoise", icon="NODE_COMPOSITING", toggle=True)

        r = col.row(align=True)
        r.prop(s, "name_setting", text="Naming")
        if s.name_setting == "CUSTOM":
            r.prop(s, "custom_name", text="")

        # --- External Save (conditional) ---
        col.separator()
        r = col.row(align=True)
        r.prop(s, "use_external_save", text="To Disk", icon="DISK_DRIVE", toggle=True)

        if s.use_external_save:
            sub = col.box()
            draw_file_path(sub, s, "external_save_path", 0)
            draw_image_format_options(sub, s)

            r = sub.row(align=True)
            r.prop(s, "create_new_folder", text="New Folder", toggle=True)
            if s.create_new_folder:
                r.prop(s, "folder_name", text="Name")

            # ORM & Pack
            sub.separator()
            sub.prop(
                s, "use_packing", text="ORM Packing (R+G+B+A)", icon="NODE_COMPOSITING"
            )
            if s.use_packing:
                grid = sub.grid_flow(columns=2, row_major=True, align=True)
                grid.prop(s, "pack_r", text="R")
                grid.prop(s, "pack_g", text="G")
                grid.prop(s, "pack_b", text="B")
                grid.prop(s, "pack_a", text="A")
                sub.prop(s, "pack_suffix", text="Suffix")

            # Export
            sub.separator()
            r = sub.row(align=True)
            r.prop(s, "export_model", text="Export Mesh", icon="EXPORT", toggle=True)
            if s.export_model:
                r.prop(s, "export_format", text="")
                col.separator()
                col.prop(s, "export_textures_with_model", text="Bind Textures", toggle=True)

        # --- Animation (collapsed sub-section) ---
        col.separator()
        r = col.row(align=True)
        r.prop(s, "bake_motion", text="Animation", icon="RENDER_ANIMATION", toggle=True)
        if s.bake_motion:
            if not s.use_external_save:
                col.label(text="Animation requires external save", icon="ERROR")
            sub = col.box()
            r = sub.row(align=True)
            r.prop(s, "bake_motion_use_custom", text="Custom", toggle=True)
            r = sub.row(align=True)
            r.prop(s, "bake_motion_start", text="Start")
            r.prop(s, "bake_motion_last", text="Frames")
            r = sub.row(align=True)
            r.prop(s, "bake_motion_startindex", text="Index")
            r.prop(s, "bake_motion_digit", text="Digits")
            r.prop(s, "bake_motion_separator", text="Sep")

        # --- Smart Intelligence (always visible) ---
        col.separator()
        sub = col.box()
        draw_header(sub, "Smart Intelligence", "OUTLINER_OB_LIGHTPROBE")

        row = sub.row(align=True)
        row.prop(s, "auto_cage_mode", text="Cage")
        if s.auto_cage_mode == "PROXIMITY":
            row.prop(s, "auto_cage_margin", text="Margin")
        else:
            row.prop(s, "extrusion", text="Ext")

        if s.bake_mode == "SELECT_ACTIVE":
            sub.operator("baketool.analyze_cage", text="Analyze Overlap", icon="MOD_PHYSICS")

        r = sub.row(align=True)
        r.prop(s, "auto_switch_vertex_paint", text="Auto-VP", toggle=True)

    def draw_others(self, context: bpy.types.Context, layout: bpy.types.UILayout, bj: Any, s: Any) -> None:
        """Draw Custom Maps section."""
        row = layout.row(align=True)
        row.prop(
            bj,
            "open_other",
            text="4. CUSTOM MAPS",
            icon="DISCLOSURE_TRI_DOWN" if bj.open_other else "DISCLOSURE_TRI_RIGHT",
            emboss=False,
        )
        if not bj.open_other:
            return

        col = layout.column(align=True)
        j = get_active_job(bj, sync_index=True)

        col.prop(
            s,
            "use_custom_map",
            text="Enable Custom Map Logic",
            icon="NODE_COMPOSITING",
            toggle=True,
        )

        if s.use_custom_map:
            sub = col.box()
            r = sub.row()
            r.template_list(
                "BAKE_UL_CustomBakeChannelList",
                "",
                j,
                "custom_bake_channels",
                j,
                "custom_bake_channels_index",
                rows=3,
            )
            draw_template_list_ops(r.column(align=True), "job_custom_channel")

            if j.custom_bake_channels and 0 <= j.custom_bake_channels_index < len(
                j.custom_bake_channels
            ):
                c = j.custom_bake_channels[j.custom_bake_channels_index]
                cfg = sub.column(align=True)
                cfg.prop(c, "name")

                r = cfg.row(align=True)
                r.prop(c, "color_space", text="CS")
                r.prop(c, "bw", text="B&W", toggle=True)

                r = cfg.row(align=True)
                r.prop(c, "prefix", text="Pre")
                r.prop(c, "suffix", text="Suf")

                # Channel mapping logic
                cfg.separator()
                channels_to_draw = ["bw"] if c.bw else ["r", "g", "b", "a"]
                for char in channels_to_draw:
                    chan_settings = getattr(c, f"{char}_settings")
                    r = cfg.row(align=True)
                    r.prop(chan_settings, "use_map", text=char.upper(), toggle=True)
                    if chan_settings.use_map:
                        r.prop(chan_settings, "source", text="")
                        r.prop(
                            chan_settings,
                            "invert",
                            text="",
                            icon="ARROW_LEFTRIGHT",
                            toggle=True,
                        )
                        r.prop(
                            chan_settings, "sep_col", text="", icon="COLOR", toggle=True
                        )
                        if chan_settings.sep_col:
                            r.prop(chan_settings, "col_chan", text="")
                    else:
                        r.prop(chan_settings, "default_value", text="")


class BAKE_PT_BakedResults(bpy.types.Panel):
    """Dashboard for inspecting baked textures in 3D Viewport."""

    bl_label = "Baked Results"
    bl_idname = "BAKE_PT_BakedResults"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Baking"
    bl_parent_id = "BAKE_PT_BakePanel"
    bl_order = 2

    def draw(self, context: bpy.types.Context) -> None:
        """Forward to shared results drawer."""
        draw_results(context.scene, self.layout, context.scene.BakeJobs)


class BAKE_PT_ImageEditorResults(bpy.types.Panel):
    """Dashboard for inspecting baked textures in Image Editor."""

    bl_label = "Baked Results"
    bl_idname = "BAKE_PT_ImageEditorResults"
    bl_space_type = "IMAGE_EDITOR"
    bl_region_type = "UI"
    bl_category = "Baking"

    def draw(self, context: bpy.types.Context) -> None:
        """Forward to shared results drawer."""
        draw_results(context.scene, self.layout, context.scene.BakeJobs)

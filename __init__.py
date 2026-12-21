bl_info = {
    "name": "BakeNexus",
    "description": "Bake PBR textures, pack channels and export meshes in batches",
    "author": "lastraindrop",
    "version": (1, 0, 2),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > Baking",
    "warning": "BakeNexus: Back up your scenes before production use",
    "doc_url": "https://github.com/lastraindrop/baketool",
    "tracker_url": "https://github.com/lastraindrop/baketool/issues",
    "category": "Render",
}

# Standard library
import logging
from contextlib import ExitStack

# Third-party (Blender)
import bpy
from bpy import props
from bpy.types import AddonPreferences

# Local application
from .core import cleanup
from . import ops
from . import preset_handler
from . import translations
from . import ui
from . import property as prop_module

logger = logging.getLogger(__name__)


# --- Preferences ---
class BakeNexusPreferences(AddonPreferences):
    bl_idname = __package__

    default_preset_path: props.StringProperty(
        name="Default Preset",
        description="Path to the JSON preset file to load on new scenes",
        subtype="FILE_PATH",
    )

    auto_load: props.BoolProperty(
        name="Auto Load on Startup/New File",
        description="Automatically load this preset if the scene has no bake jobs",
        default=False,
    )

    library_path: props.StringProperty(
        name="Preset Library Path",
        description="Directory containing .json presets and matching .png thumbnails",
        subtype="DIR_PATH",
    )

    def draw(self, context):
        layout = self.layout
        layout.label(text="Default Startup Configuration")
        col = layout.column(align=True)
        col.prop(self, "auto_load")
        col.prop(self, "default_preset_path")

        layout.separator()
        layout.label(text="Preset Library")
        layout.prop(self, "library_path")


def get_classes():
    """Dynamically collect all classes from submodules that need registration."""
    import inspect

    classes = []

    # 1. Add local preferences
    classes.append(BakeNexusPreferences)

    # 2. Add classes from relevant modules
    # Priority classes require specific registration order due to dependencies
    priority_classes = [
        # Base settings (no dependencies)
        prop_module.BakeNormalSettings,
        prop_module.BakePassSettings,
        prop_module.BakeCombineSettings,
        prop_module.BakeMeshSettings,
        prop_module.BakeExtensionSettings,
        prop_module.BakeImageSettings,
        prop_module.BakeChannelSource,
        prop_module.BakeObject,
        prop_module.BakedImageResult,
        # Intermediate groups
        prop_module.BakeChannel,
        prop_module.CustomBakeChannel,
        prop_module.BakeJobSetting,
        # Top-level groups
        prop_module.BakeJob,
        prop_module.BakeNodeSettings,
        prop_module.BakeResultSettings,
        prop_module.BakeJobs,
        # Primary Panels
        ui.BAKE_PT_BakePanel,
        ui.BAKE_PT_BakedResults,
        ui.BAKE_PT_NodePanel,
        ui.BAKE_PT_ImageEditorResults,
    ]
    classes.extend(priority_classes)

    # Auto-discover other modules (Operators, UI lists, etc.)
    other_modules = [ops, ui, prop_module, cleanup]

    # Filter to avoid duplicates and ensure they are modules
    other_modules = [m for m in other_modules if inspect.ismodule(m)]

    blender_bases = (
        bpy.types.Operator,
        bpy.types.Panel,
        bpy.types.PropertyGroup,
        bpy.types.UIList,
        bpy.types.Menu,
        bpy.types.Header,
    )

    for mod in other_modules:
        for name, obj in inspect.getmembers(mod, inspect.isclass):
            if obj.__module__ == mod.__name__:
                try:
                    if obj in classes:
                        continue
                    if issubclass(obj, blender_bases) and obj not in blender_bases:
                        classes.append(obj)
                except TypeError:
                    continue

    return classes


_registration = None


def menu_func_quick_bake(self, context):
    self.layout.separator()
    self.layout.operator("baketool.quick_bake", icon="RENDER_STILL")


def register():
    global _registration
    if _registration is not None:
        return
    with ExitStack() as registration:
        for cls in get_classes():
            bpy.utils.register_class(cls)
            registration.callback(bpy.utils.unregister_class, cls)

        _register_properties(registration)
        menu = bpy.types.VIEW3D_MT_object_context_menu
        menu.append(menu_func_quick_bake)
        registration.callback(menu.remove, menu_func_quick_bake)

        for handler_cls in (
            preset_handler.AutoLoadHandler,
            preset_handler.UpdateCrashCacheHandler,
            preset_handler.RestorePreviewMaterialsHandler,
        ):
            handler_cls.register()
            registration.callback(handler_cls.unregister)

        wm = bpy.context.window_manager
        kc = wm.keyconfigs.addon if wm else None
        if kc:
            km = kc.keymaps.new(name="Object Mode")
            kmi = km.keymap_items.new("wm.call_panel", "B", "PRESS", ctrl=True, shift=True)
            registration.callback(km.keymap_items.remove, kmi)
            kmi.properties.name = "BAKE_PT_BakePanel"
        bpy.app.translations.register(__name__, translations.translation_dict)
        registration.callback(bpy.app.translations.unregister, __name__)
        _registration = registration.pop_all()


def _register_properties(registration):
    bpy.types.Object.bake_map_index = props.IntProperty(default=0, min=0, name="Texture set index")
    registration.callback(delattr, bpy.types.Object, "bake_map_index")
    scene_properties = {
        "BakeJobs": props.PointerProperty(type=prop_module.BakeJobs),
        "baked_image_results": props.CollectionProperty(
            type=prop_module.BakedImageResult,
            name="Baked Image Results",
            description="List of baked image results with metadata",
        ),
        "baked_image_results_index": props.IntProperty(
            name="Index for baked image results",
            default=-1,
            description="Currently selected index in the baked image results list",
        ),
        "is_baking": props.BoolProperty(name="Is Baking", default=False, options={"SKIP_SAVE"}),
        "bake_progress": props.FloatProperty(
            name="Progress", default=0.0, min=0.0, max=100.0, subtype="PERCENTAGE"
        ),
        "bake_status": props.StringProperty(name="Status", default="Idle"),
        "bake_error_log": props.StringProperty(name="Error Log", default=""),
        "last_test_info": props.StringProperty(name="Last Test Info", default=""),
        "test_pass": props.BoolProperty(name="Test Passed", default=False),
        "baketool_has_crash_record": props.BoolProperty(name="Has Crash Record", default=False),
        "baketool_crash_data_cache": props.StringProperty(name="Crash Data Cache", default=""),
    }
    for name, prop in scene_properties.items():
        setattr(bpy.types.Scene, name, prop)
        registration.callback(delattr, bpy.types.Scene, name)


def unregister():
    global _registration
    registration, _registration = _registration, None
    if registration is None:
        return
    from .core import thumbnail_manager
    try:
        preset_handler.RestorePreviewMaterialsHandler.restore_materials()
    finally:
        with registration:
            thumbnail_manager.clear_all_previews()
        prop_module._enum_strings.clear()


if __name__ == "__main__":
    register()

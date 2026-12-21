## BakeNexus 1.0.2 · Blender 4.2+

Build reusable Cycles baking jobs for individual meshes, projections, material splits and single-mesh UDIMs. Pack channels into RGBA, bake shader nodes and export GLB, FBX or USD with Blender’s built-in exporters.

**Install:** Download `baketool-1.0.2.zip` under Assets. In Preferences → Add-ons → menu → Install from Disk, select the unopened ZIP. Enable BakeNexus and open **3D View → N → Baking**. GitHub’s source archives are for development.

**Changes since v1.0.0:** Protect existing images and bake targets, preflight conflicting outputs, fix foreground denoising and Blender 5.3 preset names, restore repeated selections in the preset library and fix the output panel. Includes the 1.0.1 maintenance changes.

**Before baking:** Back up your project and choose an empty output folder. File access covers presets, textures, model exports, temporary render files and diagnostics. Existing files may be replaced. Cancellation retains completed files. No network access is required. Debug → Run Safety Audit launches an isolated Blender process.

**Limits:** Use CPU if Cycles falls back due to GPU drivers. Full 8K baking remains unverified. Mix Shader inputs may require node baking. Multi-tile post-processing is unavailable. Disable denoising for headless jobs.

### 中文说明

下载附件 `baketool-1.0.2.zip`，在偏好设置 → 插件 → 右上角菜单 → 从磁盘安装。启用后在 3D 视图按 `N` 打开 Baking。建议先备份工程，在空目录用 CPU 试烘 512²。中文图解见附件 `QuickStart-ZH.pdf`，校验值见 `SHA256SUMS.txt`。

本版包含 1.0.1 的写入保护和导出修复，并修复前台降噪、中文预设重选、5.3 作业名称及输出面板。复杂混合材质可能需要单独烘焙节点；完整 8K 与 5.3.1 的 GPU 路径仍需验证。取消后已写出的文件保留。

[Manual / 手册](https://github.com/lastraindrop/baketool/blob/v1.0.2/docs/USER_MANUAL.md) · [Tests / 验证](https://github.com/lastraindrop/baketool/blob/v1.0.2/docs/RELEASE_AUDIT_2026-12-21.md) · [Report issues / 反馈](https://github.com/lastraindrop/baketool/issues) · GPL-3.0-or-later

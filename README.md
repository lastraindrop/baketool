# BakeNexus

BakeNexus 将 Blender 的对象选择、通道烘焙和贴图输出组织成可复用的作业。

Build reusable jobs for texture baking, channel packing and export in Blender.

[中文图解入门 PDF](docs/QuickStart-ZH.pdf) · [用户手册](docs/USER_MANUAL.md) · [更新日志](CHANGELOG.md)

![同一程序材质烘焙出的基础色、粗糙度和切线法线](docs/assets/pbr.png)

Blender 5.3.1 · Cycles CPU · 512 × 512 · One-Click PBR

**[正式版 v1.0.2 / Download](https://github.com/lastraindrop/baketool/releases/tag/v1.0.2)** · [发布说明 / Release notes](docs/RELEASE_NOTES.md) · [验证记录](docs/RELEASE_AUDIT_2026-12-21.md)

> [!IMPORTANT]
> 先备份工程，在空目录试烘。重复输出可能替换同名文件。Back up your scene and test in an empty folder; existing outputs may be replaced.
> 由 lastraindrop 维护，使用 AI 辅助开发。Maintained by lastraindrop with AI assistance.

---

## 当前定位 /Current Position

- 扩展安装要求 Blender 4.2+；旧版仅做源码测试。The extension requires Blender 4.2+; older versions receive source checks only.
- 支持单对象、Selected-to-Active、UDIM 等多种模式/Supports Single Object, Selected-to-Active, UDIM and more
- 内置批量作业、非破坏式流程和自动化验证/Built-in batch jobs, non-destructive workflow and automation

## 核心能力 /Core Features

- **非破坏式流程 (Non-Destructive)**: 自动创建和清理临时图像、节点和上下文状态/Automatically create and clean temporary images, nodes, contexts
- **批量作业 (Batch Jobs)**: 同一场景可维护多个 Bake Job/Maintain multiple Bake Jobs in one scene
- **多种目标模式 (Target Modes)**: 单对象、合并对象、Selected-to-Active、拆材质、UDIM/Single Object, Combined, Selected-to-Active, Split Material, UDIM
- **通道控制 (Channel Control)**: PBR、光照、辅助图和自定义贴图/PBR, Lighting, Auxiliary and Custom Maps
- **通道打包 (Channel Packing)**: 将多个烘焙结果合并到一个 RGBA 贴图/Multiple bakes to one RGBA texture
- **自定义贴图 (Custom Maps)**: 按通道来源组装灰度或 RGBA 结果/Assemble grayscale or RGBA from channel sources
- **节点烘焙 (Node Baking)**: 在节点编辑器中直接烘焙/Bake directly in Node Editor
- **导出联动 (Export Integration)**: FBX、GLB、USD 导出/FBX, GLB, USD export
- **中断诊断 (Interrupted Bake Diagnostics)**: 记录本次进程的作业进度和最后错误；中断后请重新开始作业 / Records progress and the last error for the current Blender process; restart interrupted jobs from the beginning.
- **自动化验证 (Automation)**: CLI 套件、跨版本验证/CLI suite, cross-version verification

## 版本与兼容性 /Version & Compatibility

| Item | Value |
|------|-------|
| 插件版本 /Plugin Version | `1.0.2` |
| Manifest | `blender_manifest.toml` (Extensions) |
| 正式扩展最低版本 /Extension Min Version | Blender 4.2.0+ |
| 本轮扩展包测试 /Extension tests | Windows x64 · 4.2.23, 4.5.18, 5.0.1, 5.1.2, 5.2.6, 5.3.1 |
| 源码兼容验证 /Legacy source checks | 3.3.21, 3.6.23 |

## 安装 /Installation

### 从发布包安装 /From Release Package

1. 下载 [baketool-1.0.2.zip](https://github.com/lastraindrop/baketool/releases/download/v1.0.2/baketool-1.0.2.zip)，无需解压。Choose the release asset under Assets. GitHub’s source archives are for development.
2. Blender 4.2+: `Edit > Preferences > Add-ons` → 右上角菜单 /Top-right menu → `Install from Disk...`
3. 选择 ZIP /Select ZIP → `Install from Disk`
4. 启用 BakeNexus /Enable BakeNexus

### 从源码安装 /From Source

1. 将仓库目录放入 Blender add-ons 目录/Put repo in Blender add-ons folder
2. 目录名必须为 `baketool`/Directory must be named `baketool` (物理目录名保持不变以保持兼容性)
3. 启用后在 `3D View > Sidebar > Baking` 访问/Access via `3D View > Sidebar > Baking`

## 快速开始 /Quick Start

1. 打开 `3D View`，在 Sidebar 找到 `Baking` 面板/Find `Baking` panel in Sidebar
2. 创建新 Job/Create new Job
3. SETUP & TARGETS: 指定对象、模式、分辨率/Specify object, mode, resolution
4. BAKE CHANNELS: 勾选需要通道/Select channels
5. OUTPUT & EXPORT: 保存路径、图像格式/Output path, image format
6. CUSTOM MAPS: (可选) 添加自定义通道/(Optional) Add custom maps
7. START BAKE PIPELINE
8. 在图像编辑器中检查结果/Check results in Image Editor

新建作业后，点顶部材质球图标 `One-Click PBR Setup` 追加基础色、粗糙度和法线。要写出文件，请打开 `To Disk`，先用空目录试烘；同名输出可能被替换。/Use the material icon to add Base Color, Roughness and Normal. Enable `To Disk` and choose an empty directory to avoid overwrites.

## 典型工作流 /Typical Workflows

### 单对象贴图 /Single Object

适合低模有目标材质、需快速生成贴图的场景。/For low-poly with target material.
- 新建 Job → 选择 `SINGLE_OBJECT` → 设置分辨率 → 勾选通道 → 执行/Create Job → Select SINGLE_OBJECT → Set resolution → Select channels → Run

### Selected-to-Active

适合高模到低模烘焙。/For high-poly to low-poly baking.
- 高模+低模准备 → Job 选择 `SELECT_ACTIVE` → 设置 cage/extrusion → 执行/Prepare high+low → Select SELECT_ACTIVE → Set cage → Run

### 拆材质与 UDIM /Split Material & UDIM

- 多材质物体: `SPLIT_MATERIAL`/Multi-material: SPLIT_MATERIAL
- UDIM 资产: `UDIM` 模式/UDIM assets: UDIM mode
- 单个网格对象可直接烘焙和保存多个 UDIM tile；多对象 UDIM 作业和多 tile 后处理暂不支持。组合、UDIM、拆材质和动画任务不自动应用或导出模型。/A single mesh can bake and save multiple UDIM tiles; multi-object UDIM and multi-tile post-processing are unavailable. Combined, UDIM, split-material and animation jobs do not apply or export models automatically.

### 自定义贴图与打包 /Custom Maps & Packing

从现有结果生成新贴图，合并到 RGBA。/Generate new maps from existing, pack to RGBA.

### 节点烘焙 /Node Baking

节点编辑器中激活节点 → 节点面板执行烘焙/Activate node in Editor → Bake via node panel

## 自动化与验证 /Automation & Verification

### CLI 测试入口 /CLI Test Entry

```bash
# 单元测试 /Unit tests
blender -b --factory-startup --python automation/cli_runner.py -- --suite unit

# 验证测试 /Verification tests
blender -b --factory-startup --python automation/cli_runner.py -- --suite verification

# 集成测试 /Integration tests
blender -b --factory-startup --python automation/cli_runner.py -- --category integration
```

### 跨版本验证 /Cross-Version Verification

```bash
python automation/multi_version_test.py --verification
python automation/multi_version_test.py --suite unit
python automation/multi_version_test.py --list
```

### Headless 烘焙 /Headless Baking

```bash
blender -b scene.blend --python-exit-code 1 -P automation/headless_bake.py -- --job "JobName"
blender -b scene.blend --python-exit-code 1 -P automation/headless_bake.py -- --output "C:/baked"
```

> `headless_bake.py` 会自动注册插件。请先在 `.blend` 中保存 Job，关闭降噪，并配置外部保存目录或传入 `--output`。/The script registers the add-on automatically. Save the job in the `.blend`, disable denoising and configure external saving or pass `--output`.

## 文档导航 /Documentation

- [用户手册](docs/USER_MANUAL.md) - 完整操作说明 /User Manual
- [开发者指南](docs/dev/DEVELOPER_GUIDE.md) - 架构与扩展点 /Developer Guide
- [自动化参考](docs/dev/AUTOMATION_REFERENCE.md) - 测试入口 /Automation Reference
- [生态说明](docs/dev/ECOSYSTEM_GUIDE.md) - 仓库结构 /Ecosystem Guide
- [标准化指南](docs/dev/STANDARDIZATION_GUIDE.md) - 编码规范 /Standards Guide
- [路线图](docs/ROADMAP.md) - 后续方向 /Roadmap
- [任务看板](docs/task.md) - 任务状态 /Task Board
- [更新日志](CHANGELOG.md) - 版本变更 /Changelog

## 仓库结构 /Repository Structure

```
baketool/  (物理目录名)
  automation/       自动化入口 /Automation entries
  core/           执行引擎 /Execution engine
  docs/           文档 /Documentation
  test_cases/      测试套件 /Test suites
  __init__.py     入口 /Entry point
  ops.py          操作符 /Operators
  property.py    属性定义 /Properties
  ui.py          界面布局 /UI layout
  constants.py   常量映射 /Constants
  preset_handler.py 预设 /Presets
  state_manager.py 状态管理 /State management
```

## 许可 /License

GPL-3.0-or-later - 见 [LICENSE](LICENSE) 文件/See LICENSE file.

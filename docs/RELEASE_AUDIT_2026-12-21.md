# BakeNexus 1.0.2 发布复核 · 2026-12-21

**正式版 v1.0.2，扩展最低版本 Blender 4.2。** 5.3.1 的 CPU 路径通过，当前机器的驱动无法验证该版 GPU；完整 8K 烘焙触发本机测试内存保护。请先备份工程。发布渠道为 [GitHub Releases](https://github.com/lastraindrop/baketool/releases/tag/v1.0.2)，Blender Extensions 平台审核独立进行。

## 交付文件

基线 `1d0dde6`，正式版本由标签 `v1.0.2` 标识。安装时选择 `dist/1.0.2/baketool-1.0.2.zip`；同目录 PDF 单独分发。

| 文件 | SHA-256 |
|---|---|
| `baketool-1.0.2.zip` | `72ef583299df5ec0f53bb55c004e8db4ad47a77d113b3ac9dc393d65f39bd217` |
| `QuickStart-ZH.pdf` | `1117ceefe91dfe371de4244b70d7d2c913ad1a66f24c3d4e698e2008bb147eac` |

正式 ZIP 为 825,847 字节，根目录 `baketool/`，61 个文本条目。固定顺序、时间戳、权限、LF 换行和存储方式。保留自检所需的测试及工具；图片、PDF、开发资料、临时输出和工程文件不入包。

深度验证包 `f27368fe46f9fc400f309630e81f599d7414d6f544b6369351e50cc41904cb64` 和更早的 `bb6c2363…` 均为历史候选。与深度验证包逐项比较，正式包调整了清单、插件描述、打包脚本和文档，烘焙逻辑、UI 与测试代码相同。正式包独立复验记录见本机 `test_output/verification-1.0.2-release.zip`。平台任务结果见 [Actions](https://github.com/lastraindrop/baketool/actions)。

## 正式包复验（72ef5832）

Windows x64 上，4.2.23、4.5.18、5.0.1、5.1.2、5.2.6、5.3.1 分别通过 `extension validate`、独立安装、重启加载、解压包 187/187 和前台降噪。5.3.1 另复测中文面板及缩略图。两次构建逐字节一致，CRC、61 个唯一条目及 55 个 Python 文件编译通过。下文压力测试、模型回读和交互细节来自此前的深度验证包。

## 最新版发现与修复

依据 Blender [5.3 官方目录](https://download.blender.org/release/Blender5.3/) 选取 5.3.1，便携版 Windows x64 ZIP 对照官方 SHA-256 校验后解压。另在本机 5.2.6 LTS 对照测试。旧包 SHA-256 与 12 月 12 日记录一致。旧包在 5.2.6 通过 184/184，在 5.3.1 通过 182/184，安装和重启均正常。

1. **预设名称丢失。** 5.3.1 的 `BakeJob.bl_rna.properties` 先列继承的只读 `name`，再列插件声明的可写 `name`。按键读取会得到前者，导致旧预设迁移和单作业导入测试失败，作业回到 `New Job`。`preset_handler.py` 按声明顺序构建属性表，与导出一致。原两项测试保留，新增两个中文作业及标准、自定义通道名称往返检查。已被旧版重存为默认名称的预设需要从原始副本恢复。
2. **前台降噪失败。** 5.3.1 真实前台的 64² 浮点输入在渲染返回成功后读到 256²、全零首像素的 Viewer，触发 `Missing or incompatible compositor viewer image`。后台运行会跳过真实降噪。`core/engine.py` 改为读取本次独立临时目录中的渲染结果：sRGB 字节图使用 Standard、无抖动 PNG，其他输入使用 32 位 EXR。回读后释放图像并清理目录。此路径会更新 `Render Result`、增加磁盘读写，需先保留重要渲染图。

3. **输出面板中断。** 展开 `OUTPUT & EXPORT` 后，已移除的 `LIGHTPROBE_CUBEMAP` 触发 `UILayout.label` 异常，后续控件无法绘制。改用 `OUTLINER_OB_LIGHTPROBE`，测试检查当前 Blender 的真实图标枚举。
4. **预设库重复选择和中文路径。** 4.2、5.2、5.3 对真实 JSON 目录的测试出现非法枚举或 UTF-8 解码错误。修复动态枚举字符串生命周期，给 `NONE` 保留编号 0，预设从 1 开始，切换目录时清理旧缩略图。补充预设库测试。六版均能连续两次载入“预设甲”，恢复分辨率 768 并重置选择。

## 深度验证包实测（f27368fe）

| Blender | 通过 / 跳过 | 官方校验、独立安装、重启 | 前台降噪、模态烘焙、GLB、CLI |
|---|---:|---|---|
| 5.3.1 | 187 / 0 | 通过 | 通过 |
| 5.2.6 LTS | 187 / 0 | 通过 | 通过 |
| 5.1.2 | 187 / 0 | 通过 | 通过 |
| 5.0.1 | 187 / 0 | 通过 | 通过 |
| 4.5.18 LTS | 187 / 0 | 通过 | 通过 |
| 4.2.23 LTS | 187 / 0 | 通过 | 通过 |
| 3.6.23 | 181 / 6 | 仅解压源码 | 未执行 |
| 3.3.21 | 180 / 7 | 仅解压源码 | 未执行 |

各版本失败和错误均为 0。计数为同一套测试重复执行。3.x 跳过五项 TOML 检查及 USD 扩展用例，3.3 另跳过多 tile 像素验证；正式扩展最低版本仍为 4.2。各版本在独立目录运行。后台整套测试从 ZIP 解压目录加载；安装重启另查 `bl_ext.user_default.baketool` 实际路径和场景属性。

- **数据保护**：套件覆盖非目标图、旧 Target、缺失输出、静音连线、重烘失败、同名冲突、自动 UV、Cage、通道间取消和动画帧恢复。5.3.1 另用中文对象名和目录连续三次烘焙 2048² 基础色；PNG 哈希一致，原图逐像素相同，活动节点恢复，图像和节点数量未增加。单次约 1.50–1.69 秒，仅为简单立方体 CPU 单采样记录。
- **前台**：独立进程检查 64² 浮点 Non-Color、128² 字节 sRGB、64² 字节 Non-Color；均值与输入 `(0.65, 0.35, 0.18, 1)` 的最大通道偏差低于 0.002，场景、相机、节点组、非 Viewer 图像集合恢复。另从安装实例运行开启降噪的三通道和 ORM，均返回四项 32² 结果，无遗留降噪临时目录。仅验证执行和均值，不评价降噪细节或透明边缘。
- **实烘与导出**：六版分别从已安装扩展对噪波、色带、凹凸材质运行 One-Click PBR，向中文目录写三张 512² PNG，核对尺寸、像素范围及材质节点、连线和活动节点快照。最终 5.3.1 包产出的三张图与图解采用的原图解码像素一致。自动 UV 的 GLB 解析出 `TEXCOORD_0`，原网格仍无新增 UV。CLI 无持久输出返回 1，指定 `--output` 返回 0 且 PNG 非空。
- **发布链**：Ruff `E9,F`、CI 忽略项下的 pycodestyle、`git diff --check` 和工作流 YAML 解析通过。测试矩阵新增 5.2.6 和 5.3.1，发布工作流补充 Linux 5.3.1 包验证及单独 PDF。

## 实际使用路径复核

### 界面与中断

六个扩展版本各截取 13 个中文界面状态，覆盖空作业、目标、通道、投射、UDIM、输出、动画与打包、自定义图、预设库、结果、节点和图像编辑器。以 Blender 5.3.1 的 280 像素宽侧栏为重点检查，收起无预设时的空预览区，为指定设备单独留出一行，打包选择器改为两列。461 个词条均含非空中文，动态状态及长路径仍可能显示英文或省略号。检查日志无面板绘制异常；未逐字校对所有语言或所有缩放比例。

![5.3.1 前台截图，依次为目标、通道、UDIM 和自定义图](assets/sidebar-531-zh.png)

使用 Blender `--enable-event-simulate` 和真实前台事件队列执行 2048² 六通道作业。首通道后发 `Esc → N` 恢复，第二通道后发 `Esc → Y` 取消。六版都返回 `Cancelled`，保留两张已保存的 PNG，清除忙标志，恢复原帧和子帧、引擎、采样、活动对象、选择及节点状态。未使用物理键盘；单次 Cycles 调用中途仍需等待。

### GPU 与通道内容

Windows、i5-10210U、GeForce MX250 2 GB、NVIDIA 441.12。每版在同一 1024² 棋盘格平面上分别指定 CPU 和 GPU；CUDA 配置中关闭 CPU，检查 `--debug-cycles` 的 `Path tracing on:`。四个烘焙通道另生成一张打包图，逐像素比较五张图。打包图指定 R=粗糙度 0.25、G=金属度 0.75，全图误差在 0.01 内。

- 4.2.23、4.5.18、5.0.1、5.1.2、5.2.6：每版四次 CPU、四次 CUDA，五张图同版本两轮最大绝对差均为 0。这是指定材质和设置的实测结果。
- 5.3.1：两轮共八次都落到 CPU。日志提示 `CUDA driver version 580 or above is required`，OptiX 也报告驱动过旧。未更换系统驱动。CPU 输出正常，不能据此宣称 5.3.1 GPU 已通过。

### 导出文件回读

每版分别输出 GLB、FBX 和 USD，切换绑定贴图开、关，共 36 份文件。Blender 新进程清空场景后逐个导入，检查单网格、面数、UV、贴图有无及 128² 尺寸。另用 Assimp（assimp-py 1.2.0）读取 GLB/FBX、OpenUSD 26.11 读取 USD。36 份均为等效 12 个三角面、带 UV；开启时解析到三种纹理引用，关闭时为零。未比较其他 DCC 软件的最终着色或灯光外观。

### 真实工程与高分辨率

在禁用脚本自动运行的独立进程打开 Blender 官方示例 [Monster Under the Bed，Metin Seven](https://download.blender.org/demo/cycles/monster_under_the_bed_sss_demo_by_metin_seven.blend)。36 个网格、521,712 个原始面，原文件 SHA-256 `9463082f8d365ad8ae19c1ba86429deb3b532c5a2d0db0b9492c3c759f64d28d`。未改写或分发示例。使用 5.3.1、CPU、512²：

| 对象 | 原始面数 | 基础色 / 粗糙度 / 法线 |
|---|---:|---|
| mask | 17,866 | 已有 UV，三张完成 |
| mattress | 108,032 | 仅法线完成，前两项明确报告 `Unsupported Surface shader` |
| monster | 14,246 | 临时自动 UV，三张完成 |

床垫的两个 Principled BSDF 经 Mix Shader 汇合。插件没有推断这种混合材质的唯一基础色和粗糙度，需按手册单独指定所需输入。**共成功 7/9 张。** 三次执行后，材质节点名和连线及静音状态、网格 UV 层名和材质槽、选中状态、活动对象及渲染引擎与测试前快照一致。进程峰值工作集约 2,937 MiB。

| 5.3.1 独立进程测试 | 结果 | 进程峰值工作集 |
|---|---|---:|
| 4096² 立方体，基础色、粗糙度、法线写 PNG | 通过，步骤约 25.62 秒 | 3,575 MiB |
| 8192 × 1024 基础色烘焙 | 通过 | 1,779 MiB |
| 8192² 生成、保存、重新加载 PNG | 尺寸、首尾像素通过 | 1,722 MiB |
| 8192² 完整单通道烘焙 | 初轮候选触发测试进程内存保护，未完成 | 停止前约 3,841 MiB |

上述峰值取自 Windows 进程工作集，包含 Blender，不能直接换算为最低内存。测试机总物理内存约 16 GiB，测试前可用约 4 GiB；完整 8K 在剩余物理内存低于 600 MiB、测试进程私有提交超过 8,500 MiB 或峰值工作集超过 5,200 MiB 时会被测试脚本停止。此保护仅存在于外部测试脚本。完整 8K 仍需在空闲内存更多的机器复验。

## 复验与边界

在干净的测试用户目录解压 ZIP，使用待测 Blender，在解压目录运行：

```text
blender -b --factory-startup --command extension validate <ZIP绝对路径>
blender -b --factory-startup --python-exit-code 9 -P baketool/automation/cli_runner.py -- --suite all --json suite.json
blender --factory-startup --python-exit-code 9 -P baketool/automation/check_frontend_denoise.py
```

前台脚本会关闭测试进程，需确认退出码为 0 且出现 `FOREGROUND DENOISE PASSED`。最终日志、截图、回读样本与探针在本机 `test_output/verification-1.0.2-final.zip`，不随扩展发布。`verification-1.0.2.zip` 对应首轮旧候选。

本机 5.3.1 报告 MX250 缺少 Vulkan 特性、Intel 驱动有已知问题，中文界面截图和取消测试采用 OpenGL。跨平台验证由 `.github/workflows/platform-check.yml` 在 Ubuntu x64 和 macOS ARM64 校验、安装、重启并测试同一 ZIP。三个工作流的 YAML 和 18 段 Bash 语法均已本地验证。未验证其他硬件、用户自己的生产工程、长期连续运行和跨软件最终画面。同名输出可能被替换；取消时已写出的结果保留。

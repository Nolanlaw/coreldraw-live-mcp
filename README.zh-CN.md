# CorelDRAW Live MCP

**在 Codex、DSH 等 MCP 客户端中，用自然语言创建和修改 CorelDRAW 原生图稿。**

[English](README.md) · [快速开始](#快速开始) ·
[客户端接入](docs/INTEGRATION.md) · [工作台](docs/WORKSPACE.md) ·
[疑难排查](docs/TROUBLESHOOTING.md)

![Windows x64](https://img.shields.io/badge/Windows-x64-0078D4)
![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB)
![CorelDRAW 2019](https://img.shields.io/badge/CorelDRAW-2019-00A651)
[![Apache-2.0](https://img.shields.io/badge/License-Apache--2.0-blue.svg)](LICENSE)

给 AI 一个绘图描述或概念稿，可以让它按要求构建图形、标注和图层；也可以打开已有
CDR，指定某个对象进行局部修改。图稿中的文字、曲线、图层和连接线保留为 CorelDRAW
原生对象，方便继续人工编辑。

> [!IMPORTANT]
> 当前是源码预览版，已在 Windows x64、Python 3.12 x64 和
> CorelDRAW 2019 x64（21.0.0.593）上验收。其他 CorelDRAW 版本需要单独验证。
> AI 模型及图片理解能力由所用客户端提供。CorelDRAW 2019 无法可靠保存部分补充平面
> Unicode 字符；桥接器会拒绝不支持的文字，避免静默损坏。

![可编辑的地层与断层示意图](examples/section-preview.svg)

*图中空间关系是示意，不是实测地质数据。示例会生成可编辑 CDR、检查点、SVG、
PDF 和离线绘制过程。*

## 可以做什么

- **创建与修改：** 原生形状、贝塞尔曲线、中文文字、图层、组和绑定连接线。
- **页面与版式：** 复制、删除、重排页面；设置原生表格的单元格格式、边距及行列分布，处理项目符号和首字下沉。
- **地质图件：** 根据明确数据绘制可编辑的玫瑰图、地层柱、稀土配分图、蛛网图和构造赤平投影，详见[地质图件说明](docs/GEOLOGY.md)。
- **参考图：** 导入 PNG、JPEG、BMP 或 TIFF 位图，并可调用 CorelDRAW 原生描图生成可编辑曲线，保留原图。
- **整理图层：** 将已有顶层对象或整组移动到可编辑图层；移动可能改变遮挡顺序，应核对预览。
- **图形组合：** 两个原生矢量对象可以合并、相交或裁剪，原始对象保留以便核对。
- **先看再改：** 按绝对路径打开 CDR 或绑定已打开图稿和页面，按文字、对象 ID、当前选择或区域读取。
- **人工接手：** 查看原生预览，暂停后手工调整，继续前重新读取；支持撤销、重做及检查点恢复。
- **查看过程：** 可选工作台提供快速完成、对象渐进和按保存顺序展示笔画；支持离线回放。
- **共用服务：** Codex、DSH 等客户端通过同一后台服务排队操作 CorelDRAW。

## 快速开始

### 1. 准备环境

- Windows x64，安装并能够正常使用 **CorelDRAW 2019 x64**。
- 安装 [Python 3.12 x64](https://www.python.org/downloads/windows/)。
- 准备支持自定义 Streamable HTTP MCP 的 AI 客户端；已实际测试 Codex 和 DSH。

把仓库下载或克隆到安装了 CorelDRAW 的电脑，解压到有写入权限的文件夹。
依赖安装在本项目的 `.venv`，正常使用不需要 Node.js。
固定依赖包含栅格区域分析和条码生成；可选 RapidOCR 引擎及其 ONNX 模型需要另行准备，
见[图像 OCR 说明](docs/TROUBLESHOOTING.md#optional-image-ocr)。

### 2. 安装和启动

依次双击 **Install.cmd** 和 **Start.cmd**，等待窗口显示 **Ready**。

也可以在项目目录的 PowerShell 中运行：

```powershell
.\Run.cmd install
.\Run.cmd start
.\Run.cmd config
```

### 3. 接入客户端

运行 **Config.cmd**，把对应条目合并到客户端实际使用的配置中，随后重载 MCP
或新开客户端会话。安装和配置入口不会覆盖原有模型、Provider 或凭据。

默认地址是 `http://127.0.0.1:18765/mcp`。
Codex、DSH 的配置位置及超时设置见[客户端接入说明](docs/INTEGRATION.md)。
自定义端口时，start、config、open 和 demo 都应传入相同的 `--port`。

### 4. 试一试

在接入后的客户端中说：

> 检查 CorelDRAW 连接并列出已打开的图稿。先绑定我指定的文档和页面，
> 给我看预览，暂时不要修改。

新建图稿时，可以向支持图片的客户端附上概念稿，并说明布局、文字、配色和可编辑
要求。修改已有图稿时，可以说：

> 先把原图另存为新的工作副本，再只把当前选中的标签改成 F2，保留其他对象和样式，
> 展示原生预览并保存 CDR。

位图描图只生成曲线，不会自动识别地质含义或生成可编辑文字。复杂概念稿仍需逐项
核对轮廓、文字、图层和专业标注，再保存 CDR。

也可以运行 **Demo.cmd**，它会在 `output/` 下创建新的输出目录，生成上面的示例。

## 工作方式

```mermaid
flowchart LR
    Client["Codex · DSH · 其他 MCP 客户端"] -->|本机 HTTP| Bridge["Python / FastMCP<br/>单条原生写入队列"]
    Bridge -->|COM 对象接口| Corel["CorelDRAW 2019"]
    Bridge --> Workspace["可选工作台"]
    Corel --> Files["可编辑 CDR · SVG · PDF · PNG"]
```

可选工作台地址为 `http://127.0.0.1:18765/studio`。工作台页面不必一直打开；
实时绘图时后台服务和 CorelDRAW 需要运行。笔画动画根据保存的图形和操作顺序展示，
不声称还原原作者的真实手绘轨迹。

## 常用入口

| 入口 | 用途 |
| --- | --- |
| `Install.cmd` | 在项目环境中安装固定依赖 |
| `Start.cmd` | 启动服务并等待就绪 |
| `Config.cmd` | 输出客户端配置片段 |
| `Doctor.cmd` | 检查 Python、环境和 CorelDRAW 注册状态 |
| `Workspace.cmd` | 打开可选工作台 |
| `Demo.cmd` | 在新目录生成可编辑示例 |
| `Stop.cmd` | 检查未完成写入后停止本项目服务 |

重启电脑后重新运行 **Start.cmd**。停止服务会保留 CorelDRAW 及其文档；
端口、字体和超时问题可查[疑难排查](docs/TROUBLESHOOTING.md)。

## 验收范围与限制

**0.5.0+local2019** 提供 34 个 MCP 工具。本机 CorelDRAW 2019 实测了页面操作、
表格格式、段落效果及五类地质图件，并核对原生预览、保存和重开。源码测试通过
1,469 项及 7 个子测试（本机测试环境含可选 OCR 依赖及模型）。Codex 和 DSH 已在此前实际调用共享 MCP 并编辑原生图稿；
新增地质工具已通过真实 MCP 调用验收，但尚未在两种客户端各重跑一次完整模型回合。

历史验收还覆盖 33 对象原生示例、2,637 对象公开复杂图和 Codex、DSH 实际会话；
旧版源码包在包含中文、空格、单引号的新目录完成安装及原生操作检查。
详见[验收说明](docs/RELEASE_VALIDATION.md)。

可选的本机 CPG 样式读取加速插件不包含在源码包中；未安装时使用标准 COM 读取，
处理复杂图稿可能更慢。

编辑使用绑定文档和结构化操作，并检查执行结果。如果结果未知，应使用同一请求编号
查询回执后再处理。复杂自由插画需要根据概念稿迭代；任意 CDR/SVG 往返、全部字体、
其他 CorelDRAW 版本及印刷认证仍需单独验证。已测试的复杂图完整保护检查约需一分钟。
服务监听本机回环地址，适合可信本机环境；客户端权限和沙箱由客户端自身配置，
仅限本机监听并不阻止其他本机进程调用服务。

早期一次隔离测试服务曾意外退出，原因未确认；后续完整示例和解绑关闭测试图后的
服务检查通过。如果服务退出，请查看 `logs/shared-stderr.log`，先核对未完成的请求。

## 开发与许可

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
.\.venv\Scripts\python.exe -X utf8 scripts\build_release.py
```

[参与开发](CONTRIBUTING.md) · [安全说明](SECURITY.md) ·
[更新记录](CHANGELOG.md) · [发布流程](docs/PUBLISHING.md)

本项目基于 [CubicDev1/corel-mcp](https://github.com/CubicDev1/corel-mcp)，
采用 [Apache-2.0](LICENSE)，保留原始 [NOTICE](NOTICE)。
原生图片反馈参考 [Anhfurev/coreldraw-mcp](https://github.com/Anhfurev/coreldraw-mcp)。
工作台使用官方 MCP SDK、Vivus 和 DOMPurify，锁文件及许可说明见
[server/ui](server/ui/)。地质参考成分和赤平投影计算分别采用 pyrolite 与
mplstereonet 的成果，源码包附带其 MIT 许可和来源。CorelDRAW、Python、字体和 AI 凭据由使用者自行准备。

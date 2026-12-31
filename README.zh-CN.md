# CorelDRAW Live MCP

**让 AI 在你打开的 CorelDRAW 里画图**

[English](README.md) · **中文**

![带断层的地质剖面，由 AI 画成 CorelDRAW 原生对象](docs/images/overview.zh.png)

[![安装测试](https://github.com/Nolanlaw/coreldraw-live-mcp/actions/workflows/install.yml/badge.svg)](https://github.com/Nolanlaw/coreldraw-live-mcp/actions/workflows/install.yml) [![许可证](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE) ![Windows 10 | 11](https://img.shields.io/badge/Windows-10%20%7C%2011-0078D4)

说出要画什么，图形、曲线、文字和图层就直接出现在你的文档里，之后可以照常修改。还能根据数据画地质图件，用名单批量套版，导出前检查页面。

## 可以这样说

- “画一张剖面：三层地层被一条断层错开，全部保持可编辑。”
- “把这六个步骤画成流程图，对齐摆整齐。”
- “用这组走向数据画一张玫瑰花图。”
- “把这个标志描摹成曲线。”
- “用 `名单.csv` 给每个人生成一张证书。”
- “检查页面有没有缺字和低清图片，然后导出 PDF。”

<a id="install"></a>

## 安装

需要 Windows 10 或 11，以及 CorelDRAW。只在 CorelDRAW 2019（64 位）上测试过，其他版本的表现可能不同。

**省事的办法：让 AI 替你装。** 把下面这句话发给 Claude Code、Codex 这类能运行命令的 AI：

```text
帮我装好 coreldraw-live-mcp，并接到你自己身上。安装说明：
https://github.com/Nolanlaw/coreldraw-live-mcp#install
```

**自己动手也只要几步。** 按 `Win` 键，输入 `cmd`，回车，打开命令提示符。

**1.** 安装 [uv](https://docs.astral.sh/uv/)，它会自动准备好 Python。装完关掉窗口，重新打开一个。

```bat
winget install astral-sh.uv
```

**2.** 安装 coreldraw-live-mcp。装完同样重新打开一个窗口。

```bat
uv tool install --python 3.12 https://github.com/Nolanlaw/coreldraw-live-mcp/archive/refs/heads/main.zip
uv tool update-shell
```

**3.** 运行一次。看到“安装成功”就装好了，窗口里还会列出接入 AI 软件的命令。

```bat
coreldraw-live-mcp
```

**4.** 接到你的 AI 软件上：

| AI 软件 | 怎么接 |
| --- | --- |
| Claude Code | 运行打印出来的 `claude mcp add …` 那一行 |
| Codex | 运行打印出来的 `codex mcp add …` 那一行 |
| Claude 桌面版 | 设置 → 开发者 → 编辑配置，贴入打印出来的 JSON，保存后从托盘彻底退出再打开 |
| Cursor | 把 JSON 贴进 `%USERPROFILE%\.cursor\mcp.json` |
| VS Code | `Ctrl+Shift+P` → **MCP: Add Server** → **Command (stdio)**，填刚才打印的 `.exe` 完整路径 |

配置文件里已经有别的服务时，只把里面那一段加进 `mcpServers`。JSON 长这样：

```json
{
  "mcpServers": {
    "coreldraw": {
      "command": "C:\\Users\\你的用户名\\.local\\bin\\coreldraw-live-mcp.exe"
    }
  }
}
```

开一个新对话，先问一句：**“检查一下 CorelDRAW 工具的状态”** 能答上来就可以用了。

<details>
<summary>给代为安装的 AI 看</summary>

不在交互窗口中运行 `coreldraw-live-mcp` 时，它会作为 MCP 服务启动，不打印说明，所以请直接用下面的命令接入。把路径换成 `uv tool dir --bin` 显示的文件夹，要写完整路径。

```bat
claude mcp add --scope user coreldraw -- "C:\Users\你的用户名\.local\bin\coreldraw-live-mcp.exe"
codex mcp add coreldraw -- "C:\Users\你的用户名\.local\bin\coreldraw-live-mcp.exe"
```

winget 首次运行会询问是否同意条款，可以加上 `--accept-source-agreements --accept-package-agreements`。`coreldraw-live-mcp --version` 可以确认安装。

</details>

## 它能做什么

| 方面 | 内容 |
| --- | --- |
| **画图** | 形状、曲线、文字、图层、连接线、表格、多页，合并、相交和修剪 |
| **地质图件** | 玫瑰花图、地层柱状图、稀土配分图、蛛网图、赤平投影图 |
| **照图重画** | 分析参考图，用 PowerTRACE 描摹位图。[加装组件](docs/TROUBLESHOOTING.md#reading-text-in-pictures)后还能读出图里的文字 |
| **用名单套版** | 用 CSV 批量生成 CDR 文件 |
| **检查和导出** | 页面尺寸、文字溢出、缺字、图片分辨率，导出 PDF、DXF、SVG、PNG、JPEG |
| **过程** | 边画边看预览，撤销和重做，存档点，把绘制过程导出成网页回放 |

## 用之前先了解

- 请先打开 CorelDRAW。工具只连接你已经打开的窗口，不会另外启动一个。
- 同一时间只能有一个对话操作 CorelDRAW。想让几个 AI 软件一起用，看[这里](docs/INTEGRATION.md#several-apps-or-chats-at-the-same-time)。
- 每一步都可以撤销，可以随时让 AI 暂停，也可以回到之前的存档点。
- CorelDRAW 2019 保存不了少数生僻字，遇到时工具会直接告诉你，不会写出错字。
- AI 读到的文字、数据和预览图会作为对话内容发给你使用的 AI 服务商。工具本身只在你的电脑上运行，不会另外上传文件。涉密资料请先确认能不能这样用。

## 遇到问题

<details>
<summary>提示“‘coreldraw-live-mcp’ 不是内部或外部命令”</summary>

关掉命令提示符，重新打开一个再试。还不行就运行 `uv tool update-shell`，再重新打开一次，或者重启电脑。

</details>

<details>
<summary>下载很慢，或者中途断开（国内网络）</summary>

先在同一个窗口里运行这两行，换成国内镜像，再重新执行第 2 步：

```bat
set UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple
set UV_PYTHON_INSTALL_MIRROR=https://mirror.nju.edu.cn/github-release/astral-sh/python-build-standalone
```

GitHub 本身打不开时，用浏览器下载 [ZIP 文件](https://github.com/Nolanlaw/coreldraw-live-mcp/archive/refs/heads/main.zip)，再从本地安装：

```bat
uv tool install --python 3.12 "%USERPROFILE%\Downloads\coreldraw-live-mcp-main.zip"
```

</details>

<details>
<summary>Windows 的“智能应用控制”拦截了程序</summary>

换用 Python 自带的方式安装和启动：

```bat
winget install Python.Python.3.12
```

重新打开一个窗口，再运行：

```bat
py -3.12 -m pip install https://github.com/Nolanlaw/coreldraw-live-mcp/archive/refs/heads/main.zip
py -3.12 -m coreldraw_live_mcp_app
```

最后一行会打印接入 AI 软件的命令，照着用就行。

</details>

<details>
<summary>AI 说找不到这个工具</summary>

改完配置要重启 AI 软件，再开一个新对话。在 Claude Code 里输入 `/mcp` 可以看到连接状态。

</details>

没解决？[提一个 issue](https://github.com/Nolanlaw/coreldraw-live-mcp/issues)，附上报错内容和 `coreldraw-live-mcp --version` 的结果。

## 更新和卸载

```bat
uv tool upgrade coreldraw-live-mcp
uv tool uninstall coreldraw-live-mcp
```

第一行更新，第二行卸载。运行前先退出 AI 软件，否则会提示文件正在使用。

卸载时也把 AI 软件里的那段配置删掉，例如 `claude mcp remove --scope user coreldraw`。设置和记录在 `%LOCALAPPDATA%\coreldraw-live-mcp`，不需要了可以一起删。

## 更多

工作方式：AI 软件通过 [MCP](https://modelcontextprotocol.io) 调用本工具，再由本机的 Python 程序通过 CorelDRAW 自带的自动化接口画图。

文档：[接入更多 AI 软件](docs/INTEGRATION.md) · [地质图件](docs/GEOLOGY.md) · [浏览器工作台](docs/WORKSPACE.md) · [疑难解答](docs/TROUBLESHOOTING.md) · [验证记录](docs/RELEASE_VALIDATION.md) · [更新记录](CHANGELOG.md) · [参与开发](CONTRIBUTING.md)

基于 CubicDev1 的 [corel-mcp](https://github.com/CubicDev1/corel-mcp)（Apache 2.0）开发。

以 [Apache 2.0](LICENSE) 许可证发布。本项目与 Corel 没有关系，也未获得其认可，软件名称归各自所有者。

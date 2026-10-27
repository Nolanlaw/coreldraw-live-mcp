# 公开生态对比与本分支定位

核验日期：2026-10-27。以下区分作者/官方文档、源码静态观察与本机运行证据。
比较的是对当前任务的适配，未进行跨产品同题速度、质量或稳定性排名。

0.4.0 的展示层继续复用公开实现：[MCP TypeScript SDK](https://github.com/modelcontextprotocol/typescript-sdk)
1.32.2 / MIT 负责真实 MCP 客户端；[Vivus](https://github.com/maxwellito/vivus)
0.4.6 / MIT 负责图元转路径和描边进度；[DOMPurify](https://github.com/cure53/DOMPurify)
3.4.17 使用 Apache-2.0 许可分支清理 SVG。3.4.16 被实际 npm audit 拒绝，
采用 [上游修补版](https://github.com/cure53/DOMPurify/releases/tag/3.4.17) 后审计为零已知漏洞。
没有使用受该公告影响的模板或 IN_PLACE 模式，仍采用已修补依赖。
外部样式过滤复用浏览器的 [CSSOM replaceSync](https://developer.mozilla.org/en-US/docs/Web/API/CSSStyleSheet/replaceSync)，
原生画面层级保持，动画使用展示副本；没有另造路径解析器或 Agent 通信协议。

| 路线 | 一手来源中的能力和条件 | 当前取舍 |
| --- | --- | --- |
| [CubicDev1/corel-mcp](https://github.com/CubicDev1/corel-mcp) | 0.2.2 的会话编辑、紧凑工具、预览/导出，Apache-2.0；远端 HEAD 仍为本分支基线提交 | 已复用主框架。本日读取 operations.py 仍有 Text=3、BottomLeft=1 的常量；本机类型库验证后已纠正，不能仅按 README 推断可用性 |
| [Anhfurev/coreldraw-mcp](https://github.com/Anhfurev/coreldraw-mcp) | README 列出 81 工具、布尔/复制/翻转/间距等更广操作；Apache-2.0；vision.py 返回真实 MCP 图片 | 功能广度值得按需吸收。本轮吸收图片返回方式，接入既有绑定、单位和只读验证；该项目其他能力未在此机复现，工具数不作为质量分数 |
| [Illustrator 官方 MCP](https://helpx.adobe.com/illustrator/desktop/connect-with-other-apps-and-tools/about-using-ai-tools-with-illustrator.html) | 官方正文仍标 Beta，40 工具/动作，面向当前 Illustrator 文档；商业宿主 | 若愿意以 AI 文档为母版，是有价值的对照路线；本轮没有实际安装和同题测试，不能认定比本桥更稳或更快 |
| [Figma Write to canvas](https://developers.figma.com/docs/figma-mcp-server/write-to-canvas/) | 官方远程 MCP / Plugin API 创建真实组件、变量、自动布局，Beta；指定计划和编辑权限 | 设计系统/UI 更适配。不是当前 CDR 原生编辑需求的直接替代；本轮只读文档 |
| [Penpot 官方 MCP](https://github.com/penpot/penpot/tree/develop/mcp) | 主仓库中的 MCP + Plugin API，插件通过 WebSocket 连服务；主仓库 MPL-2.0 | 开源设计文件协作可选。旧 penpot-mcp 仓库已说明并入主仓库，后续应读新位置；本轮未做运行验证 |
| [Shriinivas/inkmcp](https://github.com/Shriinivas/inkmcp) | SVG / inkex、实时实例、截图；README 明确 Linux-only / D-Bus；AGPL-3.0 | 可借鉴 SVG 原生编辑方式。此具体桥不能直接作为 Windows Corel 替换；没有据此推断全部 Inkscape MCP 都只支持 Linux |
| [Recraft 官方 MCP](https://www.recraft.ai/docs/mcp-reference/getting-started) | 远程 OAuth，矢量/位图生成与变换、风格、矢量化；使用订阅 credits | 适合作为可选素材引擎。没有接入或消费额度，不代替母版的尺寸、关系、文字和局部保持 |
| [ELK / elkjs](https://github.com/kieler/elkjs/issues/81) | 维护者要求调用方按真实字体/渲染计算标签宽高；EPL-2.0 | 结构图出现实测布局需要时接入。当前地层边界有明确几何，未加入不需要的默认依赖 |

本机相对基线的证据增量是：真实 v21 类型库、不同单位/原点、文档与页绑定、局部字符
编辑、原生连接跟随、回滚、超时去重、人工接手、保存副本重开，以及离线回放。它支持
发布一个针对已验收宿主的 source preview，不支持宣称已全面超越上述生态。

同题 SVG 往返的本机结果：视觉可用且无整图位图，但 CDR 中的原生连接关系变成普通
曲线，文字对象从 12 个拆成 20 个。继续使用 CDR 为正式编辑母版，SVG 为交换/展示。

本轮沿实际缺口增加了对象子集读取、原生区域预览、Corel CQL 批量属性读取及完整曲线
元素签名。公开复杂图含 2,637 个原生对象、1,831 条曲线、216 个可编辑文字，无整图
位图化。字体替换和文字替换暴露的字号/粗体/位置副作用已进入原生回归与结果断言。

多宿主连接复用 FastMCP 的标准 Streamable HTTP 和
[DeepSeek Harness 官方 MCP client](https://github.com/deepseek-ai/deepseek-harness)
（已安装 0.2.1-rc.3、MIT），没有另造消息协议或 Agent 调度器。Codex 使用原生 MCP 配置
及正常审批；本机服务保持一个 STA 写入队列。实际客户端结果见本机验收回执。

属性查询采用 [Corel 官方 CQL 文档](https://community.coreldraw.com/sdk/w/articles/179/using-corel-query-language-cql-to-search-for-objects-in-coreldraw-and-corel-designer-documents)
中的数组与 COM 属性访问方法；语言分支处理依据
[W3C SVG switch 规则](https://www.w3.org/TR/SVG11/struct.html#SwitchElement)。只运行内部常量
查询，不向模型开放任意 CQL 或 COM 执行。一个进一步的分组批量查询实验没有获得
实质收益，未纳入主线。需要结构图布局时再接 ELK，需要图标/插画时再接可选矢量引擎。

本轮实际阅读了各行链接所对应的正文或仓库文件。外部项目能力主要为官方/作者声明，
源码常量和预览路径为静态观察；本分支的性能、可编辑性和兼容性只按已有本机证据陈述。
比较来源不构成跨许可源码混入；本次没有复制 MPL/AGPL/EPL 项目的实现。

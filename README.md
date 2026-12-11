# InkStruct（墨构）

拖动图片标注时可直接看到手写笔迹跟随，松手提交位置。字体库的「更多操作 → 转换并保留原包」可生成 v1 副本，可选保留压力与时间。完成后显示原包路径和实际新增空间。旧文档继续沿用原字体；如需切换，请选择 v1 后点击「用于当前文档」。

团队成员先阅读 [GitHub 协作与环境准备](docs/COLLABORATION.md)；两组任务书和公共接口在 [团队任务目录](docs/team_tasks_20261022/组长准备与协作清单.md)。Android 在独立私有仓库 [InkStruct-Android](https://github.com/lixiang1haoo-glitch/InkStruct-Android) 开发。

当前源码版本为 **0.2.16 Windows 测试版**。 本子转向时，预览与重新对位共用该版式的纸面原点；底纸、笔迹和原点一起转向。 在插件库打开「书写压力变换」的设置，可用方向键移动笔尖、调整点动步长和速度，再在测试纸上试写并记录轻笔和重笔。软件按设备和笔具保存这组标定。 可以从「插件库 → 在线插件」单独下载「本子转向书写」，在当前文档中选择单页转向，或让奇数页、偶数页交替按 0° 与 180° 摆放。 可导入「笔墨测量」插件生成分组横线绘图，测量笔芯的实际书写距离。 左侧「插件库」可在「在线插件」浏览并下载公开仓库的插件，在「已安装」查看权限并启停。 写字机可用「断墨续写」从本页指定的一笔继续书写，预览按实际执行笔序标出起笔位置。生成页集中显示书写者、字表和当前批次。符合校验的同字原稿始终优先使用，计算生成指标时单独显示评分进度。汉字采集按实录笔迹保存，支持连笔。排版可对齐 Markdown 字段和纯文本行。直连书写从首次运动指令计量本次速度，并逐步修正预计剩余时间。采集任务、样本库、生成结果、字体库、模板库与本地模型采用顶部命令栏。采集任务管理和资源详情可在原窗口内重命名或删除。设置的资源列表支持为采集任务、样本组、字体和模板重命名。样本组可以按书写者和笔迹类别删除。仅回报机器坐标的兼容 GRBL 设备可沿用原有的连接与初始化流程。初始化向导可通过 X/Y 试动识别已验证的 CoreXY 电机坐标回报方式，并在后续连接时复用。对已识别的奎享式设备自动完成兼容握手。Windows 的「设置 → 应用偏好 → AI 助手」可直接添加到已验证的 DeepSeek Harness 桌面版，其他 MCP 客户端可复制连接配置。设置页分别显示本机服务测试和客户端调用验证结果。排版工具栏的「与 AI 协作」允许编辑当前打开的项目和未保存草稿，修改更新页面预览并可撤销。可用 Agent 创建和局部编辑项目、对比页面预览、批量填表及导出 PDF 和写字机 SVG。预印模板支持用整纸或区域的实测宽高标定。排版的问题面板集中显示需要处理的问题和可核对的字形差异。字形替代可按处定位，导出按所选页检查。排版预览复用画面相同的页面。删除无需重排的行末句号时更新笔迹所在的小区域，两页同屏时也按实际编辑页更新。编辑 SVG 标注时，复用未受影响的预览图块。新建自定义模板可从 PDF、图片或空白纸开始，先确定纸张与页序，再识别可填写字段和正文区。评分格优先使用印刷表头命名，可在页面预览中双击字段填写。略有倾斜时，可先预览拉正再确认使用，或沿用原图。书写时可以关闭设备管理窗口，作业继续。连接时只读取电机保持设置；需要时可在设备管理手动切换。当前设备连接或书写时也可登记另一台写字机。双栏初始化向导依次核对三个方向、记录抬落笔高度、用俯视示意图设置笔架停放位置并实测 X/Y 长度。正常重连复用已确认结果。写字机设备管理支持导出通信日志，方向键旁纵向排列点动步长、XY 运动速度和 Z 轴速度。生成页默认使用 6.3.8 原录优先（宽松），制作字体包时可按笔迹来源选字形。汉字采集提供字体补录任务。字体库与模板库在所选资源标题旁提供「用于当前文档」。写字机侧栏在主操作旁显示开始书写或续写所需的下一步。制作字体包时可直接查看汉字、英文正体和数字的可用量，其他类别和制作选项可展开查看。写字机初始化现在使用独立的分步向导，X/Y 试画只出现在轴线校正步骤。写字机通过独立向导设置停靠点和试画 X/Y。已知设备重启行为时可直接校准，也可按向导检测三轮。设备管理按识别结果列出串口，已有设备可重命名或移除。模板编辑器可从图片和 PDF 页识别自由、横线和方格正文区；方格模板支持逐格书写。设置按范围标记草稿，正文统一按笔迹紧凑排列。导出自动检查所选内容。打开旧文档时，软件可从本机同版字体补齐新增文字，并保留原有选样。排版界面的「位置标记」可显示停靠点、纸面原点和当前笔尖，并可直接打开应用偏好，为三个标记分别选择样式和颜色。写字机侧栏显示已耗费时间、预计剩余时间、已书写距离和剩余书写距离。左下角「设置」集中管理当前文档、新建文档默认和应用偏好。Windows 排版页右侧的「写字机」标签支持通过串口连接炽写 N1 等兼容 Grbl 与 Z 轴升降笔的设备。默认书写进给为 5000 mm/min，支持工作坐标的设备使用 OpenInk 控制器连续发送书写与试走指令，升降笔沿用本机设备参数，Pn 引脚状态随回包记录。汉字样本和标点与扩展的四个常用操作统一放在画布左侧。新建任务时可在弹窗内选择或新建书写者，标点与扩展的样本在后台核对。继续录制在后台核对待录样本，录制输入不匹配时可在画布上方就地切换。采集任务采用统一新建流程，推荐汉字按累计 150／450／950 字目标补缺。采集支持数位笔、触屏和鼠标（含映射为鼠标的串流）。应用设置加入「关于」页。Windows 安装时自动添加或更新参考字体，包含参考汉字以及 user_001 的英文、数字、标点和数学符号。Windows 安装器会先检查目标目录中的 InkStruct 和 MCP 进程。安装前可选桌面或开始菜单快捷方式，默认仅选桌面。安装结束时默认勾选「启动 InkStruct」。

写字机初始化用缓慢的呼吸边框指示下一步操作，可在首次试笔前设置 Z 轴速度，日后可在设备管理按设备调整。可选择 Windows 已配对的出站蓝牙 COM 口。「通信与高级调试」实时显示收发，接管串口后可发送文本命令或原始字节。

本版生成使用结构库 v2 与 6.3.8。部件迁移前检查左耳、乍等已复核的部件笔势和邻笔归属，保留符合结构的连写。同一份作者档案的单笔、部件和轮廓索引可供多个生成进程复用。选择多份候选时，生成器会保留首次出现的不同写法及其顺序。已录样本可直接重新建档生成，已有字体和历史批次仍可打开。


排版支持「纯文本」：输入或粘贴文字，空格、空行和换行会保留，可沿用手写字体与模板。

写字机一次书写所选的一页。每台设备在本机保存停靠点、轴线校正和各版式的纸面原点。换纸沿用相同版式的实测位置，单张印偏时可以临时对位。正常完成后设备抬笔回停靠点，核实到位后提示取纸。设备重连时会核对位置，必要时可对准已登记的纸面标记恢复停靠点。

0.1.123 将多页预览的书写用时估算移至后台，回看近期页面时可复用缓存。

0.1.122 在写字机方向键旁提供点动步长和运动速度下拉框。在排版、设备管理或对位窗口改速，会立即保存到当前设备。

0.1.121 将短段抬笔到位复核统一用于手动点动、自动回到对位点、笔间空走和抬笔试走。

0.1.120 新增断笔续写、PDF 第三点复核、按笔具校准笔高和写前估时，可减少独立表线与图形之间的空走。

0.1.119 修复关闭软件工作范围时，手动点动偶发单帧轴限位引起的断开。

0.1.118 支持确认制作和导入本机大容量字体。可选择候选单独导出通用 v1 副本。生成后的来源分和多样性分跟随「计算方式」并行统计。

0.1.117 可直接导入 InkStruct / OpenInk 通用 v1 字库。导入旧字体包时自动转换，并保留原包供已有文档使用。

0.1.116 支持在对位页设置步长、抬笔点动并记录实地 A、B 点。可按 Ctrl 滚动滚轮放大纸面，拖动平移，点击倍率恢复整页。

0.1.114 按设备保存「运动速度」，点动、空走和纸上书写使用同一个 X/Y 速度。升级后沿用此前保存的速度。工作范围可按需启用。本机测试版随本地安装包和 ZIP 交付。[GitHub 公开测试版 0.1.113](https://github.com/lixiang1haoo-glitch/InkStruct-Public/releases/tag/app-v0.1.113)

0.1.113 支持登记纸张挡边处的可见纸角。重新连接 N1 后，将抬起的笔尖对准同一纸角，可恢复机身笔位和已登记的安全范围。同一组挡边、纸型、朝向和模板摆放下，换纸后可确认沿用对位。设备管理的点动和试画也会在已验证固件和已确认范围内复核短暂 X/Y 限位输入。

0.1.112 修复排版写字机侧栏拉高时方向键纵向间距变大的问题。统一方向控件在窗口缩放时保持紧凑，纸面对位从「当前页对位」进入。

0.1.110 增加独立的写字机设备管理、按模板源页的纸面对位和可选的抬笔试走。样本库可直接导入并按来源登记书写者。

0.1.100 的采集页提供累计 32、100、400 字三档推荐录制任务，打开任务时按当前书写者的已有合格样本计算剩余字数。

0.1.99 的排版工具栏显示「导出…」文字，写字机 SVG 直接显示高级设置。样本库中的同字样本按可用宽度自动换行。

0.1.97 起，历史生成结果的汉字来源按整字笔迹取景，生成字形和来源笔迹在预览时平滑绘制。点击生成笔段可高亮对应原笔迹。

汉字样本和标点与扩展的操作按钮采用两行排版，与画布纵向居中。按 Shift+Enter 可暂时跳过当前字。

0.1.76 起，v6.3 默认优先使用通过整字校验的同字分笔或连笔原稿。生成页可独立计算来源分和多样性分。[生成评分说明](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/faq.html#generation-scores)

0.1.75 增加图片标注。独立编辑窗口沿用文档手写字体，支持拖动定位和单独调整字号。[图片标注教程](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/lesson-plan-template.html)

0.1.74 支持表格总宽随内容收窄，适用于普通排版和纸张行格排版。[0.1.74 Windows 安装器与 ZIP](https://github.com/lixiang1haoo-glitch/InkStruct-Public/releases/tag/app-v0.1.74)

0.1.70 将 v6.3 连笔支持接入桌面采集、生成与制包，Windows 安装和卸载界面使用简体中文。[发行记录](docs/RELEASE_0_1_70_WINDOWS.md) · [在线文档](https://lixiang1haoo-glitch.github.io/InkStruct-Public/)

0.1.64 收紧设置、生成和采集页的短字段与滑块，长路径和搜索框随窗口伸展。见 [Windows 交付记录](docs/RELEASE_0_1_64_WINDOWS.md)。

0.1.67 在「设置 › 应用设置 › 主题」提供跟随系统、浅色和深色，保存后立即切换。公式设置及印刷参考、手写预览使用当前主题配色。见 [Windows 交付记录](docs/RELEASE_0_1_67_WINDOWS.md)。

0.1.48：左侧常驻采集／生成／排版，底部依次为字体库、模板库及设置；名称与版本显示在系统标题栏。字体库提供精简列表、真实汉字／公式预览及保留草稿的试写，其他页面统一视觉层级，完整校验和旧文档冻结选样保持。见 [Windows 交付说明](docs/RELEASE_0_1_48_WINDOWS.md)。

0.1.46：支持展开总量最多4 GiB的字体，保留单成员、点数及完整校验限制；生成页每字成品上限可选1–64份，默认4份，均衡使用不同完整部件和真实录制样本。生成方法仍为v6.2 exp，旧字体、文档与冻结选样不自动改变。见 [Windows 交付说明](docs/RELEASE_0_1_46_WINDOWS.md)。

0.1.45：统一浅色控件和主操作，排版支持源码／并排／预览三种显示模式，属性栏明确对象、样本与作用范围。见 [Windows 交付记录](docs/RELEASE_0_1_45_WINDOWS.md)。

0.1.41：合入独立排版更新，修复 LaTeX 单参数、全角点、hbar 合成、横线与括号伸缩，新增换行、物理分页和正文换框。见 [Windows 合并交付说明](docs/RELEASE_0_1_41_WINDOWS.md)。


0.1.40：内置可核实版本的完整命名字表、显式缺口确认、一简多繁与地区成员查询；保留完整供体池及按字多进程。见 [Windows 交付记录](docs/RELEASE_0_1_40_WINDOWS.md)。

0.1.38：SVG 后台导出、多页进程并发及串行回退；保留冻结快照、全部导出设置和用户数据。见 [Windows 交付记录](docs/RELEASE_0_1_38_WINDOWS.md)。

0.1.36：SVG 比例校正先严格校验原始排版，再同步缩放输出坐标、画布尺寸与 viewBox，笔宽不变；原文档与预览不变。见 [Windows 交付记录](docs/RELEASE_0_1_36_WINDOWS.md)。

0.1.35：第三个标签页统一为“字体与模板”，提供真实笔迹预览、字符与样本检查、来源版本、模板缩略图与库内副本。“用于当前文档”先确认实际适配影响；新文档默认独立设置，移出资源可恢复。见 [Windows 交付记录](docs/RELEASE_0_1_35_WINDOWS.md)。

InkStruct 是一个以汉字结构先验驱动的个性化在线手写轨迹生成项目。名称中的 **Ink** 表示用户墨迹与书写风格，**Struct** 表示项目用标准结构约束内容正确性。

核心生成层级为：

```text
整字布局 → 部件整体轨迹 → 部件内部笔画 → 在线采样点
```

标准结构库固定目标字的笔数、笔顺和关键拓扑；作者采集提供个人轨迹。当前桌面使用 6.3.8；旧 CLI 和研究入口有各自默认值，实验必须记录真实方法。不要求逐用户训练或 GPU。

完整文档请从 [`docs/README.md`](docs/README.md) 开始：

- [`docs/PROJECT_OVERVIEW.md`](docs/PROJECT_OVERVIEW.md)：项目定位、核心原理、系统组成与适用边界。
- [`docs/USER_GUIDE.md`](docs/USER_GUIDE.md)：安装、桌面应用、完整 CLI、数据协议、训练与故障排查。
- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)：结构数据库、轨迹生成、笔顺对齐和模型架构。

## InkStruct 0.1.67 集成应用

0.1.34：六辐星号由录制减号合成，比号复用冒号，公式圆圈复用中文句号；新字体保留来源与动态数据。页码向上为上一页、向下为下一页。见 [Windows 交付记录](docs/RELEASE_0_1_34_WINDOWS.md)。

0.1.33：CPU 预览缓存与预取优化；齿轮“预览绘制”可选 GPU，失败自动回退 CPU，下次启动生效。新增 ℃／–／～ 的明确字形合成规则。SVG 导出弹窗统一页码、表格内容、路径优化、横纵比例校正及文本框边界定位短线。见 [Windows 交付记录](docs/RELEASE_0_1_33_WINDOWS.md)。

0.1.32：新增 v6.2 exp，先检查竖弯钩与止部关键笔兼容性，再重试合格来源；保留 v6.1 exp 和 v4 adaptive。现有字体、样本及文档冻结资源不自动改写。user_001 验证合并字体仅更新“孔”“正”；“孔”末笔无合格作者来源，明确保留参考缺口。 见 [Windows 交付记录](docs/RELEASE_0_1_32_WINDOWS.md)。

0.1.31：修复紧凑公式中数字“1”占位过窄的问题，参照表格数字规则保留最小占位并居中补白；不缩放字形、不改变表格普通数字规则及冻结选样。见 [Windows 交付记录](docs/RELEASE_0_1_31_WINDOWS.md)。

0.1.30：新文档公式按真实笔迹紧凑排列，减少运算符、分式与根式净距；根号和伸缩括号默认使用录制字形缩放。保留字号、上下标比例、数学轴与冻结选样，旧文档不自动重排。见 [Windows 交付记录](docs/RELEASE_0_1_30_WINDOWS.md)。

0.1.29：新文档标点按实际笔迹宽度紧凑排列，中英文均不预留半字或整字空位；路径优化默认开启。旧文档保留已保存的间距和优化选项，公式、代码规则及冻结选样不变。见 [Windows 交付记录](docs/RELEASE_0_1_29_WINDOWS.md)。

0.1.28：修复模板中不可容纳对象清空整份预览的问题，保留已排正文和脚注，明确提示停止及未排范围；资源目录采用独立有界容量以支持较大字体文档重开，保留全部校验。见 [Windows 交付记录](docs/RELEASE_0_1_28_WINDOWS.md)。

0.1.27：新文档分数线默认使用字体中的数学减号 `−` 横向拉伸，保留笔迹纵向起伏。旧文档保持原来源；缺少减号仍报错。见 [Windows 交付记录](docs/RELEASE_0_1_27_WINDOWS.md)。

0.1.26 扩展 SVG 的明确跳过范围：已载入位图和缺失的本地 PNG/JPEG 引用均可在确认后跳过，分别显示数量并提供文件名详情。缺失错误保留，未知类型、缺失 SVG、非法资源及其他错误仍阻断。见 [Windows 交付记录](docs/RELEASE_0_1_26_WINDOWS.md)。

0.1.25 含非 SVG 参考图片时可在提示后导出其余内容，保留图片占位和图题，并记录跳过清单；缺字、公式错误及越框仍阻止导出。见 [Windows 交付记录](docs/RELEASE_0_1_25_WINDOWS.md)。

0.1.24 将图片默认改为高 60 mm、宽度按原图比例计算，默认页移除宽度设置；支持公式直接包含汉字及汉字上下标。见 [Windows 交付记录](docs/RELEASE_0_1_24_WINDOWS.md)。

0.1.23 修正英文采集留白造成的疏散字距，字符校正预览显示真实邻字；旧文档保持原字距，可明确切换。见 [Windows 交付记录](docs/RELEASE_0_1_23_WINDOWS.md)。

模板现分为简单模板与自定义模板，支持起始页组、多个循环布局、有序正文框和单份 Markdown 命名字段。制作与管理从左下“字体库 → 模板”进入，当前文档套用与表单填写在右侧“文档资源”。见 [模板使用说明](docs/TEMPLATE_SINGLE_FLOW.md) 和 [Windows 验收](docs/RELEASE_0_1_22_WINDOWS.md)。

表格、图片设置全部陈列。排版预览点击字符，可在右侧“字符校正”调整位移和宽高，范围分为“仅此处”“本文同一样本”“本文同一字符的全部样本”；后两项可同时保存到字体包的新版本。见 [字符校正更新与验收](docs/RELEASE_0_1_20_WINDOWS.md)。

完整字体导入使用最多四个进程完整校验，保留阶段进度；参数禁用滚轮改值，正文设置全部展开，公式预览默认开启辅助线；见 [字体导入性能验收](docs/RELEASE_0_1_18_WINDOWS.md)。

齿轮保存本机全局默认，重启后保留并供新文档使用；已有项目保留原参数。排版右侧“元素属性”用于表格和图片的独立设置，可恢复沿用本文默认。公式设置按内容限定窗口最小宽度，无需横向滚动。详见 [0.1.16 Windows 验收](docs/RELEASE_0_1_16_WINDOWS.md)。

统一应用将采集、生成、字体与模板和 Markdown 排版放在同一窗口，支持完整 `.inkfont` 的发布、导入与文档冻结。使用说明和验证边界见 [0.1.67 集成应用](docs/INKSTRUCT_0_1.md)。源码入口为 `inkstruct-app`，独立应用构建入口为 `packaging/build_inkstruct_app.py`。应用版本 0.1.67 与 Python 库版本 0.2.0 独立。生成页默认 **v6.2 exp（推荐）**，另可选 **v6.1 exp**、**v4 adaptive**；从采集样本统一导入、建档、生成并发布字体。独立 CLI 的默认仍为 v4 adaptive，研究训练入口不随用户应用提供。Windows 初始化、命令和实际验收结果见 [Windows 初始化记录](docs/WINDOWS_INITIALIZATION_20261015.md)。

新版4 GiB限制按ZIP成员展开总量计算，不按压缩文件大小计算；32 MiB单成员、每候选点数、来源和哈希等原检查保留，超限结果不会发布。字体格式不变，但旧2 GiB读者不能读取超过旧上限的包。同源user_001八份上限字体实测：全结构库＋其余字符约611 MB，简体支持字集＋相同其余字符约454 MB，压缩空间减少约25.7%；简体包展开量仍超过2 GiB，需新程序读取。详见[容量与简体对照](docs/FONT_CAPACITY_SIMPLIFIED_20261104.md)。这些为字体文件体积，不是应用安装包体积。

## 当前状态

- 结构库包含 9,574 个有效简繁字符。
- 风格档案和生成任务按书写者 ID 隔离，运行产物保存在本地且不纳入源码仓库。
- 全量生成支持结构库中的 9,574 个字符，并通过 manifest 实现断点续跑。
- 默认生成采用平滑的 `adaptive` 部件模式：优先使用整组 `ComponentTrajectoryPrototype`，证据不足时逐级退回部件布局、条件化笔画和标准中心线；每笔通过开放 B-Spline 与弧长重采样输出 24–128 个节点。
- v5 已完成三个固定种子的正式训练和固定折消融；强制 v5 的 DTW/SDF 均弱于 v4，校准安全模式会回退到 v4，因此生产默认保持 `ComponentTrajectory v4 adaptive`。
- 样本对齐支持笔数相同但笔顺错误的全局匹配：高置信错序自动纠正，歧义错序隔离并进入质量审计，不再污染部件轨迹原型。
- 项目只关注几何字形与在线轨迹；当前不优化连笔，不导出 TTF/OTF。

## 环境

macOS 可执行 `bash scripts/setup_macos.sh` 安装 CPU、桌面和开发环境，然后双击根目录的 `run_inkstruct_generator.command` / `run_inkstruct_collector.command`。旧机器数据恢复、外部采集器路径和验证范围见 [Mac 安装说明](docs/MAC_SETUP.md)。

项目要求 Python 3.12 或 3.13。确定性生成、采集、结构检查和测试可在 CPU 上运行；只有实验性的分层残差模型训练需要 NVIDIA GPU。正式三种子训练协议见 `scripts/train_v5_formal.ps1` 和 `configs/training/v5_formal.json`。

Windows PowerShell：

```powershell
python -m venv .venv  # 先确认 python 为 Python 3.13 x64
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -e ".[desktop,dev]" "pyinstaller>=6,<7"
.\.venv\Scripts\python.exe -m inkstruct.application --workspace workspaces\windows
```

如果需要运行测试和代码检查，可改为安装开发依赖：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[desktop,dev]"
```

若需要训练功能，再安装带 CUDA 的 PyTorch，并执行：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[train]"
```

仓库内的 `requirements.lock` 和 `requirements.txt` 属于历史研究环境；桌面启动不要用它们安装整套环境。桌面 extras 包含生成必需的 Matplotlib，不需要 CUDA 或 PyTorch。

## 快速使用

查看或重建结构库：

```powershell
.\.venv\Scripts\inkstruct.exe structures info
.\.venv\Scripts\inkstruct.exe structures build
```

导入兼容 `handwriting_single_v1` 的单字 JSON，并建立一次性缓存风格档案：

```powershell
.\.venv\Scripts\inkstruct.exe samples import "C:\path\to\user_001" --writer user_001
.\.venv\Scripts\inkstruct.exe profile build --writer user_001
```

指定内容或所有支持字符生成：

```powershell
.\.venv\Scripts\inkstruct.exe generate --writer user_001 --text "墨构手写"
.\.venv\Scripts\inkstruct.exe generate --writer user_001 --all-supported --run-id all_supported
```

生成阶段只读取已缓存的 `profiles/<writer-id>/profile.json`，不会为每个目标字重复读取原始 JSON 或风格图片。

## 采集器与生成器

采集界面提供“单字任务采集”和“字母与符号”两页。点击“创建任务”，勾选英文正体、英文斜体、数字、运算符、希腊字母等类别并设置份数（默认 5）。允许不同笔数，保存原始轨迹和混排参考度量。[使用与构建说明](docs/SYMBOL_CAPTURE.md)。

两个桌面应用已经分离：

- 双击 `run_inkstruct_collector.cmd` 启动采集器；它负责记录书写轨迹、重录和更新采集任务，并在田字格左侧显示静态笔顺参考。
- 双击 `run_inkstruct_generator.cmd` 启动风格生成器；它负责样本导入、建档、文本生成和结果预览。
- `release/InkStructCollector/` 是不含 PyTorch/CUDA 的轻量 Windows 采集包。

命令行等价入口：

```powershell
.\.venv\Scripts\inkstruct.exe collector
.\.venv\Scripts\inkstruct.exe generator
```

## 数字表格排版

双击 `run_inkstruct_table.command`（Windows 为 `.cmd`）启动 HTML 数字表格排版，支持合并单元格与物理尺寸设置，导出子元素仅为 path、路径指令仅 M/L 的写字机 SVG。[使用说明](docs/TABLE_EDITOR.md)。

## Markdown 混排与字形检查

双击 `run_inkstruct_editor.command`（Windows 为 `.cmd`），进入左侧 Markdown 编辑、右侧分页预览。当前支持正文、标题、列表、引用、基本强调和一般表格，表格与图片可设置文档默认及每个元素的个性化参数，导入旧 `.inktable`、保存可移植 `.inkdoc`，并导出全文写字机 SVG。详见 [Markdown 混排编辑器](docs/MARKDOWN_MIXED_EDITOR.md)。

窗口可切回纯文本模式，支持点字放大、好/不好/待复核标记、备注、筛选、检查项目保存及评价 CSV 导出。同一字形的重复字共享评价，新版本字形不会误套旧评价。旧 `.inkreview` 打开后自动使用纯文本模式。详见 [纯文本检查应用](docs/TEXT_REVIEW_APP.md)。

生成器的“页面预览…”入口仍只读查看纯文本页面并导出 SVG/PNG。重复字、空白和原始换行保留；缺字或溢出阻止正式导出。公式、模板和页面拖拽尚未接入混排编辑器，阶段范围见 [混排实施记录](docs/MARKDOWN_MIXED_LAYOUT_PROGRESS_20261013.md)。初始方案评审见 [排版计划评审及构建记录](docs/PAGE_LAYOUT_PROGRESS_20261009.md)。

## 推荐、检查与评测

边界修复采用 `whole_glyph_fit_v1`：仅对实际越界的整字统一等比适配，避免逐点裁切造成末端压平；正常边界接触保持原样。轨迹附带 `canvas_fit`，评估报告包含适配数量及需复核字符。旧生成目录需要新 `--run-id` 重新生成，不能直接续跑得到修复结果。采集器新增留白参考框和触边保存确认。实施状态与剩余质量改进任务见 [交接文档](docs/HANDOFF_CANVAS_AND_QUALITY.md)。

根据 9,574 字中的部件频数和当前档案覆盖缺口推荐补采字符：

```powershell
.\.venv\Scripts\inkstruct.exe collect recommend --writer user_001 --count 200
```

针对指定生成字符集生成 90/95/99/99.9/100 分五档最少字符采集计划：

```powershell
.\.venv\Scripts\inkstruct.exe collect coverage-tiers --writer user_001 `
  --index artifacts\samples_merged_202608201606\user_001\index.jsonl
```

该命令输出一份带档位的审计 CSV 和五份增量、可直接导入采集器的 CSV。预计分数假设新增
样本通过对齐与档案抽取，采集后仍需重新建档验证。

将结构库导出为 GB2312 大陆标准简体包与非大陆标准简体包，并只针对简体包规划：

```powershell
.\.venv\Scripts\inkstruct.exe structures export-packages `
  --output-dir configs\character_packages
.\.venv\Scripts\inkstruct.exe collect coverage-tiers --writer user_001 `
  --index artifacts\samples_merged_202608201606\user_001\index.jsonl `
  --target-package mainland_standard_simplified_gb2312
```

检查错误笔画数、低置信对齐和待重录样本，并验证生成结果：

```powershell
.\.venv\Scripts\inkstruct.exe samples audit --writer user_001
.\.venv\Scripts\inkstruct.exe evaluate --run outputs\user_001\all_supported_component_trajectory_v4
```

## 输出协议

默认生成目录为：

```text
outputs/<writer-id>/<run-id>/
├─ manifest.json
├─ trajectories/U+XXXX.json
└─ previews/
   ├─ U+XXXX.svg
   └─ U+XXXX.png
```

每个 `personal_trajectory_v1` JSON 包含字符、结构库版本、风格档案版本、生成置信度，以及各笔的标准笔画 ID、笔顺和 `x/y/t_ms/pressure/pen_state` 点序列。内部几何坐标统一为 `[0,1]`、左上角原点、Y 轴向下。

## 项目结构

```text
InkStruct/
├─ src/inkstruct/                   核心包、CLI 与桌面应用
├─ tests/                           单元与集成测试
├─ docs/                            项目介绍、完整手册、架构和研究说明
├─ scripts/                         环境、评测和批处理脚本
├─ packaging/                       轻量采集器打包脚本
├─ third_party/makemeahanzi/        标准中心线与拆字数据
├─ configs/                         训练、实验、字符包和采集计划配置
├─ artifacts/                       本地数据库、样本索引和报告（Git 忽略）
├─ profiles/                        本地版本化风格档案（Git 忽略）
├─ outputs/                         本地生成轨迹与预览（Git 忽略）
├─ data/                            可选训练数据（Git 忽略）
└─ release/                         本地打包结果（Git 忽略）
```

## 测试与代码检查

```powershell
.\.venv\Scripts\python.exe -m pytest
.\.venv\Scripts\ruff.exe check src tests scripts packaging
```

强制生成不变量包括：输出笔数与标准结构一致、笔顺连续、坐标有限、部件引用有效，以及未知字符不得静默替代。

## 数据与许可

项目代码采用 MIT License。汉字结构数据来自 Make Me a Hanzi，具体来源和许可说明见 `THIRD_PARTY_DATA.md`。CASIA 与用户手写样本不是项目代码的一部分，使用、分发和商业化前需分别确认数据授权；项目不会修改外部原始样本。

`.venv/`、`data/`、`artifacts/`、`profiles/`、`outputs/`、`release/`、模型权重、缓存和本地 `.env` 文件均由 `.gitignore` 排除，不应提交到远程仓库。克隆源码时使用 `git clone --recurse-submodules` 获取 Make Me a Hanzi 子模块；子模块只记录上游提交引用，不在本仓库中复制第三方依赖源码。

原 SDT 仅作为项目演进来源和效果对照，不再参与 InkStruct 当前运行路径。

## 完整源轨迹实验入口（默认关闭）

Mac 生成器的“轨迹路径”可选“完整原始部件”或“保护折钩的轻量简化”，并选择同一作者的高保真副档案。“高保真副档案”按钮将档案保存到独立的 `profiles/source_runs/` 子目录，不覆盖既有风格档案；实验界面输出位于 `outputs/source_experiments/`。默认仍为 v4 adaptive 平滑生成。

CLI 示例（Mac，仓库根目录）：

```bash
.venv/bin/inkstruct generate --writer scx --text '侈徼劓岛' \
  --profile profiles/scx/profile.json \
  --source-profile profiles/source_v1_20261007/scx/profile.json \
  --trajectory-mode source-raw --source-nested-views \
  --output-root outputs/source_experiments
```

将 `source-raw` 换成 `source-simplified` 即使用输出坐标误差上限 0.004 的保护性简化。两条路径先确定同一套完整部件供体和共同等比变换；不逐笔拟合，不在简化后重新选供体。实验入口固定原 A 的 `adaptive`、强度 1，不与神经检查点混用。

评测时用 `--source-characters train_characters.txt` 显式限定允许提供部件的训练字符，文件为 UTF-8 字符列表，忽略空白；同字全部重复样本共同纳入/排除，目标同字始终不能提供跨字候选。A 的 `--profile` 也必须独立由训练集建立。未指定训练字符表的普通生成使用源档案中所有非目标字实例，不能据此宣称留出效果。

每个实验轨迹 JSON 增加 `source_components`，保存候选、共同变换、源点索引、输入哈希、简化/部件回退及逐笔几何审计。原有置信度沿用 A，尚未校准为新轨迹质量；源映射支持分数单独记录。运行身份变化会拒绝续跑，需新建 run-id。[接入验证和限制](docs/SOURCE_GENERATION_ENTRY_20261007.md)。

## 绘图与资源管理

绘图的「纸面 → 纸张尺寸」可一键选择 A4、A5、A3 的纵横方向或 190 mm 方形，也可直接输入纸宽、纸高。切换纸面保留图层的毫米尺寸和位置，可撤销。

绘图可独立导入单线 SVG 和图片。在画布上拖动图层或右下角手柄，用 Ctrl 多选后编组，按毫米调整位置与大小。预览可顺时针或逆时针每次旋转 90°，只改变看纸的方向，预览区右上角固定显示 +X、+Y，箭头随视角转动。滚轮围绕指针缩放，中键、空格加左键或「平移」工具可拖动画布。「适合窗口」找回整张纸。「设置 → 应用偏好 → 资源」显示分类占用，点击类别可管理模型或搜索本机条目。图层可输入任意角度，绕选区中心旋转生效并保存到工程。「锁定编辑」保护图层的位置和形状。列表勾选控制编排时是否可见；「参与书写」独立控制落笔预览、导出 SVG 和实际书写，隐藏的图层仍可参与书写。图片参考层只用于编排。文件菜单可保存含原素材的 .inkdraw 工程。右栏「写字机」与排版共用设备控制面板。「位置标记」显示停靠点、纸面原点与当前笔尖；右上角方向指示沿用纸面原点颜色。

图片提线使用可选的本地 FLUX.2 klein 4B。可在设置的「应用偏好 → 资源」下载、继续下载、从本机导入、迁移或移除模型。提线时可保留自动推荐的 Vulkan 显卡，也可手选显卡和快速、质量档。估时注明来源。转换时会自动拉直平直线段并平滑曲线，保护尖角与交叉点。核对结果后选择「添加为单线图层」。资源页还可查看样本、生成结果、字体和模板占用并进入对应管理入口。

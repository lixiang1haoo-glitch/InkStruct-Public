# InkStruct 墨构

**用手写笔迹排版，把文字、公式、表格和插图一起写到纸上。**

InkStruct 是一款本地运行的手写排版与写字机工具。可以用随安装包提供的参考字体排实验记录、课堂笔记和预印表格，也可以采集自己的笔迹制作字体。排好的文档可以导出 PDF，或由 InkStruct 直接控制写字机逐页书写。需要单独画一张插画时，**绘图**可以从图片提取能够落笔的单线线稿。

[下载 Windows 正式版](https://github.com/lixiang1haoo-glitch/InkStruct-Public/releases/latest) · [文档站](https://lixiang1haoo-glitch.github.io/InkStruct-Public/) · [版本记录](https://github.com/lixiang1haoo-glitch/InkStruct-Public/releases)

**[Windows 0.2.26 公开测试版](https://github.com/lixiang1haoo-glitch/InkStruct-Public/releases/tag/app-v0.2.26)** 把绘图的图层和属性放在右侧，拖动分隔条就能调整两栏高度。写字机面板在窄窗口下也能完整显示点动步长和速度。 [查看测试版源码](https://github.com/lixiang1haoo-glitch/InkStruct-Public/tree/app-v0.2.26)

**Windows 0.2.16 正式版** 可在插件库校准轻笔和重笔，支持平面点动和试写。本子转向时，预览和重新对位共用版式的纸面原点。 [0.2.16 发行说明](https://github.com/lixiang1haoo-glitch/InkStruct-Public/releases/tag/app-v0.2.16) · [插件库使用指南](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/plugins.html)

[功能一览](#功能一览) · [下载安装](#下载安装) · [快速上手](#快速上手) · [常见问题](#常见问题) · [反馈与贡献](#反馈与贡献)

![InkStruct 排版界面，完整的 A4 单摆实验记录包含手写正文、装置图、测量表格和计算公式](docs/images/inkstruct-readme-overview.png)

《单摆实验记录》使用 `user_001` 的笔迹排成。装置图、三组计时读数和结果计算都能在同一页核对。

## 功能一览

### 排版与纸张模板

- **一页混排正文、公式、表格和插图。** 用 Markdown 写标题、数据表和公式，用单线 SVG 放入可落笔的装置图。可以单独调整一个段落的对齐方式，或在指定位置手动换页。已有按空格和换行排好的文字，可用**纯文本**保留原样。 [Markdown 排版指南](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/markdown.html)
- **沿用手头的纸张。** 普通 A4 纸可直接用内置模板。横线纸、方格纸或学校印好的实验报告纸，可以从 PDF 或图片制作模板，设置正文区和要填写的字段。模板可以配置不同的首页和续页，保存到模板库后供其他文档使用。 [纸张与模板](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/templates.html)
- **留存可继续编辑的项目。** 保存为 `.inkdoc` 可保留原文、排版设置和已选字形。要查看或打印完整页面时导出 PDF。要交给其他写字机软件时，使用**写字机 SVG**输出笔迹路径。 [排版与保存](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/layout.html)

### 采集笔迹与制作自己的字体

1. 在 **采集 → 汉字样本** 建立书写者，通过 **新建任务…** 选推荐字表、导入自己的字表，或为已有字体安排补录。英文字母、数字和标点可在 **标点与扩展** 采集。保存的笔迹可在**样本库**复查。 [采集指南](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/capture.html)
2. 在 **生成** 选同一书写者，用 **从文档提取汉字…** 得到待生成字表，再点 **开始生成**。完成后核对字数和来源。字形可以来自整字原录，也可以由已有笔迹部件组合。缺字时可以有针对性地补录。 [生成指南](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/generate.html)
3. 点 **制作字体…**，核对汉字批次与各类字符的可用量，选择字形来源，再点 **制作并加入字体库**。在字体库用自己的正文试写，检查字母、数字和标点后，可将字体用于当前文档、设为新文档默认或导出为 `.inkfont`。 [字体库指南](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/fonts.html)

![InkStruct 生成结果界面显示一批汉字的完成数和字形来源](site/public/screenshots/v0200/generation-result.png)

### 把插画画到纸上

1. 在 **绘图 → 导入素材…** 放入照片或彩色插画。选中图层，从 **更多图层操作** 打开 **图片提线…**。首次提示缺少模型时，可在 **设置 → 应用偏好 → 资源 → 模型** 下载或导入。
2. 对照原图和提线结果，检查主体轮廓是否连贯、背景是否有多余笔画。满意后点 **添加为单线图层**。已有单线 SVG 时可以直接导入。
3. 在纸面上调整尺寸和位置，用 **只看书写内容** 核对会被画出的线条。保存 `.inkdraw` 以便继续编辑。在同一界面用写字机试走和书写，也可以 **导出单线 SVG…** 给其他软件。 [完整绘图示例](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/drawing.html)

![图片提线窗口左侧为彩色人物插画，右侧为 InkStruct 提取的单线线稿](site/public/screenshots/v0202/drawing-extraction.png)

### 连接写字机书写

InkStruct 可以直接控制炽写 N1 等兼容设备。第一次连接时，在 **写字机 → 设备管理…** 初始化，用测试纸核对运动方向和抬落笔，并设置一个方便取纸的停靠点。 [设备连接与初始化](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/write.html)

1. 在 **排版** 或 **绘图** 打开 **写字机** 侧栏，选择本次要写的一页。固定纸张并设置本版式的**纸面原点**，让预览里的位置对应到机器上的纸。
2. 先点 **预览落笔区域**，再点 **抬笔试走**。核对实际经过的位置、机器行程和夹具，再点 **开始书写…**。
3. 等侧栏确认本页完成、笔尖抬起并回到停靠点，再取纸。写下一页时换纸、核对对位，再手动选页启动。要中途停下来，可用 **写完本笔并保留进度**，下次核对同一张纸和已经写完的笔迹后续写。 [试走、书写与续写](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/write.html#dry-run)

![模拟 N1 完成抬笔试走后，右侧显示所选页已就绪，可以开始书写](site/public/screenshots/v0200/write-ready.png)

若使用其他软件控制设备，从排版的 **导出…** 选择 **写字机 SVG**。导入后用一段已知长度的线核对毫米尺寸，根据接收软件的实际比例设置校正。 [写字机 SVG 导出与比例校正](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/write.html#export-svg)

## 下载安装

在正式发布页展开 **Assets**，选择 Windows x64 包。初次使用选安装版即可。 [Windows 正式发布页](https://github.com/lixiang1haoo-glitch/InkStruct-Public/releases/latest)

| 版本 | 文件名后缀 | 怎么用 |
| --- | --- | --- |
| 安装版 | `-Windows-x64-Installer.exe` | 双击运行。升级时先按提示退出正在运行的 InkStruct 或 MCP，然后选择快捷方式。默认添加桌面快捷方式，并在安装完成后启动。 |
| 免安装版 | `-Windows-x64.zip` | 完整解压，再双击目录里的 `InkStruct.exe`。若字体库没有参考字体，用 **导入字体…** 选择解压目录里的 `参考字体.inkfont`。 |

两种包都需要 **Microsoft Visual C++ x64 运行库 14.51 或更新版本**。若安装器有提示，安装微软的 x64 运行库后再运行安装器。免安装版则在安装运行库后重新打开 `InkStruct.exe`。 [运行库安装说明](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/faq.html#runtime)

## 快速上手

先用**参考字体**和**普通页面**排一页。做到保存和出 PDF 这一步无需连接写字机。

1. 打开 **排版**。已有正文可用 **文件 → 导入 Markdown / 文本…**，也可直接粘贴。想按原样排文字选 **纯文本**。想跟做下面这个带公式和表格的记录，选 **Markdown 混排**。
2. 到 **字体库** 选 **参考字体 → 用于当前文档…**。等适配检查完成，点 **应用到本文**，回到排版。
3. 检查标题、公式和表格是否完整显示。若状态栏有缺字、图片缺失或内容超出纸面的提示，点 **查看问题** 定位。用 **文件 → 保存项目** 存为 `.inkdoc`，再用 **导出… → 整篇 PDF** 保存供查看和打印的成品。

```markdown
# 单摆计时记录

摆长约 25 厘米。从摆球经过最低点时开始计时，记录 10 次完整摆动的用时。

| 次数 | 10 次摆动用时（秒） |
| --- | --- |
| 第一次 | 10.02 |
| 第二次 | 10.06 |
| 第三次 | 10.04 |

平均用时 10.04 秒，单次摆动的周期约为

$$
T = \frac{10.04}{10} = 1.004\,\mathrm{s}
$$
```

这是便于直接粘贴的短样。想继续用图文混排，或按纸样调整标题和正文位置，可以下载教程的完整源文与模板。 [A4 物理笔记教程与练习文件](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/student-notes.html)

## 常见问题

### 装好后找不到参考字体？

先打开**字体库**，清除搜索词和书写者筛选。免安装版可从解压目录导入 `参考字体.inkfont`。找到后点 **用于当前文档…**，确认排版中显示实际笔迹。 [参考字体的位置与应用](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/faq.html#reference-font)

### 预览少了几个字，或者数字、标点空着？

从排版底部的 **查看问题** 找到缺失的字符，再核对当前使用的字体。使用自制字体时，检查生成结果是否有该汉字，以及制包时是否加入了需要的扩展类别。 [按出现缺字的位置查原因](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/faq.html#missing-glyphs)

### PDF 有一幅图，为什么写字机 SVG 或试走里没有？

PDF 可以保留普通位图和纸样底图，写字机需要能够跟随的笔迹路径。要让机器描绘插画，先在绘图中提取单线，或先准备可落笔的单线 SVG，再检查书写时实际包含哪些笔画。 [书写路径与导出](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/write.html#export-svg)

### 设备已连接，开始书写仍然不可用？

查看侧栏主按钮旁的说明。常见原因包括未选书写页、当前纸面原点待确认、预检未通过或尚未完成抬笔试走。遇到越界提示，先核对纸张摆放和实际行程。 [书写按钮不可用时的检查](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/faq.html#plotter-start)

### 显示已连接，抬笔或落笔没有反应？

在同一次运行中连接设备、尝试落笔和抬笔各一次，再从 **写字机 → 设备管理… → 导出通信日志…** 保存 TXT。反馈时带上应用版本、设备型号和两次操作的实际表现。日志可能包含运动坐标，分享前可先查看。 [设备日志说明](https://lixiang1haoo-glitch.github.io/InkStruct-Public/guide/faq.html#plotter-log)

## 反馈与贡献

- **报告问题。** 附上应用版本、Windows 版本、复现步骤和界面提示。涉及排版时，可以附可公开的最小样例。涉及设备时，请注明型号和连接方式，并按上面的步骤导出通信日志。 [提交 Issue](https://github.com/lixiang1haoo-glitch/InkStruct-Public/issues/new/choose)
- **阅读源码或参与开发。** 开发者文档包含文件格式、源码导航、命令行和构建说明。 [开发者文档](https://lixiang1haoo-glitch.github.io/InkStruct-Public/developers/) · [贡献指南](CONTRIBUTING.md)

## 许可与致谢

InkStruct 源码采用 MIT 许可。字形结构数据使用了 Make Me a Hanzi 的资料，数据和第三方组件各自适用其许可。感谢 `user_001` 授权本页展示笔迹。 [MIT 许可](LICENSE) · [第三方数据来源与许可](THIRD_PARTY_DATA.md) · [第三方组件声明](THIRD_PARTY_NOTICES.md)

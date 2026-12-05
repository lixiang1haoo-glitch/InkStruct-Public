# 排版输入与模板

本页按 **0.1.200** 说明程序接入的输入、模板和预检。想在桌面上编辑内容，见 [用 Markdown 控制手写版面](../guide/markdown) 和[纸张与模板](../guide/templates)。

## 选择文本或项目作为输入

| 现有数据 | 使用方式 |
| --- | --- |
| UTF-8 文本 | 通过 `render` 或 `preview` 用默认纯文本模式，保留可见字符。 |
| UTF-8 Markdown | 渲染时显式指定 `--mode markdown`，按标题、列表、公式、表格等语义处理。 |
| 已有排版项目 | 直接读取 [`.inkdoc`](./inkdoc)，该包附带内容模式、样式与嵌入资源。 |

输入文本内的本地图片路径需有可访问的资源。如果另设素材根目录，可在原文渲染时用 `--image-root`。先用 `document inspect notes.md` 核对语法节点，再用 `document resources` 检查字形覆盖。报表中的结构有效、可用于预览及可写字机导出是分别检查的状态。 [命令示例](./cli)

## 字段、换框和换页

支持的语法以同版[使用指南](../guide/markdown)为准。用 `\newpage` 指定新页，用 `\framebreak` 推进模板正文框。这两类命令都应放在外层正文，单独占行。普通段落可用对齐块指令。0.1.200 的 Markdown 不再识别脚注和 Obsidian 扩展。

命名字段的标识取自模板的字段声明。CLI 的 `inspect-slots` 给出 `fields` 和 `markdown_skeleton`，可直接用后者生成输入骨架。例如模板声明 `title` 后可写：

```markdown
:::field title
实验记录
:::

正文继续排入正文框。
```

## 页面模板的结构

v3 模板的协议名为 `inkstruct_page_template_v3`。它包含纸面几何、版式、起始及循环页组、按顺序接续的正文框和可选的字段声明。字段 ID 以英文字母开头，后接字母、数字、连字符或下划线，最长 64 个字符。字段框引用声明 ID，显示名称可以另设。

```powershell
& $python -m inkstruct.cli document template new --format v3 --output template.json
& $python -m inkstruct.cli document template validate template.json
& $python -m inkstruct.cli document template inspect-slots template.json
& $python -m inkstruct.cli document template validate-document two-shapes.inkdoc
```

最后一条命令用实际项目校验模板和内容。核对报告的 `exportable`、`plotter_exportable` 及 `diagnostics`。写字机还需要按真实纸张对位。 [模板 CLI](https://github.com/lixiang1haoo-glitch/InkStruct-Public/blob/app-v0.1.200/src/inkstruct/document/template_authoring.py)

### 纸张行格 {#paper-grid}

`layouts[].frames[]` 的正文框可带 `paper_grid`。省略时为自由正文。下面示例为 20 列方格，省略 `columns` 或设为 0 则为 21 行横线：

```json
{
  "paper_grid": {
    "first_mm": 7,
    "last_mm": 187,
    "rows": 21,
    "columns": 20
  }
}
```

首末基线以框顶为零，单位毫米。行数为 1–1000，列数为 0–1000。只有一行时首末位置相同，多行时按首末位置等距分布，行距至少 0.1 mm。需要在相邻正文框之间续排时，按模板中正文框的顺序验证。 [模板数据与校验](https://github.com/lixiang1haoo-glitch/InkStruct-Public/blob/app-v0.1.200/src/inkstruct/document/flow_template.py)

---
description: 按 InkStruct 0.1.200 说明 .inkdoc 的 ZIP 成员、内容模式、冻结选样、模板和校验。
---

# 项目文档 .inkdoc

<script setup>
import { withBase } from 'vitepress'
</script>

`.inkdoc` 是 InkStruct 排版的可编辑项目。它把 UTF-8 原文、排版规则、实际用到的字形和素材放进一个 ZIP。打开项目时会重新布局。本文以 **Windows 0.1.200** 的读写器为准。<a :href="withBase('/developer-examples/two-shapes.inkdoc')" download>下载合成项目样例</a>

## 主要成员

| 路径 | 用途 |
| --- | --- |
| `manifest.json` | 项目协议、源文语法版本、数学语法版本、选样种子、优化选项及各成员 SHA-256。 |
| `source.md` | 权威原文，UTF-8。纯文本项目也使用此成员名。 |
| `identity.json` | 文档和字符身份，为选样提供可跨编辑跟踪的锚点。 |
| `styles.json` | `page`、`body`、`flow` 分别描述页面、基本字高和笔宽、排版流程与模板参数。 |
| `selections.json` | 按 `occurrence_id` 保存每次出现选中的候选和字形度量。 |
| `resources.json`、`assets/<sha256>.json` | 字形目录及其原始数据。目录以 `source_file` 引用成员。 |
| `images/<sha256>.original`、`images/<sha256>.png` | 按需保存导入原件和栅格预览数据。线条 SVG 保留原件。 |
| `font-source.json` | 可选的字体发布身份，含 `font_id`、`release_id`、`core_hash`。 |
| `reviews.json` | 字形评价记录。旧包缺少该成员时按空列表读取。 |

## 内容模式、模板与迁移

读取时先核对清单的 `dialect` 和样式记录。0.1.200 写出的 Markdown 混排项目可省略 `flow.content_mode`，纯文本写入 `"content_mode": "plain-text"`。接入时根据这个记录解释 `source.md`。仅靠扩展名会把纯文本里的 Markdown 符号误解析。

启用命名字段的模板保存于 `flow.template`，字段值通过原文中的字段块保存。模板还可包含页面组、正文框顺序、横线或方格信息。写字机的停靠校正、纸面标记测量等按设备存于本机，移动项目后仍按设备的本机数据对位。

读入器对受支持的旧 Obsidian 项目使用当前 Markdown 规则，对旧换框命令等执行相应迁移；退役的脚注样式会被忽略。用 0.1.200 重存项目时以当前样式写入。需要核对迁移前后的呈现时，先为原文件保留副本。 [项目读取实现](https://github.com/lixiang1haoo-glitch/InkStruct-Public/blob/app-v0.1.200/src/inkstruct/document/package.py)

## 冻结选样与资源

样例的原文为 `A A`，两次 `A` 各有自己的 `occurrence_id`。读取器按 `character`、`asset_id`、`sample_id` 和 `metrics_key` 在嵌入目录定位各自选中的字形。仅更新字体库时，已有项目的冻结选择仍使用项目里的数据。

嵌入目录是这个项目保存的资源集合。关联字体身份可帮助定位原字体发布版本，项目包也可脱离本机字体库使用已有候选。增加正文后，可用[资源检查](./cli#检查缺字)找出新出现的缺字。

## 表格总宽设置 {#table-total-width}

`flow.table` 保存文档默认，`flow.table_overrides` 保存独立表格覆盖。`total_width_mode: "content"` 表示总宽随内容计算。该字段省略时，使用手动总宽 `width_mm`。列宽方式由 `width_mode` 决定，固定列宽 `fixed` 需要手动总宽。 [表格样式定义](https://github.com/lixiang1haoo-glitch/InkStruct-Public/blob/app-v0.1.200/src/inkstruct/document/table_style.py)

## 协议版本、读取与校验

| 清单中的 `schema_version` | 0.1.200 写入条件 |
| --- | --- |
| `inkstruct_document_package_v1` | 未启用命名字段，且嵌入目录没有字体核心候选。 |
| `inkstruct_document_package_v2` | 未启用命名字段，且嵌入目录至少有一个字体核心候选。 |
| `inkstruct_document_package_v3` | 启用了命名字段，同时声明 `template_content_protocol: "inkstruct_named_fields_v1"`。 |

源码调用 `inkstruct.document.package.load_package(Path(...))` 可取得 `session`、`resolver`、`page`、`style`、`flow` 和迁移提示。另存时使用同版本的 `save_package`。修改原文时应通过 **SourceSession** 维护身份，再重新解析和核对选样。直接改 ZIP 成员会影响清单哈希、源码身份和字形引用。

检查涵盖包和内容语法版本、成员路径与字节哈希、字形资源与原始轨迹的一致性及选样引用。0.1.200 的包读取上限为压缩 200 MB、展开 500 MB、30,000 个成员，普通单成员上限 16 MB，`resources.json` 上限 128 MB。 [项目包校验源码](https://github.com/lixiang1haoo-glitch/InkStruct-Public/blob/app-v0.1.200/src/inkstruct/document/package_validation.py)

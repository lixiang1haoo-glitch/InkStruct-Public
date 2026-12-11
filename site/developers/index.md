# 开发者文档

<script setup>
import { withBase } from 'vitepress'
</script>

开发者文档覆盖命令行、项目与字体交换、模板、插件和构建。应用版本、Python 项目版本和文件格式版本各自演进，各页注明参考版本。想用 Windows 界面完成采集、制包或排版，请从[使用指南](../guide/)开始。

| 我想做什么 | 从这里开始 |
| --- | --- |
| 看项目缺哪些字，或把文档渲染成 SVG | [CLI 与快速开始](./cli) |
| 读取字体的字符、候选、轨迹和来源 | [字体包 `.inkfont`](./inkfont) |
| 读取项目的 Markdown 或纯文本、嵌入资源和冻结选样 | [项目文档 `.inkdoc`](./inkdoc) |
| 从其他工具生成排版内容或模板 | [排版输入与模板](./layout-inputs) |
| 接入写字机面板或在插件库提供设置 | [声明式插件](./plugins) |
| 准备采集任务，追踪某个字形从哪里来 | [采集、生成与字形来源](./glyph-sources) |
| 找到相关模块、从源码构建或提交改动 | [架构与源码导航](./architecture) · [构建、验证与贡献](./contributing) |

## 最小交换示例

两个文件使用脚本构造的几何笔迹。同一个 `A` 有两份候选，文档里的两个 `A` 各自选中一份。把文档单独移到另一个目录，仍能使用其中的两份冻结笔迹。

- <a :href="withBase('/developer-examples/two-shapes.inkfont')" download>下载字体示例 <code>two-shapes.inkfont</code></a>
- <a :href="withBase('/developer-examples/two-shapes.inkdoc')" download>下载项目示例 <code>two-shapes.inkdoc</code></a>
- <a :href="withBase('/developer-examples/two-shapes-v1.inkfont')" download>下载统一字库 v1 示例 <code>two-shapes-v1.inkfont</code></a>

这份项目可用 0.1.200 的读写器打开并另存。两种字体样例使用相同的合成笔迹，用于比较清单与候选结构。

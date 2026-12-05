# 架构与源码导航

下面的入口以 **0.1.200** 为准，路径相对于 `src/inkstruct/`。定位问题时，先确定数据在哪一步出现变化。

| 阶段 | 实现入口 | 复核方式 |
| --- | --- | --- |
| 桌面导航、设置和工作区 | `application.py`、`app_shell.py`、`settings_dialog.py` | 在独立工作区复现，检查「当前文档」「新建文档默认」「应用偏好」各自生效的范围。 |
| 从样本到生成批次 | `capture_management.py`、`sample_library.py`、`generation_workflow.py` | 对应同一个书写者，确认哪些样本实际进入档案及输出批次。 |
| 字体导入、制包和格式转换 | `fonts/publication.py`、`fonts/library.py`、`fonts/core.py`、`fonts/exchange_codec.py` | 用候选轨迹、来源和字符覆盖核对。 |
| 从原文到可排内容 | `document/markdown.py`、`document/editing.py`、`document/source_map.py`、`math/` | 检查语义节点、源码位置和诊断。纯文本和 Markdown 处理同一原文时分别验证。 |
| 从字形与模板到页面 | `assets/resolver.py`、`document/flow_template.py`、`layout/blocks.py` | 使用同一出现身份、页面设置和候选数据检查换行、分页与选样。 |
| 预览、导出与下发 | `editor/continuous_preview.py`、`renderers/`、`plotter/` | 对比版面与下发路径，设备校正和机器范围在设备阶段验证。 |
| 项目保存与重开 | `document/package.py`、`document/package_validation.py` | 保存后检查成员和哈希，重开对比原文、素材、设置和冻结选择。 |
| 独立绘图 | `drawing/page.py`、`drawing/document.py` | 分别核查工程图层和实际参与书写的线条。 |

排版的可移植载体是 [`.inkdoc`](./inkdoc)，字体交换使用 [`.inkfont`](./inkfont)。独立绘图工程使用 `.inkdraw`。从命令行接入可由 `cli.py` 和 `document/cli.py` 追到相同的读取和排版链路。 [0.1.200 源码](https://github.com/lixiang1haoo-glitch/InkStruct-Public/tree/app-v0.1.200/src/inkstruct)

构建、资源锁定和回归入口见[构建、验证与贡献](./contributing)。

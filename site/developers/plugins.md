---
description: 使用 InkStruct 0.2.16 的声明式插件清单、写字机命令和插件库设置入口。
---

# 声明式插件

Windows 0.2.16 可以导入 `.inkplugin`，也可在插件库的 **在线插件** 页面下载和安装。开发时先用本地包核对使用入口，再提交到插件仓库。 [投稿与发布约定](https://github.com/lixiang1haoo-glitch/InkStruct-Plugins/blob/main/CONTRIBUTING.md)

| 文件或字段 | 用途 |
| --- | --- |
| `plugin.json` | 声明标识、版本、作者、宿主版本范围和界面 JSON 路径，可选 PNG 图标。 |
| `permissions` | 声明插件需要的宿主权限。可在插件详情中查看。 |
| `commands` 和 `views` | 将写字机面板命令与视图关联。参照[书写笔序预览](https://github.com/lixiang1haoo-glitch/InkStruct-Plugins/tree/main/plugins/org.inkstruct.stroke-preview)。 |
| `settings_view` | 引用 `views` 中一个 `context` 为 `plugin.settings` 的视图。可单独提供设置入口，`commands` 可为空列表。 |

「书写压力变换 1.1.0」使用 `settings_view` 引用 `plotter.pressure_mapping` 视图。InkStruct 在插件库显示 **设置**，并负责连接检查、点动和试写。可查看完整清单及界面声明。 [书写压力变换示例](https://github.com/lixiang1haoo-glitch/InkStruct-Plugins/tree/main/plugins/org.inkstruct.writing-pressure)

运行插件仓库的 `python tools/build_catalog.py` 生成包。通过 **插件库 → 已安装 → 导入插件…** 安装，启用后核对设置入口或写字机面板命令。打开 PR 前再运行 `python tools/build_catalog.py --check` 检查目录中的版本、大小和 SHA-256。

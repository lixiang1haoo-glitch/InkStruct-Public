# CLI 与快速开始

以下用 **0.1.200** 源码在 PowerShell 中操作。先用合成项目验证能读取、检查字形和生成 SVG，再换成自己的文件。

## 环境

```powershell
git clone --branch app-v0.1.200 --depth 1 https://github.com/lixiang1haoo-glitch/InkStruct-Public.git
cd InkStruct-Public
py -3.13 -m venv .venv
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -e .
```

从[开发者首页](./#最小交换示例)下载 `two-shapes.inkdoc` 和 `two-shapes.inkfont`，放到仓库根目录。若要打开 Qt 预览，先安装桌面依赖 `& $python -m pip install -e ".[desktop]"`。

## 检查缺字

```powershell
& $python -m inkstruct.cli document resources two-shapes.inkdoc
```

报告是 JSON。样例已嵌入需要的字形，`gaps` 为空。命令返回 0 后仍要检查 `gaps`。有缺口时加 `--capture-csv new-capture.csv` 可另存录制清单，目标文件须尚不存在。命令不会写回项目。

## 生成 SVG

```powershell
& $python -m inkstruct.cli document render two-shapes.inkdoc --output rendered --no-png
& $python -m inkstruct.cli document render two-shapes.inkdoc --output plotter-svg --no-png --plotter
```

两个目录都会生成 `page-001.svg`。普通导出附 `layout.json`，写字机导出附 `plotter.json`。再检查终端 JSON 的 `pages`、`exportable` 和 `diagnostics`。写字机 SVG 有自己的资源和路径要求。渲染正常结束返回 0，包读取或导出被阻止时返回 2。

## 其他常用入口

| 目标 | 命令 |
| --- | --- |
| 查看示例的页面预览 | `document preview two-shapes.inkdoc` |
| 检查 Markdown 结构和源码位置 | `document inspect notes.md` |
| 检查外部 Markdown 的字形覆盖 | `document resources notes.md`，可加 `--run` 和 `--symbols` |
| 渲染原始 Markdown | `document render notes.md --mode markdown --output rendered --no-png` |
| 查看模板的生成、检查和预检入口 | `document template --help` |

上表命令均接在 `& $python -m inkstruct.cli` 后。处理 `.inkdoc` 时由项目内容模式决定标记语义，并使用项目内嵌资源。渲染独立文字文件时用 `--mode` 选择纯文本或 Markdown。 [0.1.200 命令实现](https://github.com/lixiang1haoo-glitch/InkStruct-Public/blob/app-v0.1.200/src/inkstruct/document/cli.py)

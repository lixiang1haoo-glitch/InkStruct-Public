# 第三方许可与来源

仓库根目录的 MIT 文本适用于有权按 MIT 提供的项目源码及合成示例。下列第三方项目继续使用各自的许可。

## 字形结构数据

- Make Me a Hanzi 固定到 `bddc96d41bef78427ed0e034e9f7e31d71fd1b92`。`dictionary.txt` 来自 Unihan、CJKlib，按 LGPL-3.0-or-later 提供。保留 COPYING 和 LGPL，保留原始可编辑输入及生成器。 [固定版本 COPYING](https://raw.githubusercontent.com/skishore/makemeahanzi/bddc96d41bef78427ed0e034e9f7e31d71fd1b92/COPYING)
- `graphics.txt` 来自 Arphic PL KaitiM GB、Arphic PL UKai。保留原始 APL 和版权声明。分发派生字形数据时，按 APL 提供完整修改、变更说明和同等的复制及修改权限。 [Arphic 原文](https://raw.githubusercontent.com/skishore/makemeahanzi/bddc96d41bef78427ed0e034e9f7e31d71fd1b92/APL/english/ARPHICPL.TXT)
- `characters.sqlite3` 由本仓库构建步骤从上述源生成。它组合了笔画中线、部件关系与 Unihan 字表标签，保留二者的许可边界。0.1.68 的转换包括坐标归一化、部件图提取和地区标签，数据库元数据记录变更。本仓库提供转换源码和原始输入的精确锁。 [资源锁](packaging/public-resources.lock.json)

## 字表与公式参考

- 内置字表取自 Unicode Unihan 17.0.0 的 `kTGH`、`kGB1` 及变体关系。保留 Unicode License V3 及来源说明。 [仓库内许可](configs/character_sets/UNICODE-LICENSE.txt) · [上游数据](https://www.unicode.org/Public/17.0.0/ucd/)
- Latin Modern Math 1.959 由 Bogusław Jackowski、Piotr Strzelczyk 与 Piotr Pianowski 提供。完整 CTAN ZIP 保留 GUST Font License、清单、字体及文档，构建时原样下载。 [CTAN](https://ctan.org/pkg/lm-math)

## Windows 运行及构建依赖

依赖版本和 wheel 哈希见 [Windows 依赖锁](packaging/windows-x64-py313.lock)。保留 wheel 中的著作权、许可和随附组件说明。

Windows 包的源码对应关系、结构库再生成及验收范围见 [Windows 分发说明](docs/WINDOWS_DISTRIBUTION.md)。

- CPython 采用 PSF 许可及其历史和组件说明。 [Python 许可](https://docs.python.org/3/license.html)
- Qt、PySide6、Shiboken6 包含 LGPL/GPL 或商业许可条件。Windows 二进制随附许可和动态库替换说明，发行页提供对应源码。[Qt 许可](https://doc.qt.io/qt-6/licensing.html) · [对应源码清单](packaging/qt-windows-sources.json) · [替换说明](packaging/QT_SOURCES.md)
- Windows PDF 底图由系统的 Windows.Data.Pdf 渲染。PyWinRT 运行库和 API 绑定采用 MIT，随 wheel 元数据保留许可。[PyWinRT 4.1.0](https://github.com/pywinrt/pywinrt/releases/tag/v4.1.0) · [Windows PDF API](https://learn.microsoft.com/uwp/api/windows.data.pdf)
- MCP 的 PDF 文字提取使用 pypdf，采用 BSD-3-Clause，随 wheel 元数据保留许可。 [pypdf](https://pypi.org/project/pypdf/)
- MCP 的 Excel 读取使用 openpyxl（MIT）和 et-xmlfile（MIT），随 wheel 元数据保留许可。 [openpyxl](https://pypi.org/project/openpyxl/) · [et-xmlfile](https://pypi.org/project/et-xmlfile/)
- DeepSeek Harness 配置核对使用 PyYAML（MIT），随 wheel 元数据保留许可。 [PyYAML](https://pypi.org/project/PyYAML/)
- Windows 版 NumPy 使用系统安装的 Visual C++ x64 运行库。构建中的导入名调整使用 delvewheel，它是构建工具。[delvewheel](https://github.com/adang1345/delvewheel) · [Microsoft 运行库](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist)
- PyInstaller 的引导器适用其打包例外。该例外保留应用及运行依赖自身的条件。 [PyInstaller 许可](https://pyinstaller.org/en/stable/license.html)
- Windows 安装程序由 NSIS 3.13 构建，随安装载荷提供该版本的 COPYING。 [NSIS 下载](https://nsis.sourceforge.io/Download) · [编译器资源锁](packaging/nsis-win.lock.json)
- NumPy、Pillow、Matplotlib 及其捆绑的本机组件使用各自的许可。源代码和二进制分发分别保留适用的许可、版权和通知。Markdown 解析依赖 markdown-it-py 与 mdurl（MIT）。 [Markdown 适配器许可](licenses/markdown-it-py.txt)

## OpenInk Studio

The Windows extension worker embeds Wasmtime 51.0.0 under Apache-2.0 with the LLVM exception. Its license accompanies the binary in \`licenses/wasmtime\`. [Wasmtime source](https://github.com/bytecodealliance/wasmtime/tree/v51.0.0)

The Windows plotter controller incorporates OpenInk Studio 0.5.2 by EmberCollective, commit 85f70791e2529d90f1110815dd683d24e99bcea1. The upstream GPL-3.0 license is included at native/openink-control/LICENSE. The local adapter uses InkStruct device settings, paper registration, docking, progress files and its active serial connection.

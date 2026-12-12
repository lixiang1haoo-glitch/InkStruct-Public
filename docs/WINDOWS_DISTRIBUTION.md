# Windows 构建与分发

Windows 版提供安装程序、免安装 ZIP 和对应源码。应用源码、采集器代码、图标及项目贡献按仓库的 MIT 声明发布。第三方资源和依赖适用各自的许可。[发行页与 SHA-256](https://github.com/lixiang1haoo-glitch/InkStruct-Public/releases/latest) · [MIT 许可](../LICENSE) · [第三方声明](../THIRD_PARTY_NOTICES.md)

## 构建产物和验证

- 0.2.11 Windows 测试版支持奇偶页交替转向。安装包为 `InkStruct-0.2.11-Windows-x64-Installer.exe`，继续使用线上版「本子转向书写」。
- 0.2.10 Windows 测试版开放本页 180° 摆放接口。安装包为 `InkStruct-0.2.10-Windows-x64-Installer.exe`，免安装包为 `InkStruct-0.2.10-Windows-x64.zip`。「本子转向书写」从在线插件库单独获取。
- 0.2.9 Windows 测试版可导入「笔墨测量」插件，在绘图页生成可用于测量笔芯书写距离的分组横线。安装包为 `InkStruct-0.2.9-Windows-x64-Installer.exe`，免安装包为 `InkStruct-0.2.9-Windows-x64.zip`。
- 0.2.0 Windows 测试版安装包 `InkStruct-0.2.0-Windows-x64-Installer.exe` 和免安装包 `InkStruct-0.2.0-Windows-x64.zip` 用于验收 MCP 编辑当前打开的文档、页面预览和撤销。
- 0.1.214 为 Windows 正式版。免安装包 `InkStruct-0.1.214-Windows-x64.zip` 解压后运行 `InkStruct.exe`。安装程序 `InkStruct-0.1.214-Windows-x64-Installer.exe` 默认安装到当前用户的程序目录，补齐字体库中的参考字体。完成时可选桌面快捷方式和开始菜单，默认只勾选桌面。
- 更新后，写字机的所有 XY 移动共用「运动速度」。已有设备沿用保存的书写速度，新建设备默认 5000 mm/min。[写字机使用说明](USER_GUIDE.md#书写与限位提示)

0.2.9 安装器在写入前检查当前安装目录中的 InkStruct 和 MCP 进程。确认关闭后重新检查，用户可在应用内保存未保存文档。快捷方式在安装前选择，默认只有桌面。完成页面默认勾选「启动 InkStruct」。静默安装保留桌面快捷方式的默认值，遇到占用返回退出码 12。

免安装用户可在字体库导入 ZIP 内的「参考字体.inkfont」。已有字体和文档绑定仍可继续使用。

- 安装和免安装版本依赖 Microsoft Visual C++ x64 运行库 14.51 或更新版本。安装程序在运行库缺失或版本过低时提供微软下载入口。静默安装返回退出码 10。安装好运行库后重新运行安装程序。[微软官方下载](https://aka.ms/vc14/vc_redist.x64.exe)
- 发行页附构建提交、依赖哈希和回归记录。隔离安装验收会跳过开始菜单与卸载注册。安装器未签名。

## 字形结构库

`characters.sqlite3` 由锁定的 Make Me a Hanzi 字典与图形数据生成。仓库保留转换器和原始数据的精确下载地址、版本及 SHA-256。运行 `python -B packaging/prepare_public_resources.py` 可重建数据库并校验文件与逻辑内容。转换包括坐标归一化、部件图提取和字表标签，数据库元数据记录了修改方式及时间。 [转换器](../packaging/prepare_public_resources.py) · [结构库实现](../src/inkstruct/structures.py) · [资源锁](../packaging/public-resources.lock.json)

分发结构库时，应随包提供 Make Me a Hanzi 的原始 `COPYING`、`LGPL` 及 `APL` 文件，并提供精确原始输入、完整修改及转换器。图形派生数据继续遵守 Arphic Public License，字典派生数据继续遵守 LGPL-3.0-or-later，Unihan 字表保留 Unicode License V3。 [Make Me a Hanzi COPYING](https://raw.githubusercontent.com/skishore/makemeahanzi/bddc96d41bef78427ed0e034e9f7e31d71fd1b92/COPYING) · [Arphic Public License](https://raw.githubusercontent.com/skishore/makemeahanzi/bddc96d41bef78427ed0e034e9f7e31d71fd1b92/APL/english/ARPHICPL.TXT) · [Unicode License V3](../configs/character_sets/UNICODE-LICENSE.txt)

## Qt、PySide6 和 Shiboken

Windows 构建通过 PySide6 动态加载 Qt。对应版本为 6.9.2，构建资源脚本下载 Qt LGPLv3 和 GPLv3 全文，构建脚本随包附上原文。Qt 6.9.2 模块来源按随包文件划分如下。 [Qt 许可义务](https://www.qt.io/development/open-source-lgpl-obligations)

| 随包组件 | 对应上游源码 |
| --- | --- |
| PySide6 Python 扩展、Shiboken | [pyside-setup 6.9.2](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.9.2-src/) |
| Core、Gui、Network、OpenGL、Test、Widgets、Windows 平台与样式插件 | [qtbase 6.9.2](https://download.qt.io/archive/qt/6.9/6.9.2/submodules/qtbase-everywhere-src-6.9.2.tar.xz) |
| SerialPort | [qtserialport 6.9.2](https://download.qt.io/archive/qt/6.9/6.9.2/submodules/qtserialport-everywhere-src-6.9.2.tar.xz) |
| Qml、Quick | [qtdeclarative 6.9.2](https://download.qt.io/archive/qt/6.9/6.9.2/submodules/qtdeclarative-everywhere-src-6.9.2.tar.xz) |
| Svg、SvgWidgets | [qtsvg 6.9.2](https://download.qt.io/archive/qt/6.9/6.9.2/submodules/qtsvg-everywhere-src-6.9.2.tar.xz) |
| 额外图片格式插件、翻译文件 | [Qt 6.9.2 组件归档](https://download.qt.io/archive/qt/6.9/6.9.2/submodules/)中的 qtimageformats、qttranslations |

应用包的 `_internal/licenses/QT_SOURCES.md` 提供替换说明。发行页附有上表的源码归档，清单记录上游地址和 SHA-256。[替换说明](../packaging/QT_SOURCES.md) · [源码清单](../packaging/qt-windows-sources.json) · [Qt 6.9 第三方组件](https://doc.qt.io/archives/qt-6.9/licenses-used-in-qt.html)

## Windows 图像与运行库

Windows PDF 底图由系统的 Windows.Data.Pdf 渲染。JPEG 参考图片由 Pillow 读取。预览可使用受支持的 GPU，GPU 不可用时回退到 CPU。Windows 构建会排除 Qt PDF、Qt JPEG 插件和 Qt 的 Mesa 软件渲染器。

构建脚本将锁定的 NumPy wheel 中两个扩展的运行库导入名改为系统的 `msvcp140.dll`。ZIP 和安装程序都使用微软提供的系统运行库。[Windows PDF API](https://learn.microsoft.com/uwp/api/windows.data.pdf) · [构建依赖清单](../packaging/windows-x64-py313.lock)

0.1.68 的源码和历史验证记录可从原发行页查阅。[0.1.68 发行页](https://github.com/lixiang1haoo-glitch/InkStruct-Public/releases/tag/app-v0.1.68) · [历史构建记录](releases/0.1.68-windows.json)

构建 0.1.214 Windows 正式版时，按 `packaging/reference-symbols.lock.json` 将授权的 user_001 字体放到指定输入路径。构建校验 SHA-256，仅提取非汉字的笔迹和排版属性。安装时会原位更新已知的旧版参考字体。

Windows 构建使用 Rust 1.91.1（x86_64-pc-windows-gnu）编译 native/openink-control。Cargo.lock 锁定依赖，打包脚本从源码生成 DLL。运行安装版无需 Rust。

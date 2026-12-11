---
description: 下载并安装 InkStruct 0.2.16 Windows x64 正式版，打开字体库核对参考字体。
---

# 安装 Windows 版

当前正式版为 **InkStruct 0.2.16 Windows x64**。第一次使用，下载 Windows 安装程序即可。

## 1. 下载并运行安装程序

1. 打开 [InkStruct 0.2.16 正式发布页](https://github.com/lixiang1haoo-glitch/InkStruct-Public/releases/tag/app-v0.2.16)，在附件中下载 **InkStruct-0.2.16-Windows-x64-Installer.exe**。
2. 双击安装程序。若提示 InkStruct 或 MCP 仍在运行，先保存打开的文档，按提示关闭进程并重试。若提示缺少 **Microsoft Visual C++ x64 运行库**，先按[运行库安装步骤](./faq#runtime)处理。
3. 选择安装位置和快捷方式后开始安装。默认只勾选桌面快捷方式，也可勾选开始菜单快捷方式。
4. 完成页默认勾选 **启动 InkStruct**。点 **完成** 打开应用。

## 2. 打开应用并确认版本

窗口标题应显示 **0.2.16**。以后可以从桌面或开始菜单快捷方式打开。如果两项都没选，在安装目录双击 **InkStruct.exe**。旧快捷方式打开了其他版本时，从新版本所在的安装目录打开程序，再核对标题。

## 3. 打开字体库试写

在左侧点 **字体库**，选「参考字体」，打开 **预览**。参考字体随安装器加入字体库。预览应能看到汉字、英文字母、数字和标点的笔迹。若还找不到它，参见[参考字体的位置与应用方法](./faq#reference-font)。

[![0.1.200 字体库显示安装时附带的参考字体和试写效果](/screenshots/v0200/reference.png)](/screenshots/v0200/reference.png)

想先看看排版效果，可以直接用参考字体完成 [A4 物理笔记](./student-notes)。想制作自己的字体，从[采集](./capture)建立书写者和录制任务。

## 使用免安装 ZIP {#使用免安装-zip}

1. 从同一个发布页下载 **InkStruct-0.2.16-Windows-x64.zip**。将整个 ZIP 解压到一个文件夹，再在解压目录打开 **InkStruct.exe**。
2. 在 **字体库** 查找「参考字体」。如果列表没有它，点 **导入字体…**，从解压目录选择 **参考字体.inkfont**。
3. 选中导入的字体，等试写笔迹出现。后续采集、生成和排版的入口与安装版相同。

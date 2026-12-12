Unicode true
LoadLanguageFile "${NSISDIR}\Contrib\Language files\SimpChinese.nlf"
!include "LogicLib.nsh"
!include "nsDialogs.nsh"
!include "FileFunc.nsh"
!include "x64.nsh"

Name "InkStruct ${VERSION}"
OutFile "${INSTALLER}"
InstallDir "$LOCALAPPDATA\Programs\InkStruct"
RequestExecutionLevel user
SetCompressor /SOLID lzma
AllowSkipFiles off
Icon "${APP_ICON}"
UninstallIcon "${APP_ICON}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey /LANG=2052 "ProductName" "InkStruct"
VIAddVersionKey /LANG=2052 "FileDescription" "InkStruct Windows x64 安装程序"
VIAddVersionKey /LANG=2052 "FileVersion" "${VERSION}"
VIAddVersionKey /LANG=2052 "ProductVersion" "${VERSION}"

Page directory "" "" CheckInstallDirectory
Page custom ShortcutPage ShortcutFinish
Page instfiles
Page custom FinishPage LaunchOnFinish
UninstPage uninstConfirm
UninstPage instfiles

Var Isolated
Var DesktopCheck
Var MenuCheck
Var DesktopSelected
Var MenuSelected
Var LaunchCheck
Var DesktopDir
Var MenuDir
Var InstallSucceeded
Var ProcessState
Var ProcessMode

!macro RegisterProject Extension ProgId Description
  WriteRegStr HKCU "Software\Classes\${ProgId}" "" "${Description}"
  WriteRegStr HKCU "Software\Classes\${ProgId}\DefaultIcon" "" '"$INSTDIR\InkStruct.exe",0'
  WriteRegStr HKCU "Software\Classes\${ProgId}\shell\open\command" "" '"$INSTDIR\InkStruct.exe" "%1"'
  WriteRegStr HKCU "Software\Classes\${Extension}\OpenWithProgids" "${ProgId}" ""
  # Windows keeps explicit UserChoice selections. Also preserve another class default.
  ReadRegStr $0 HKCR "${Extension}" ""
  ${If} $0 == ""
    WriteRegStr HKCU "Software\Classes\${Extension}" "" "${ProgId}"
  ${EndIf}
!macroend

!macro UnregisterProject Extension ProgId
  ReadRegStr $0 HKCU "Software\Classes\${ProgId}\shell\open\command" ""
  ${If} $0 == '"$INSTDIR\InkStruct.exe" "%1"'
    ReadRegStr $0 HKCU "Software\Classes\${Extension}" ""
    ${If} $0 == "${ProgId}"
      DeleteRegValue HKCU "Software\Classes\${Extension}" ""
    ${EndIf}
    DeleteRegValue HKCU "Software\Classes\${Extension}\OpenWithProgids" "${ProgId}"
    DeleteRegKey /ifempty HKCU "Software\Classes\${Extension}\OpenWithProgids"
    DeleteRegKey /ifempty HKCU "Software\Classes\${Extension}"
    DeleteRegKey HKCU "Software\Classes\${ProgId}"
  ${EndIf}
!macroend

Function ShortcutPage
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 16u "请选择要添加的快捷方式，再点击「安装」。"
  Pop $0
  ${NSD_CreateCheckbox} 0 24u 100% 14u "添加桌面快捷方式"
  Pop $DesktopCheck
  ${NSD_SetState} $DesktopCheck $DesktopSelected
  ${NSD_CreateCheckbox} 0 46u 100% 14u "添加开始菜单快捷方式"
  Pop $MenuCheck
  ${NSD_SetState} $MenuCheck $MenuSelected
  GetDlgItem $0 $HWNDPARENT 1
  SendMessage $0 ${WM_SETTEXT} 0 "STR:安装(&I)"
  nsDialogs::Show
FunctionEnd

Function ShortcutFinish
  ${NSD_GetState} $DesktopCheck $DesktopSelected
  ${NSD_GetState} $MenuCheck $MenuSelected
FunctionEnd

Function FinishPage
  ${If} $InstallSucceeded != 1
    Abort
  ${EndIf}
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 16u "InkStruct ${VERSION} 安装完成。"
  Pop $0
  ${NSD_CreateCheckbox} 0 24u 100% 14u "启动 InkStruct"
  Pop $LaunchCheck
  ${NSD_Check} $LaunchCheck
  nsDialogs::Show
FunctionEnd

Function LaunchOnFinish
  ${NSD_GetState} $LaunchCheck $0
  ${If} $0 == ${BST_CHECKED}
    ClearErrors
    Exec '"$INSTDIR\InkStruct.exe"'
    ${If} ${Errors}
      MessageBox MB_OK|MB_ICONEXCLAMATION "InkStruct 已安装，但未能启动。请从安装目录打开 InkStruct.exe。"
    ${EndIf}
  ${EndIf}
FunctionEnd

Function InspectInstallProcesses
  InitPluginsDir
  ${IfNot} ${FileExists} "$PLUGINSDIR\inkstruct-install-processes.ps1"
    SetOutPath "$PLUGINSDIR"
    File /oname=inkstruct-install-processes.ps1 "${PROCESS_CHECK}"
  ${EndIf}
  # Do not run the compiler from the NSIS plug-in folder. It contains a
  # different, x86 System.dll with the same name as a .NET assembly.
  SetOutPath "$WINDIR"
  nsExec::Exec /TIMEOUT=25000 '"$WINDIR\Sysnative\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\inkstruct-install-processes.ps1" $ProcessMode "$INSTDIR\."'
  Pop $ProcessState
FunctionEnd

Function CheckInstallDirectory
  Call WaitForInstallProcesses
  ${If} $ProcessState != 0
    Abort
  ${EndIf}
FunctionEnd

Function WaitForInstallProcesses
check_again:
  StrCpy $ProcessMode "Check"
  Call InspectInstallProcesses
  ${If} $ProcessState == 0
    Return
  ${EndIf}
  IfSilent leave_check
  StrCpy $R0 "无法检查当前安装目录中的 InkStruct 进程。"
  ${If} $ProcessState >= 1
  ${AndIf} $ProcessState <= 7
    StrCpy $R0 ""
    IntOp $R1 $ProcessState & 1
    ${If} $R1 != 0
      StrCpy $R0 "$R0$\r$\n· InkStruct 应用"
    ${EndIf}
    IntOp $R1 $ProcessState & 2
    ${If} $R1 != 0
      StrCpy $R0 "$R0$\r$\n· InkStruct MCP 后台连接"
    ${EndIf}
    IntOp $R1 $ProcessState & 4
    ${If} $R1 != 0
      StrCpy $R0 "$R0$\r$\n· InkStruct 后台任务"
    ${EndIf}
    IntOp $R1 $ProcessState & 3
    ${If} $R1 != 0
      MessageBox MB_YESNO|MB_ICONQUESTION|MB_DEFBUTTON2 "安装需要等待以下程序退出。$R0$\r$\n$\r$\n请先结束正在进行的 AI 任务。是否关闭 InkStruct 应用和 MCP 连接，再继续安装？如有未保存文档，请在 InkStruct 中保存。" IDNO leave_check
      StrCpy $ProcessMode "Close"
      Call InspectInstallProcesses
      ${If} $ProcessState == 0
        Return
      ${EndIf}
    ${EndIf}
    StrCpy $R0 "InkStruct 的应用或后台任务仍在运行。请保存并关闭应用，等待任务结束。如果 AI 客户端自动重连，请先断开 InkStruct MCP，或退出该客户端。"
  ${EndIf}
  MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "$R0$\r$\n$\r$\n处理后点击「重试」。" IDRETRY check_again
leave_check:
FunctionEnd

!define VC_RUNTIME_KEY "Software\Microsoft\VisualStudio\14.0\VC\Runtimes\x64"
!define VC_RUNTIME_URL "https://aka.ms/vc14/vc_redist.x64.exe"

Function .onInit
  ${IfNot} ${RunningX64}
    MessageBox MB_ICONSTOP "InkStruct 需要 64 位 Windows。"
    Abort
  ${EndIf}
  SetShellVarContext current
  SetRegView 64
  StrCpy $DesktopSelected ${BST_CHECKED}
  StrCpy $MenuSelected ${BST_UNCHECKED}
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/ISOLATED" $1
  ${IfNot} ${Errors}
    StrCpy $Isolated 1
  ${EndIf}
  ReadRegDWORD $0 HKLM "${VC_RUNTIME_KEY}" "Installed"
  ReadRegDWORD $1 HKLM "${VC_RUNTIME_KEY}" "Major"
  ReadRegDWORD $2 HKLM "${VC_RUNTIME_KEY}" "Minor"
  ${If} $0 == 1
  ${AndIf} $1 == 14
  ${AndIf} $2 >= 51
  ${AndIf} ${FileExists} "$WINDIR\Sysnative\msvcp140.dll"
  ${AndIf} ${FileExists} "$WINDIR\Sysnative\vcruntime140.dll"
  ${AndIf} ${FileExists} "$WINDIR\Sysnative\vcruntime140_1.dll"
    Return
  ${EndIf}

  IfSilent missing_runtime
  MessageBox MB_ICONEXCLAMATION|MB_YESNO "InkStruct 需要 Microsoft Visual C++ x64 运行库（14.51 或更新版本）。是否打开微软官方下载？运行库安装完成后，请重新运行 InkStruct 安装程序。" IDNO missing_runtime
  ExecShell "open" "${VC_RUNTIME_URL}"
missing_runtime:
  SetErrorLevel 10
  Quit
FunctionEnd

Function un.onInit
  SetShellVarContext current
  SetRegView 64
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/ISOLATED" $1
  ${IfNot} ${Errors}
    StrCpy $Isolated 1
  ${EndIf}
FunctionEnd

Section "InkStruct"
  Call WaitForInstallProcesses
  ${If} $ProcessState != 0
    SetErrorLevel 12
    Abort "请关闭当前安装目录中的 InkStruct 及其后台连接后再安装。"
  ${EndIf}
  SetOutPath "$INSTDIR"
  File /r "${PAYLOAD}\*"
  StrCpy $0 "$LOCALAPPDATA\InkStruct\workspace\fonts"
  StrCpy $DesktopDir "$DESKTOP"
  StrCpy $MenuDir "$SMPROGRAMS"
  ${If} $Isolated == 1
    StrCpy $0 "$INSTDIR\..\isolated-workspace\fonts"
    StrCpy $DesktopDir "$INSTDIR\..\isolated-desktop"
    StrCpy $MenuDir "$INSTDIR\..\isolated-menu"
    CreateDirectory "$DesktopDir"
    CreateDirectory "$MenuDir"
  ${EndIf}
  ExecWait '"$INSTDIR\InkStruct.exe" --install-reference-font "$0"' $1
  ${If} ${Errors}
  ${OrIf} $1 != 0
    DetailPrint "参考字体安装失败。"
    SetErrorLevel 11
    Abort "参考字体安装失败。"
  ${EndIf}
  ${If} $DesktopSelected == ${BST_CHECKED}
    CreateShortCut "$DesktopDir\InkStruct.lnk" "$INSTDIR\InkStruct.exe"
  ${EndIf}
  ${If} $MenuSelected == ${BST_CHECKED}
    CreateShortCut "$MenuDir\InkStruct.lnk" "$INSTDIR\InkStruct.exe"
  ${EndIf}
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  ${If} $Isolated != 1
    !insertmacro RegisterProject ".inkdoc" "InkStruct.Document" "InkStruct 排版文档"
    !insertmacro RegisterProject ".inkdraw" "InkStruct.Drawing" "InkStruct 绘图"
    !insertmacro RegisterProject ".inkreview" "InkStruct.Review" "InkStruct 评价项目"
    !insertmacro RegisterProject ".inktable" "InkStruct.Table" "InkStruct 旧表格项目"
    System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InkStruct" "DisplayName" "InkStruct"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InkStruct" "DisplayVersion" "${VERSION}"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InkStruct" "InstallLocation" "$INSTDIR"
    WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InkStruct" "UninstallString" '"$INSTDIR\Uninstall.exe"'
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InkStruct" "NoModify" 1
    WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InkStruct" "NoRepair" 1
  ${EndIf}
  StrCpy $InstallSucceeded 1
SectionEnd

Section "Uninstall"
  !include "${REMOVE_FILES}"
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
  ${If} $Isolated != 1
    !insertmacro UnregisterProject ".inkdoc" "InkStruct.Document"
    !insertmacro UnregisterProject ".inkdraw" "InkStruct.Drawing"
    !insertmacro UnregisterProject ".inkreview" "InkStruct.Review"
    !insertmacro UnregisterProject ".inktable" "InkStruct.Table"
    System::Call 'shell32::SHChangeNotify(i 0x08000000, i 0, p 0, p 0)'
    Delete "$DESKTOP\InkStruct.lnk"
    Delete "$SMPROGRAMS\InkStruct.lnk"
    DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\InkStruct"
  ${EndIf}
SectionEnd

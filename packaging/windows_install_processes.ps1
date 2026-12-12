param(
    [Parameter(Mandatory)][ValidateSet('Check', 'Close')][string]$Mode,
    [Parameter(Mandatory)][string]$InstallDirectory
)

$ErrorActionPreference = 'Stop'

# The installer calls this only for the selected directory. Never close another
# copy of InkStruct or its client. Exit bits are app=1, MCP=2, manual close=4.
function Find-InkStructLocks {
    # CIM may be unavailable in a restricted desktop session. Local process
    # handles can confirm the executable path, but not the MCP command line.
    # Require manual closure for every match and fail closed on unreadable paths.
    foreach ($name in 'InkStruct', 'InkStructTool') {
        foreach ($process in [Diagnostics.Process]::GetProcessesByName($name)) {
            try {
                if ($process.HasExited) { continue }
                $path = $process.MainModule.FileName
                if (-not $path) { throw "Cannot identify process $($process.Id)" }
                if ([StringComparer]::OrdinalIgnoreCase.Equals(
                    $path, [IO.Path]::Combine($targetRoot, "$name.exe"))) {
                    [pscustomobject]@{ Id = $process.Id; Kind = 4; Path = $path }
                }
            } finally {
                $process.Dispose()
            }
        }
    }
}

function Find-InkStructProcesses {
    try {
        $instances = @(Get-CimInstance Win32_Process -OperationTimeoutSec 8 -Filter "Name = 'InkStruct.exe' OR Name = 'InkStructTool.exe'")
    } catch {
        Find-InkStructLocks
        return
    }
    $instances |
        ForEach-Object {
            if (-not $_.ExecutablePath) { throw "Cannot identify process $($_.ProcessId)" }
            if (-not [StringComparer]::OrdinalIgnoreCase.Equals(
                $_.ExecutablePath, [IO.Path]::Combine($targetRoot, $_.Name))) { return }
            $kind = if ($_.Name -eq 'InkStruct.exe') {
                1
            } elseif ($_.CommandLine -match '(?:\s|^)"?--inkstruct-mcp"?(?:\s|$)') {
                2
            } else {
                4
            }
            [pscustomobject]@{
                Id = $_.ProcessId
                Kind = $kind
                Path = $_.ExecutablePath
                Created = $_.CreationDate
            }
        }
}

function Initialize-WindowClose {
    # A process's generic MainWindowHandle may refer to an auxiliary window.
    # Only send WM_CLOSE to a visible, unowned InkStruct window.
    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
using System.Text;

public static class InkStructWindowClose {
    private delegate bool WindowVisitor(IntPtr hwnd, IntPtr state);
    [DllImport("user32.dll")]
    private static extern bool EnumWindows(WindowVisitor visitor, IntPtr state);
    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
    [DllImport("user32.dll")]
    private static extern bool IsWindowVisible(IntPtr hwnd);
    [DllImport("user32.dll")]
    private static extern bool IsWindowEnabled(IntPtr hwnd);
    [DllImport("user32.dll")]
    private static extern IntPtr GetWindow(IntPtr hwnd, uint relation);
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int GetWindowText(IntPtr hwnd, StringBuilder title, int limit);
    [DllImport("user32.dll")]
    private static extern bool PostMessage(IntPtr hwnd, uint message, IntPtr wParam, IntPtr lParam);

    public static void Request(uint expectedPid) {
        EnumWindows(delegate(IntPtr hwnd, IntPtr state) {
            uint pid;
            GetWindowThreadProcessId(hwnd, out pid);
            if (pid != expectedPid || !IsWindowVisible(hwnd) || !IsWindowEnabled(hwnd)
                || GetWindow(hwnd, 4) != IntPtr.Zero) {
                return true;
            }
            var title = new StringBuilder(256);
            GetWindowText(hwnd, title, title.Capacity);
            if (title.ToString().StartsWith("InkStruct ", StringComparison.Ordinal)
                && PostMessage(hwnd, 0x0010, IntPtr.Zero, IntPtr.Zero)) {
                return false;
            }
            return true;
        }, IntPtr.Zero);
    }
}
'@
}

try {
    $targetRoot = [IO.Path]::GetFullPath($InstallDirectory)
    $running = @(Find-InkStructProcesses)
    if ($Mode -eq 'Close') {
        if ($running.Kind -contains 1) { Initialize-WindowClose }
        foreach ($item in $running) {
            if ($item.Kind -eq 4) { continue }
            $process = Get-Process -Id $item.Id -ErrorAction SilentlyContinue
            if ($null -eq $process) { continue }
            try {
                if ($process.HasExited -or
                    -not [StringComparer]::OrdinalIgnoreCase.Equals($process.MainModule.FileName, $item.Path) -or
                    [Math]::Abs(($process.StartTime - $item.Created).TotalMilliseconds) -gt 10) {
                    continue
                }
                if ($item.Kind -eq 1) {
                    # Let the application ask the user to save or finish a job.
                    [InkStructWindowClose]::Request($item.Id)
                } else {
                    # The headless stdio server has no window or shutdown switch.
                    $process.Kill()
                }
            } catch [System.InvalidOperationException] {
                if (-not $process.HasExited) { throw }
            } finally {
                $process.Dispose()
            }
        }
        Start-Sleep -Milliseconds 500
        $running = @(Find-InkStructProcesses)
    }
    $state = 0
    foreach ($item in $running) {
        $state = $state -bor $item.Kind
    }
    exit $state
} catch {
    Write-Error -ErrorAction Continue $_
    exit 8
}

"""Read printed field captions with the installed Windows OCR language pack."""

import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

# Only the private PNG path crosses the process boundary, through an environment
# variable. No document content or filenames are interpolated in the program.
_PROGRAM = r"""$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]
$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]
$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]
$asTask=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {$_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'} | Select-Object -First 1
function AwaitResult($op,$type) {
    $task=$asTask.MakeGenericMethod($type).Invoke($null,@($op))
    $task.Wait()
    $task.Result
}
$file=AwaitResult ([Windows.Storage.StorageFile]::GetFileFromPathAsync($env:INKSTRUCT_OCR_IMAGE)) ([Windows.Storage.StorageFile])
$stream=AwaitResult ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream,Windows.Storage.Streams,ContentType=WindowsRuntime])
$decoder=AwaitResult ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
$bitmap=AwaitResult ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime])
$lang=[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | Where-Object LanguageTag -like 'zh*' | Select-Object -First 1
$engine=if ($lang) {[Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)} else {[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()}
$result=AwaitResult ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime])
$words=@(foreach($line in $result.Lines){ foreach($w in $line.Words){ $r=$w.BoundingRect; ,@($w.Text,$r.X,$r.Y,$r.Width,$r.Height) } })
ConvertTo-Json -InputObject $words -Compress"""


def printed_words(image):
    if sys.platform != "win32":
        return []
    try:
        with TemporaryDirectory(prefix="inkstruct-paper-") as directory:
            path = Path(directory) / "reference.png"
            image.save(path)
            exe = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
            result = subprocess.run(
                [str(exe), "-NoProfile", "-NonLogo", "-NonInteractive", "-Command", _PROGRAM],
                capture_output=True,
                timeout=15,
                creationflags=subprocess.CREATE_NO_WINDOW,
                env={**os.environ, "INKSTRUCT_OCR_IMAGE": str(path)},
            )
            if result.returncode == 0:
                return json.loads(result.stdout.decode("utf-8-sig"))
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return []

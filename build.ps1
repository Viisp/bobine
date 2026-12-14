# Fabrique l'exécutable (PyInstaller) puis l'installeur (Inno Setup) : installer\Output\Bobine-Setup-*.exe
# ffmpeg.exe (enregistrement vidéo) est copié depuis ce PC, rien n'est téléchargé, et livré avec l'app.
param([string]$Ffmpeg = "")

$ErrorActionPreference = "Stop"
$root = $PSScriptRoot
Set-Location $root
# caches de build (pip, PyInstaller, fichiers temporaires) sur le disque du dépôt (D chez Tom), pas sur C
$cache = Join-Path (Split-Path $root -Qualifier) "\Cache"
$env:PIP_CACHE_DIR = "$cache\pip"; $env:PYINSTALLER_CONFIG_DIR = "$cache\pyinstaller"
$env:TEMP = $env:TMP = "$cache\temp"
New-Item -ItemType Directory -Force $env:TEMP | Out-Null
$py = "$root\.venv\Scripts\python.exe"

if (-not $Ffmpeg) {
    $Ffmpeg = (Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages" -Recurse -Filter ffmpeg.exe -ErrorAction SilentlyContinue |
        Select-Object -First 1).FullName
}
if (-not $Ffmpeg -or -not (Test-Path $Ffmpeg)) { throw "ffmpeg.exe introuvable : passe son chemin avec -Ffmpeg" }
$iscc = @("$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe", "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
          "$env:ProgramFiles\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $iscc) { throw "Inno Setup 6 introuvable" }

& $py -m pip install -q pyinstaller
& $py assets\build_icon.py

& $py assets\build_sounds.py

if (Test-Path build) { Remove-Item build -Recurse -Force }
& $py -m PyInstaller --noconfirm --clean --windowed --name Bobine --icon "$root\assets\app.ico" `
    --add-data "$root\assets\app.ico;assets" --add-data "$root\assets\logo.png;assets" --add-data "${Ffmpeg};bin" --add-data "$root\assets\sounds;assets/sounds" --add-data "$root\assets\fonts;assets/fonts" --add-data "$root\assets\emoji;assets/emoji" --collect-all pyaudiowpatch `
    --collect-all faster_whisper --collect-all ctranslate2 --collect-all av --collect-all tokenizers --collect-all onnxruntime --collect-all huggingface_hub --hidden-import numpy --hidden-import PySide6.QtMultimedia `
    --distpath "$root\build\dist" --workpath "$root\build\work" --specpath "$root\build" main.py
if ($LASTEXITCODE) { throw "PyInstaller a échoué" }

& $iscc "$root\installer\Bobine.iss"
if ($LASTEXITCODE) { throw "Inno Setup a échoué" }
Get-ChildItem "$root\installer\Output\*.exe" | Select-Object Name, @{n = "Mo"; e = { [math]::Round($_.Length / 1MB) } }

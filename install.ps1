# Установка U.L.T.R.O.N. на Windows 10/11 (x64). Права администратора не нужны.
#
#   powershell -ExecutionPolicy Bypass -File install.ps1            # основное (~1,5 ГБ)
#   powershell -ExecutionPolicy Bypass -File install.ps1 -Full      # + живой голос Silero, жесты камерой, туннель для телефона
#   powershell -ExecutionPolicy Bypass -File install.ps1 -GpuWhisper  # + точная локальная модель речи для видеокарт NVIDIA (1,6 ГБ)
#
# Что делает: ставит uv → Python 3.12 в папку venv → пакеты → скачивает модели в папку models → ярлык на рабочем столе.
# Можно запускать повторно: уже скачанное не качается заново.
param([switch]$Full, [switch]$GpuWhisper, [switch]$SkipModels, [switch]$NoShortcut)

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$Root = $PSScriptRoot
Set-Location $Root

function Step($t) { Write-Host "`n==> $t" -ForegroundColor Cyan }
function Fetch($url, $out) {
    if ((Test-Path $out) -and (Get-Item $out).Length -gt 0) { Write-Host "   уже есть: $(Split-Path $out -Leaf)"; return }
    New-Item -ItemType Directory -Force (Split-Path $out) | Out-Null
    Write-Host "   качаю $(Split-Path $out -Leaf)…"
    & curl.exe -L --fail --retry 3 --retry-delay 3 -o "$out.part" $url
    if ($LASTEXITCODE -ne 0) { Remove-Item "$out.part" -ErrorAction SilentlyContinue; throw "Не скачалось: $url" }
    Move-Item -Force "$out.part" $out
}

if ([Environment]::OSVersion.Platform -ne 'Win32NT') { throw "U.L.T.R.O.N. работает только в Windows 10/11." }

# 1) uv — быстрый установщик Python и пакетов
Step "uv"
$uv = Join-Path $Root "tools\uv\uv.exe"
if (-not (Test-Path $uv)) {
    $zip = Join-Path $env:TEMP "uv-win.zip"
    Fetch "https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip" $zip
    Expand-Archive -Force $zip (Join-Path $Root "tools\uv")
    Remove-Item $zip
}
& $uv --version

# 2) Python 3.12 + пакеты
Step "Python 3.12 и пакеты (несколько минут)"
$py = Join-Path $Root "venv\Scripts\python.exe"
if (-not (Test-Path $py)) { & $uv venv --python 3.12 (Join-Path $Root "venv"); if ($LASTEXITCODE) { throw "uv venv failed" } }
& $uv pip install --python $py -r requirements.txt
if ($LASTEXITCODE) { throw "Не установились пакеты из requirements.txt" }
if ($Full) {
    & $uv pip install --python $py torch --index-url https://download.pytorch.org/whl/cpu
    if ($LASTEXITCODE) { throw "Не установился torch" }
    & $uv pip install --python $py -r requirements-extra.txt
    if ($LASTEXITCODE) { throw "Не установились пакеты из requirements-extra.txt" }
}

# 3) Модели (скачиваются с официальных страниц авторов)
if (-not $SkipModels) {
    $M = Join-Path $Root "models"
    Step "Слово-активатор «Альтрон» (Vosk, 45 МБ)"
    if (-not (Test-Path "$M\vosk-small-ru\am")) {
        $zip = "$M\vosk-small-ru.zip"
        Fetch "https://alphacephei.com/vosk/models/vosk-model-small-ru-0.22.zip" $zip
        Expand-Archive -Force $zip $M
        if (Test-Path "$M\vosk-small-ru") { Remove-Item -Recurse -Force "$M\vosk-small-ru" }
        Rename-Item "$M\vosk-model-small-ru-0.22" "vosk-small-ru"
        Remove-Item $zip
    } else { Write-Host "   уже есть" }

    Step "Распознавание речи на ПК (Whisper small, 480 МБ — запасное, если нет ключа Groq)"
    foreach ($f in "config.json", "model.bin", "tokenizer.json", "vocabulary.txt") {
        Fetch "https://huggingface.co/Systran/faster-whisper-small/resolve/main/$f" "$M\whisper-small\$f"
    }

    Step "Голос (Piper, 60 МБ)"
    foreach ($f in "ru_RU-denis-medium.onnx", "ru_RU-denis-medium.onnx.json") {
        Fetch "https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/denis/medium/$f" "$M\piper\$f"
    }

    if ($Full) {
        Step "Живой голос Silero (150 МБ)"
        try { Fetch "https://models.silero.ai/models/tts/ru/v5_6_ru.pt" "$M\silero\v5_6_ru.pt" }
        catch { Write-Warning "Silero не скачался ($_) — будет голос Piper. Повтори install.ps1 -Full позже." }
        Step "Жесты (MediaPipe, 8 МБ)"
        Fetch "https://storage.googleapis.com/mediapipe-models/hand_landmarker/hand_landmarker/float16/latest/hand_landmarker.task" "$M\mediapipe\hand_landmarker.task"
        Step "Туннель для телефона (cloudflared)"
        Fetch "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe" (Join-Path $Root "tools\cloudflared.exe")
    }
    if ($GpuWhisper) {
        Step "Точная модель речи для видеокарты (Whisper large-v3-turbo, 1,6 ГБ)"
        foreach ($f in "config.json", "model.bin", "preprocessor_config.json", "tokenizer.json", "vocabulary.json") {
            Fetch "https://huggingface.co/mobiuslabsgmbh/faster-whisper-large-v3-turbo/resolve/main/$f" "$M\whisper-turbo\$f"
        }
    }
}

# 4) Проверка: всё импортируется
Step "Проверка"
& $py -c "import fastapi, uvicorn, httpx, faster_whisper, vosk, webview, pystray, sounddevice, miniaudio, pedalboard, pymorphy3, anthropic, piper, sympy; print('OK: пакеты на месте')"
if ($LASTEXITCODE) { throw "Проверка пакетов не прошла" }

# 5) Ярлык на рабочем столе
if (-not $NoShortcut) {
    $lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) "U.L.T.R.O.N..lnk"
    $sh = New-Object -ComObject WScript.Shell
    $s = $sh.CreateShortcut($lnk)
    $s.TargetPath = Join-Path $Root "venv\Scripts\pythonw.exe"
    $s.Arguments = "altron-desktop\app.py --show"
    $s.WorkingDirectory = $Root
    $s.IconLocation = Join-Path $Root "assets\icon.ico"
    $s.Save()
    Write-Host "   ярлык: $lnk"
}

Write-Host "`nГотово. Запуск: start.bat или ярлык U.L.T.R.O.N. на рабочем столе." -ForegroundColor Green
Write-Host "Дальше: Настройки → «Модель ИИ» — вставь ключ Claude или бесплатный ключ Groq (console.groq.com/keys)."

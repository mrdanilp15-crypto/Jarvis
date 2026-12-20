# Trainings-Umgebung für das Selbsttraining von JARVIS (Sprachmodell-LoRA und Whisper) – getrennt vom JARVIS-Server,
# damit dessen Umgebung schlank bleibt. Braucht eine NVIDIA-Grafikkarte (z. B. RTX 4060) und ca. 5 GB Platz.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$jarvisHome = Join-Path $env:LOCALAPPDATA 'JARVIS'
$trainVenv = Join-Path $jarvisHome 'train-venv'
$serverPython = Join-Path $jarvisHome 'venv\Scripts\python.exe'

function Say([string]$text) { Write-Host "-> $text" -ForegroundColor Cyan }
function Fail([string]$text) {
    Write-Host "X $text" -ForegroundColor Red
    Read-Host 'Enter zum Schließen' | Out-Null
    exit 1
}

if (-not (Get-Command nvidia-smi -ErrorAction SilentlyContinue)) {
    Fail 'Keine NVIDIA-Grafikkarte bzw. kein NVIDIA-Treiber gefunden – das Selbsttraining braucht CUDA.'
}
if (-not (Test-Path $serverPython)) { Fail 'Bitte zuerst "JARVIS installieren.cmd" ausführen.' }
$basePython = (& $serverPython -c "import sys, os; print(os.path.join(sys.base_prefix, 'python.exe'))").Trim()
if (-not (Test-Path $basePython)) { Fail "Python nicht gefunden ($basePython)." }

if (-not (Test-Path (Join-Path $trainVenv 'Scripts\python.exe'))) {
    Say 'Lege die Trainings-Umgebung an …'
    & $basePython -m venv $trainVenv
    if ($LASTEXITCODE -ne 0) { Fail 'Die Trainings-Umgebung konnte nicht angelegt werden.' }
}
$py = Join-Path $trainVenv 'Scripts\python.exe'
Say 'Installiere PyTorch mit CUDA (einmalig, ca. 3 GB, je nach Leitung 5–20 Minuten) …'
& $py -m pip install --disable-pip-version-check --quiet --upgrade pip | Out-Host
& $py -m pip install --disable-pip-version-check torch --index-url https://download.pytorch.org/whl/cu124 | Out-Host
if ($LASTEXITCODE -ne 0) { Fail 'PyTorch konnte nicht installiert werden (Internetverbindung?).' }
Say 'Installiere die Trainingsbausteine (Transformers, PEFT, Whisper) …'
& $py -m pip install --disable-pip-version-check transformers peft datasets accelerate bitsandbytes soundfile `
    ctranslate2 faster-whisper | Out-Host
if ($LASTEXITCODE -ne 0) { Fail 'Die Trainingsbausteine konnten nicht installiert werden.' }
& $py -c "import torch; assert torch.cuda.is_available(), 'CUDA nicht verfügbar'; print('Grafikkarte:', torch.cuda.get_device_name(0))"
if ($LASTEXITCODE -ne 0) { Fail 'PyTorch sieht die Grafikkarte nicht – NVIDIA-Treiber aktualisieren und erneut starten.' }
Say 'Fertig. JARVIS trainiert sich jetzt nachts selbst, sobald genug gesammelt ist – oder sagen Sie „Jarvis, trainiere dich“.'
Read-Host 'Enter zum Schließen' | Out-Null

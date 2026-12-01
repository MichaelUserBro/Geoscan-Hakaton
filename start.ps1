#Requires -Version 5.1

param(
    [ValidateSet('Backend', 'Frontend')]
    [string]$Server
)

$ErrorActionPreference = 'Stop'

$pythonPath = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
$frontendDirectory = Join-Path $PSScriptRoot 'frontend'

# The launcher starts this same file in each server window.
if ($Server) {
    $Host.UI.RawUI.WindowTitle = "GeoRaster - $Server"
    if ($Server -eq 'Backend') {
        Set-Location -LiteralPath $PSScriptRoot
        & $pythonPath -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
    } else {
        Set-Location -LiteralPath $frontendDirectory
        & npm.cmd --offline --no-update-notifier run dev -- --host 127.0.0.1 --port 5173 --strictPort
    }
    if ($LASTEXITCODE -ne 0) {
        Write-Host "GeoRaster $Server завершился с кодом $LASTEXITCODE." -ForegroundColor Red
    }
    return
}

function Assert-LoopbackPortAvailable {
    param([int]$Port)

    $activeListeners = [Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    if ($activeListeners.Port -contains $Port) {
        throw "Порт $Port уже занят. Закройте использующий его сервер перед запуском."
    }

    $listener = [Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback, $Port)
    $listener.ExclusiveAddressUse = $true
    try {
        $listener.Start()
    } catch {
        throw "Порт 127.0.0.1:$Port занят или недоступен. Освободите его перед запуском. $($_.Exception.Message)"
    } finally {
        $listener.Stop()
    }
}

function Start-ServerWindow {
    param([string]$Name)

    $arguments = '-NoLogo', '-NoProfile', '-NoExit', '-File', ('"{0}"' -f $PSCommandPath), '-Server', $Name
    Start-Process -FilePath $windowsPowerShell -WorkingDirectory $PSScriptRoot -WindowStyle Normal -PassThru -ArgumentList $arguments
}

function Wait-ForEndpoint {
    param(
        [uri]$Uri,
        [Diagnostics.Process]$Window,
        [string]$Name,
        [switch]$ApiHealth
    )

    $timer = [Diagnostics.Stopwatch]::StartNew()
    do {
        if ($Window.HasExited) {
            throw "Окно GeoRaster $Name закрылось до готовности $Uri."
        }

        try {
            $response = $httpClient.GetAsync($Uri).GetAwaiter().GetResult()
            try {
                if ($response.StatusCode -eq [Net.HttpStatusCode]::OK) {
                    if (-not $ApiHealth) { return }
                    $body = $response.Content.ReadAsStringAsync().GetAwaiter().GetResult()
                    $health = ConvertFrom-Json -InputObject $body
                    if ($health.status -eq 'ok' -and $health.api_version -eq 1) { return }
                }
            } finally {
                $response.Dispose()
            }
        } catch {
            # Requests can fail while the server is still starting.
        }

        Start-Sleep -Milliseconds 250
    } while ($timer.Elapsed.TotalSeconds -lt 60)

    throw "GeoRaster $Name не ответил ожидаемым результатом на $Uri за 60 секунд. Проверьте логи в окне сервера."
}

$windowsPowerShell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
$appUrl = 'http://127.0.0.1:5173/'
$httpClient = $null
$backendWindow = $null
$startupLock = [Threading.Mutex]::new($false, 'Local\GeoRaster.Start.8000.5173')
$hasStartupLock = $false

try {
    try {
        $hasStartupLock = $startupLock.WaitOne(0)
    } catch [Threading.AbandonedMutexException] {
        $hasStartupLock = $true
    }
    if (-not $hasStartupLock) {
        throw 'GeoRaster уже запускается в другом окне.'
    }

    Assert-LoopbackPortAvailable -Port 8000
    Assert-LoopbackPortAvailable -Port 5173

    if (-not (Test-Path -LiteralPath $pythonPath -PathType Leaf)) {
        throw 'Python не найден в .venv\Scripts\python.exe. Подготовьте .venv по README.md.'
    }
    & $pythonPath -c "import struct, sys; assert sys.version_info[:2] == (3, 12) and struct.calcsize('P') == 8, 'GeoRaster requires Python 3.12 x64'; import fastapi, numpy, rasterio, rio_tiler, uvicorn"
    if ($LASTEXITCODE -ne 0) {
        throw 'Не удалось запустить Python 3.12 x64 или импортировать пакеты backend из .venv. Проверьте базовый Python и окружение по README.md.'
    }

    $node = Get-Command node.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $npm = Get-Command npm.cmd -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $node -or -not $npm) {
        throw 'В PATH требуются node.exe и npm.cmd. Подготовьте Node.js по README.md.'
    }
    $nodeVersion = & $node.Source -p 'process.versions.node'
    if ($LASTEXITCODE -ne 0 -or $nodeVersion -notmatch '^22\.(\d+)\.\d+$' -or [int]$Matches[1] -lt 17) {
        throw "GeoRaster требует Node.js 22.x начиная с 22.17.0. Обнаружено: $nodeVersion."
    }

    if (-not (Test-Path -LiteralPath (Join-Path $frontendDirectory 'node_modules\.bin\vite.cmd') -PathType Leaf)) {
        throw 'Локальный Vite не найден. Подготовьте зависимости frontend по README.md.'
    }
    Push-Location -LiteralPath $frontendDirectory
    try {
        & $npm.Source ls --offline --no-update-notifier --depth=0 | Out-Null
        if ($LASTEXITCODE -ne 0) {
            throw 'Зависимости frontend отсутствуют или не соответствуют package.json. Подготовьте их по README.md.'
        }
    } finally {
        Pop-Location
    }

    Add-Type -AssemblyName System.Net.Http
    $handler = [Net.Http.HttpClientHandler]::new()
    $handler.UseProxy = $false
    $handler.AllowAutoRedirect = $false
    $httpClient = [Net.Http.HttpClient]::new($handler)
    $httpClient.Timeout = [TimeSpan]::FromSeconds(2)

    Write-Host 'Запуск FastAPI на 127.0.0.1:8000…'
    $backendWindow = Start-ServerWindow -Name 'Backend'
    Wait-ForEndpoint -Uri 'http://127.0.0.1:8000/api/health' -Window $backendWindow -Name 'Backend' -ApiHealth

    Write-Host 'Запуск Vite на 127.0.0.1:5173…'
    $frontendWindow = Start-ServerWindow -Name 'Frontend'
    Wait-ForEndpoint -Uri $appUrl -Window $frontendWindow -Name 'Frontend'
    Wait-ForEndpoint -Uri "${appUrl}api/health" -Window $frontendWindow -Name 'Frontend' -ApiHealth

    Write-Host "GeoRaster готов. Открываю $appUrl"
    Start-Process -FilePath $appUrl
} catch {
    Write-Error -Message $_.Exception.Message -ErrorAction Continue
    if ($backendWindow) {
        Write-Host 'Логи доступны в открытых окнах GeoRaster. Перед повторным запуском закройте эти окна.'
    }
    exit 1
} finally {
    if ($httpClient) { $httpClient.Dispose() }
    if ($hasStartupLock) { $startupLock.ReleaseMutex() }
    $startupLock.Dispose()
}

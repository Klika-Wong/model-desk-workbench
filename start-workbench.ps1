param([switch]$PrepareOnly, [switch]$Gateway)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$config = Get-Content -LiteralPath '.agents/workbench.json' -Raw -Encoding UTF8 | ConvertFrom-Json
$python = Join-Path $PSScriptRoot $config.python
$frontend = Join-Path $PSScriptRoot $config.ui

function Invoke-Checked($program, [string[]]$arguments) {
    & $program @arguments
    if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE): $program" }
}

function Find-Python312 {
    $ErrorActionPreference = 'Continue'
    $candidates = @()
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) { $candidates += (& $py.Source -3.12 -c 'import sys; print(sys.executable)' 2>$null) }
    $uv = Get-Command uv.exe -ErrorAction SilentlyContinue
    if (!$uv) { $uv = Get-Item "$env:USERPROFILE\.local\bin\uv.exe" -ErrorAction SilentlyContinue }
    if ($uv) {
        $uvPath = if ($uv.Source) { $uv.Source } else { $uv.FullName }
        $candidates += (& $uvPath python find --system --no-python-downloads 3.12 2>$null)
    }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source -notlike '*\WindowsApps\python.exe') { $candidates += $cmd.Source }
    foreach ($key in 'HKCU:\Software\Python\PythonCore\3.12\InstallPath','HKLM:\Software\Python\PythonCore\3.12\InstallPath') {
        if (Test-Path $key) { $candidates += Join-Path (Get-Item $key).GetValue('') 'python.exe' }
    }
    $candidates += "$env:LOCALAPPDATA\Programs\Python\Python312\python.exe","$env:ProgramFiles\Python312\python.exe"
    foreach ($exe in $candidates) {
        if ($exe -and (Test-Path -LiteralPath $exe -PathType Leaf)) {
            & $exe -c 'import sys; sys.exit(sys.version_info[:2] != (3,12))'
            if ($LASTEXITCODE -eq 0) { return $exe }
        }
    }
    throw 'Install 64-bit Python 3.12 from https://www.python.org/downloads/windows/ and start again.'
}

function Test-Runtime {
    $ErrorActionPreference = 'Continue'
    if (!(Test-Path -LiteralPath $python)) { return $false }
    & $python -c 'import sys, mcp, win32api; from PySide6.QtWebEngineWidgets import QWebEngineView; sys.exit(sys.version_info[:2] != (3,12))' 2>$null
    return $LASTEXITCODE -eq 0
}

try {
    if (!(Test-Runtime)) {
        Write-Host 'Preparing Python environment...'
        $base = Find-Python312
        Invoke-Checked $base @('-m','venv','.runtime/venv')
        Invoke-Checked $python @('-m','pip','install','-r','.runtime/requirements.lock')
        if (!(Test-Runtime)) { throw 'The Python environment is incomplete.' }
    }
    if ($Gateway) {
        Invoke-Checked $python @('launch.py','--gateway')
        exit 0
    }
    if (!(Test-Path -LiteralPath (Join-Path $frontend 'dist/index.html'))) {
        Write-Host 'Preparing desktop interface...'
        $nodeCmd = Get-Command node.exe -ErrorAction SilentlyContinue
        $dirs = @()
        if ($nodeCmd) { $dirs += Split-Path $nodeCmd.Source }
        foreach ($reg in 'HKCU:\SOFTWARE\Node.js','HKLM:\SOFTWARE\Node.js') {
            if (Test-Path $reg) { $dirs += (Get-ItemProperty $reg).InstallPath }
        }
        $dirs += "$env:ProgramFiles\nodejs","$env:LOCALAPPDATA\Programs\nodejs"
        $found = $false
        foreach ($dir in $dirs) {
            if (!$dir) { continue }
            $node = Join-Path $dir 'node.exe'
            $npm = Join-Path $dir 'npm.cmd'
            if ((Test-Path -LiteralPath $node) -and (Test-Path -LiteralPath $npm)) {
                & $node -e 'process.exit(parseInt(process.versions.node) >= 22 ? 0 : 1)'
                if ($LASTEXITCODE -eq 0) { $found = $true; break }
            }
        }
        if (!$found) { throw 'Install Node.js 22 or later from https://nodejs.org/ and start again.' }
        $env:PATH = "$dir;$env:PATH"
        Push-Location -LiteralPath $frontend
        try {
            Invoke-Checked $npm @('ci','--include=dev','--no-audit','--no-fund')
            Invoke-Checked $npm @('run','build')
        } finally { Pop-Location }
    }
    if (!$PrepareOnly) {
        $pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
        Start-Process -FilePath $pythonw -ArgumentList '"launch.py"' -WorkingDirectory $PSScriptRoot
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
}

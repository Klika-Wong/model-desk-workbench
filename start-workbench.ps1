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

function Get-Sha256($file) {
    $sha = [Security.Cryptography.SHA256]::Create()
    $stream = [IO.File]::OpenRead($file)
    try { return [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '').ToLowerInvariant() }
    finally { $stream.Dispose(); $sha.Dispose() }
}

function Test-PortableRuntime($exe) {
    if (!(Test-Path -LiteralPath $exe -PathType Leaf)) { return $false }
    try {
        & $exe -I -c 'import sys, struct, ssl, venv, ensurepip, sqlite3; sys.exit(sys.version_info[:2] != (3,12) or sys.maxsize <= 2**32)' 2>$null
        return $LASTEXITCODE -eq 0
    } catch {
        return $false
    }
}

function Get-PortablePython {
    $ErrorActionPreference = 'Stop'
    $runtime = Join-Path $PSScriptRoot '.runtime'
    $target = Join-Path $runtime 'python-3.12.16-x64'
    $exe = Join-Path $target 'python.exe'
    if (Test-PortableRuntime $exe) { return $exe }
    $tar = Join-Path $env:SystemRoot 'System32/tar.exe'
    if (!(Test-Path -LiteralPath $tar)) {
        throw 'Install 64-bit Python 3.12 from https://www.python.org/downloads/windows/ and start again.'
    }
    Write-Host 'Downloading portable Python 3.12 for this workbench...'
    $staging = Join-Path $runtime ('python-download-' + [Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($staging)
    try {
        $archive = Join-Path $staging 'python.tar.gz'
        $uri = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261201/cpython-3.12.16%2B20261201-x86_64-pc-windows-msvc-install_only.tar.gz'
        $downloader = New-Object Net.WebClient
        try { $downloader.DownloadFile($uri, $archive) } finally { $downloader.Dispose() }
        if ((Get-Sha256 $archive) -ne '67d952ecde2c1e0b8d1ccc2912944e44399a7b6d67e5d23184d63c8ae6e8f4fa') {
            throw 'Portable Python download failed its SHA-256 check. Start again to retry.'
        }
        Invoke-Checked $tar @('-xf', $archive, '-C', $staging) | Out-Host
        $unpacked = Join-Path $staging 'python'
        if (!(Test-PortableRuntime (Join-Path $unpacked 'python.exe'))) {
            throw 'Downloaded Python runtime is incomplete or incompatible. Start again to retry.'
        }
        if (Test-Path -LiteralPath $target) {
            if ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($target)) -ne [IO.Path]::GetFullPath($runtime) -or
                ((Get-Item -LiteralPath $target).Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                throw 'Portable Python target must be a directory inside this runtime.'
            }
            $previous = Join-Path $runtime ('python-incomplete-' + [Guid]::NewGuid().ToString('N'))
            [IO.Directory]::Move($target, $previous)
        }
        [IO.Directory]::Move($unpacked, $target)
        return $exe
    } finally {
        $resolved = [IO.Path]::GetFullPath($staging)
        if ([IO.Path]::GetDirectoryName($resolved) -eq $runtime -and [IO.Path]::GetFileName($resolved) -match '^python-download-[a-f0-9]{32}$') {
            [IO.Directory]::Delete($resolved, $true)
        }
    }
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
            & $exe -c 'import struct, sys; sys.exit(sys.version_info[:2] != (3,12) or struct.calcsize(''P'') != 8)'
            if ($LASTEXITCODE -eq 0) { return $exe }
        }
    }
    return Get-PortablePython
}

function Test-Runtime {
    $ErrorActionPreference = 'Continue'
    if (!(Test-Path -LiteralPath $python)) { return $false }
    & $python -c 'import struct, sys, mcp, win32api; from PySide6.QtWebEngineWidgets import QWebEngineView; sys.exit(sys.version_info[:2] != (3,12) or struct.calcsize(''P'') != 8)' 2>$null
    return $LASTEXITCODE -eq 0
}

function Test-Frontend {
    $dist = Join-Path $frontend 'dist'
    if (!(Test-Path -LiteralPath (Join-Path $dist 'index.html') -PathType Leaf)) { return $false }
    try {
        $manifest = Get-Content -LiteralPath (Join-Path $dist '.vite/manifest.json') -Raw | ConvertFrom-Json
        if (!$manifest.'index.html'.isEntry) { return $false }
        foreach ($record in $manifest.PSObject.Properties.Value) {
            foreach ($asset in @($record.file) + @($record.css) + @($record.assets)) {
                if ($asset -and !(Test-Path -LiteralPath (Join-Path $dist $asset) -PathType Leaf)) { return $false }
            }
        }
        return $true
    } catch { return $false }
}

try {
    $lockPath = Join-Path $PSScriptRoot '.runtime/prepare.lock'
    try { $prepareLock = [IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None') }
    catch [IO.IOException] { throw 'Another launch is preparing this workbench, or the directory is read-only. Retry after setup finishes in a writable folder.' }
    $runtimeRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '.runtime'))
    Get-ChildItem -LiteralPath $runtimeRoot -Directory | Where-Object {
        $_.Name -match '^python-download-[a-f0-9]{32}$' -and
        !($_.Attributes -band [IO.FileAttributes]::ReparsePoint)
    } | ForEach-Object {
        if ([IO.Path]::GetDirectoryName($_.FullName) -eq $runtimeRoot) {
            Remove-Item -LiteralPath $_.FullName -Recurse -Force
        }
    }
    $stamp = Join-Path $PSScriptRoot '.runtime/venv/requirements.sha256'
    $lockHash = Get-Sha256 (Join-Path $PSScriptRoot '.runtime/requirements.lock')
    $repairDependencies = $false
    if (!(Test-Runtime)) {
        $repairDependencies = Test-Path -LiteralPath $python -PathType Leaf
        Write-Host 'Preparing Python environment...'
        $base = Find-Python312
        Invoke-Checked $base @('-m','venv','.runtime/venv')
        if (Test-Path -LiteralPath $stamp) { Remove-Item -LiteralPath $stamp }
    }
    if (!(Test-Path -LiteralPath $stamp) -or (Get-Content -LiteralPath $stamp -Raw).Trim() -ne $lockHash) {
        $installArguments = @('-m','pip','install','--disable-pip-version-check','-r','.runtime/requirements.lock')
        if ($repairDependencies) { $installArguments += '--force-reinstall' }
        Invoke-Checked $python $installArguments
        if (!(Test-Runtime)) { throw 'The Python environment is incomplete.' }
        Set-Content -LiteralPath $stamp -Value $lockHash -Encoding ascii
    }
    if (!$Gateway -and !(Test-Frontend)) {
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
        if (!(Test-Frontend)) { throw 'Desktop build is incomplete. Extract the full GitHub ZIP and retry.' }
    }
    $prepareLock.Dispose()
    if ($Gateway) {
        Invoke-Checked $python @('launch.py','--gateway')
    } elseif (!$PrepareOnly) {
        $pythonw = Join-Path (Split-Path $python) 'pythonw.exe'
        Start-Process -FilePath $pythonw -ArgumentList '"launch.py"' -WorkingDirectory $PSScriptRoot
    }
} catch {
    [Console]::Error.WriteLine($_.Exception.Message)
    exit 1
} finally {
    if ($prepareLock) { $prepareLock.Dispose() }
}

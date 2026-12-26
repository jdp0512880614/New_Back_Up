# Installs hive into .venv here and, if you have none set, saves your Claude API key
# as a Windows user environment variable (stored unencrypted in your user profile).
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

$python = if (Get-Command py -ErrorAction SilentlyContinue) { "py" } else { "python" }
& $python -c "import sys; sys.exit(sys.version_info < (3, 10))"
if ($LASTEXITCODE) { throw "Python 3.10 or newer is needed: winget install Python.Python.3.13" }

if (-not (Test-Path .venv)) { & $python -m venv .venv }
& .\.venv\Scripts\python.exe -m pip install --quiet --disable-pip-version-check -e .
if ($LASTEXITCODE) { throw "The install failed." }

if (-not $env:ANTHROPIC_API_KEY) {
    $secure = Read-Host "Claude API key (from https://platform.claude.com)" -AsSecureString
    $key = [Net.NetworkCredential]::new("", $secure).Password
    if ($key) {
        [Environment]::SetEnvironmentVariable("ANTHROPIC_API_KEY", $key, "User")
        $env:ANTHROPIC_API_KEY = $key
    }
}

Write-Host 'Ready. Try: .\hive.cmd "a todo app with a web page"'

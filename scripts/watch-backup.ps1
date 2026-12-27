param([string]$Destination, [string]$KeyFile)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
Push-Location -LiteralPath $root
try {
    $options = @()
    if ($Destination -or $KeyFile) {
        if (!$Destination -or !$KeyFile) { throw 'Specify both destination and key' }
        $options = @('--drive', $Destination, '--key', $KeyFile)
        if ((Get-Date).DayOfWeek -eq 'Sunday') { $options += '--rehearse' }
    }
    & (Join-Path $root 'venv_audit\Scripts\python.exe') -m scripts.recovery @options
    if ($LASTEXITCODE -ne 0) { throw 'Recovery check failed' }
} catch {
    $shell = New-Object -ComObject WScript.Shell
    [void]$shell.Popup('Backup verification or encrypted export failed. Check the latest daily status log and available disk space.', 300, 'RAG backup warning', 48)
    throw
} finally {
    Pop-Location
}

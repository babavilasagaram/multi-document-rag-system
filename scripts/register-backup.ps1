$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$name = 'RAG-Verified-Database-Backups'
$python = Join-Path $root 'venv_audit\Scripts\python.exe'
$script = Join-Path $root 'backups\backup.py'
if (!(Test-Path -LiteralPath $python)) { throw 'Install the backup environment first' }
if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) { throw 'Task already exists' }
[void][IO.Directory]::CreateDirectory((Split-Path -Parent $script))
$source = Join-Path $PSScriptRoot 'backup.py'
if (!(Test-Path -LiteralPath $script)) { [IO.File]::Copy($source, $script, $false) }
if ((Get-FileHash $script).Hash -ne (Get-FileHash $source).Hash) { throw 'Review the installed backup script before updating' }
$action = New-ScheduledTaskAction -Execute $python -Argument ('-I "' + $script + '"') -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -Daily -At '09:00'
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive -RunLevel Limited
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -ExecutionTimeLimit (New-TimeSpan -Hours 3) -RestartCount 2 -RestartInterval (New-TimeSpan -Minutes 30)
Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Principal $principal -Settings $settings

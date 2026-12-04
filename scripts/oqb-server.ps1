# OQB2 server supervisor and operator console.
#
# The scheduled task "OQB2 Server" runs this script with -Command Serve at
# startup, including when nobody is signed in. That process has no window.
# Double-click oqb.bat (-Command Console) for status, logs, health, and
# start/stop/restart.
#
# Stop and restart drop the live site. Do not run them from an agent session.

param(
    [ValidateSet('Console', 'Serve', 'Install', 'Uninstall', 'Start', 'Stop', 'Restart', 'Status', 'Health', 'Logs')]
    [string]$Command = 'Console',
    [ValidateSet('', 'S4U', 'Password')]
    [string]$Logon = '',
    [switch]$Pause
)

$ErrorActionPreference = 'Stop'

$script:TaskName = 'OQB2 Server'
$script:Repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
$script:Port = 5000
$script:HealthUrl = 'http://127.0.0.1:5000/login'
$script:LogDir = $null
$script:LogFile = $null
$script:PidFile = $null
$script:RunnerCmd = $null
$script:LogBytes = 10MB

function Test-IsAdmin {
    $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
    $principal = New-Object Security.Principal.WindowsPrincipal($identity)
    return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Get-EnvValue([string]$Key) {
    $envFile = Join-Path $script:Repo '.env'
    if (-not (Test-Path -LiteralPath $envFile)) { return $null }
    foreach ($line in [IO.File]::ReadAllLines($envFile)) {
        $trimmed = $line.Trim()
        if ($trimmed.Length -eq 0 -or $trimmed.StartsWith('#')) { continue }
        $eq = $trimmed.IndexOf('=')
        if ($eq -lt 1) { continue }
        $name = $trimmed.Substring(0, $eq).Trim()
        if ($name -ne $Key) { continue }
        $value = $trimmed.Substring($eq + 1).Trim()
        if ($value.Length -ge 2) {
            $open = $value.Substring(0, 1)
            $close = $value.Substring($value.Length - 1, 1)
            if (($open -eq '"' -and $close -eq '"') -or ($open -eq "'" -and $close -eq "'")) {
                $value = $value.Substring(1, $value.Length - 2)
            }
        }
        return $value
    }
    return $null
}

function Initialize-OqbPaths {
    if ($script:LogDir) { return }
    $storage = Get-EnvValue 'STORAGE_PATH'
    if (-not $storage) { $storage = 'D:\oqb_data\Storage' }
    $storage = $storage.Replace('/', '\')
    if (-not [IO.Path]::IsPathRooted($storage)) {
        $storage = Join-Path $script:Repo $storage
    }
    $script:LogDir = Join-Path (Join-Path $storage 'System') 'logs'
    $script:LogFile = Join-Path $script:LogDir 'oqb-server.log'
    $script:PidFile = Join-Path $script:LogDir 'oqb-server.pid'
    $script:RunnerCmd = Join-Path $script:LogDir 'oqb-server-run.cmd'
    New-Item -ItemType Directory -Force -Path $script:LogDir | Out-Null
}

function Initialize-OqbLog {
    if ('OqbLog' -as [type]) { return }
    # One writer at a time, and the file stays shareable. cmd.exe ">>" does not
    # share writes, so a server started that way blocks the console from appending.
    Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.Text;
public static class OqbLog {
    static readonly object Gate = new object();
    public static void Append(string path, string text) {
        if (path == null || text == null) return;
        byte[] bytes = new UTF8Encoding(false).GetBytes(text + "\r\n");
        lock (Gate) {
            try {
                using (var stream = new FileStream(path, FileMode.Append, FileAccess.Write, FileShare.ReadWrite)) {
                    stream.Write(bytes, 0, bytes.Length);
                    stream.Flush();
                }
            } catch (IOException) {
            } catch (UnauthorizedAccessException) {
            }
        }
    }
}
'@
}

function Write-SupervisorLog([string]$Message) {
    Initialize-OqbPaths
    Initialize-OqbLog
    $line = '{0:yyyy-MM-dd HH:mm:ss} [oqb] {1}' -f (Get-Date), $Message
    [OqbLog]::Append($script:LogFile, $line)
}

function Move-LogIfLarge {
    Initialize-OqbPaths
    try {
        if (-not (Test-Path -LiteralPath $script:LogFile)) { return }
        if ((Get-Item -LiteralPath $script:LogFile).Length -lt $script:LogBytes) { return }
        $third = $script:LogFile + '.3'
        $second = $script:LogFile + '.2'
        $first = $script:LogFile + '.1'
        if (Test-Path -LiteralPath $third) { Remove-Item -LiteralPath $third -Force }
        if (Test-Path -LiteralPath $second) { Move-Item -LiteralPath $second -Destination $third -Force }
        if (Test-Path -LiteralPath $first) { Move-Item -LiteralPath $first -Destination $second -Force }
        Move-Item -LiteralPath $script:LogFile -Destination $first -Force
    } catch {
        Write-SupervisorLog ("Log rotation skipped: {0}" -f $_.Exception.Message)
    }
}

function Read-LogText([int]$TailBytes) {
    Initialize-OqbPaths
    if (-not (Test-Path -LiteralPath $script:LogFile)) { return '' }
    $stream = [IO.File]::Open($script:LogFile, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
    try {
        $length = $stream.Length
        $start = 0
        if ($TailBytes -gt 0 -and $length -gt $TailBytes) { $start = $length - $TailBytes }
        [void]$stream.Seek($start, [IO.SeekOrigin]::Begin)
        $buffer = New-Object byte[] ($length - $start)
        if ($buffer.Length -eq 0) { return '' }
        [void]$stream.Read($buffer, 0, $buffer.Length)
    } finally {
        $stream.Close()
    }
    $utf8 = New-Object System.Text.UTF8Encoding $false
    return $utf8.GetString($buffer)
}

function Find-Python {
    $candidates = New-Object System.Collections.Generic.List[string]
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd -and $cmd.Source) { $candidates.Add($cmd.Source) }
    $local = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python314\python.exe'
    $candidates.Add($local)
    $candidates.Add('C:\Users\admin\AppData\Local\Programs\Python\Python314\python.exe')
    $root = 'C:\Users\admin\AppData\Local\Programs\Python'
    if (Test-Path -LiteralPath $root) {
        Get-ChildItem -LiteralPath $root -Directory -ErrorAction SilentlyContinue | Sort-Object Name -Descending | ForEach-Object {
            $candidates.Add((Join-Path $_.FullName 'python.exe'))
        }
    }
    foreach ($path in $candidates) {
        if ($path -and (Test-Path -LiteralPath $path)) { return $path }
    }
    return $null
}

function Get-DbProbe {
    $hostName = Get-EnvValue 'DB_HOST'
    if (-not $hostName) { $hostName = '127.0.0.1' }
    if ($hostName -eq 'localhost') { $hostName = '127.0.0.1' }
    return [pscustomobject]@{ HostName = $hostName; Port = 3306 }
}

function Test-Tcp([string]$HostName, [int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $async = $client.BeginConnect($HostName, $Port, $null, $null)
        if (-not $async.AsyncWaitHandle.WaitOne(1500, $false)) { return $false }
        $client.EndConnect($async)
        return $true
    } catch {
        return $false
    } finally {
        $client.Close()
    }
}

function Test-DbUp {
    $probe = Get-DbProbe
    if (Test-Tcp $probe.HostName $probe.Port) { return $true }
    if ($probe.HostName -eq '127.0.0.1') { return (Test-Tcp '::1' $probe.Port) }
    return $false
}

function Wait-Database([int]$Seconds) {
    $probe = Get-DbProbe
    $deadline = (Get-Date).AddSeconds($Seconds)
    $announced = $false
    while ((Get-Date) -lt $deadline) {
        if (Test-DbUp) {
            if ($announced) {
                Write-SupervisorLog ("Database is accepting connections at {0}:{1}." -f $probe.HostName, $probe.Port)
            }
            return $true
        }
        if (-not $announced) {
            Write-SupervisorLog ("Waiting for the database at {0}:{1}." -f $probe.HostName, $probe.Port)
            $announced = $true
        }
        Start-Sleep -Seconds 2
    }
    Write-SupervisorLog ("Database is still down at {0}:{1}. Starting the web server anyway." -f $probe.HostName, $probe.Port)
    return $false
}

function Get-PortListeners([int]$Port) {
    $found = @()
    foreach ($line in (& netstat.exe -ano -p tcp)) {
        if ($line -match '^\s*TCP\s+(\S+):(\d+)\s+\S+\s+LISTENING\s+(\d+)\s*$') {
            if ([int]$Matches[2] -eq $Port) {
                $found += [pscustomobject]@{
                    Address = $Matches[1]
                    Port = [int]$Matches[2]
                    ProcessId = [int]$Matches[3]
                }
            }
        }
    }
    return $found
}

function Test-PortBusy {
    return @((Get-PortListeners $script:Port)).Count -gt 0
}

function Get-ProcInfo([int]$ProcessId) {
    if ($ProcessId -le 0) { return $null }
    $proc = Get-CimInstance Win32_Process -Filter ("ProcessId={0}" -f $ProcessId) -ErrorAction SilentlyContinue
    $name = $null
    $command = ''
    $parent = 0
    if ($proc) {
        $name = [string]$proc.Name
        $command = [string]$proc.CommandLine
        $parent = [int]$proc.ParentProcessId
    }
    if (-not $name) {
        $live = Get-Process -Id $ProcessId -ErrorAction SilentlyContinue
        if ($live) { $name = $live.ProcessName }
    }
    if (-not $name) { return $null }
    return [pscustomobject]@{
        ProcessId = $ProcessId
        ParentProcessId = $parent
        Name = $name
        CommandLine = $command
    }
}

function Test-ServerCommandLine([string]$CommandLine) {
    if (-not $CommandLine) { return $false }
    if ($CommandLine -like '*oqb-server-run.cmd*') { return $true }
    if ($CommandLine -like '*oqb-server.ps1*' -and $CommandLine -match '(^|\s)Serve(\s|$)') { return $true }
    if ($CommandLine -like '*dev-server.bat*' -and $CommandLine -like ('*' + $script:Repo + '*')) { return $true }
    if ($CommandLine -like '*run.py*' -and $CommandLine -like ('*' + $script:Repo + '*')) { return $true }
    return $false
}

function Test-ServerProcess($Info) {
    if (-not $Info) { return $false }
    if ($Info.ProcessId -eq $PID) { return $false }
    if (Test-ServerCommandLine $Info.CommandLine) { return $true }
    $isPython = $Info.Name -match 'python' -and $Info.CommandLine -like '*run.py*'
    if (-not $isPython) { return $false }
    $cursor = $Info
    for ($i = 0; $i -lt 6; $i++) {
        if (-not $cursor -or $cursor.ParentProcessId -le 4) { break }
        $cursor = Get-ProcInfo $cursor.ParentProcessId
        if ($cursor -and (Test-ServerCommandLine $cursor.CommandLine)) { return $true }
    }
    return $false
}

function Get-ProcessLabel($Info) {
    if (-not $Info) { return 'unknown' }
    $command = $Info.CommandLine
    if ($command -like '*dev-server.bat*') { return 'dev-server.bat' }
    if ($command -like '*oqb-server.ps1*') { return 'boot supervisor' }
    if ($command -like '*oqb-server-run.cmd*') { return 'server runner' }
    if ($command -like '*run.py*') { return 'python run.py' }
    if ($Info.Name) { return $Info.Name }
    return ('pid ' + $Info.ProcessId)
}

function Get-StartVia($Info) {
    $cursor = $Info
    for ($i = 0; $i -lt 8 -and $cursor; $i++) {
        $command = $cursor.CommandLine
        if ($command -like '*oqb-server.ps1*') { return 'the boot task' }
        if ($command -like '*dev-server.bat*') { return 'a command window running dev-server.bat' }
        if ($cursor.ParentProcessId -le 4) { break }
        $cursor = Get-ProcInfo $cursor.ParentProcessId
    }
    return 'a process outside the boot task'
}

function Get-ServerProcesses {
    $found = @()
    $seen = @{}
    foreach ($proc in (Get-CimInstance Win32_Process)) {
        $info = [pscustomobject]@{
            ProcessId = [int]$proc.ProcessId
            ParentProcessId = [int]$proc.ParentProcessId
            Name = [string]$proc.Name
            CommandLine = [string]$proc.CommandLine
        }
        if (-not (Test-ServerProcess $info)) { continue }
        if ($seen.ContainsKey($info.ProcessId)) { continue }
        $seen[$info.ProcessId] = $true
        $found += $info
    }
    return $found
}

function Stop-PidTree([int]$ProcessId) {
    if ($ProcessId -le 4 -or $ProcessId -eq $PID) { return }
    # The reloader child is listed too and usually dies with its parent's /T;
    # under ErrorActionPreference Stop, taskkill's "not found" on stderr would
    # abort a Restart before it starts the server again.
    if (-not (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue)) { return }
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        & taskkill.exe /PID $ProcessId /T /F 2>&1 | Out-Null
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Get-HttpHealth {
    $url = $script:HealthUrl
    $sw = [Diagnostics.Stopwatch]::StartNew()
    try {
        $request = [System.Net.HttpWebRequest]::Create($url)
        $request.Method = 'GET'
        $request.Timeout = 5000
        $request.ReadWriteTimeout = 5000
        $request.AllowAutoRedirect = $false
        $request.UserAgent = 'OQB-Console'
        $request.KeepAlive = $false
        $request.Proxy = New-Object System.Net.WebProxy
        try {
            $response = $request.GetResponse()
            try { $code = [int]$response.StatusCode } finally { $response.Close() }
        } catch [System.Net.WebException] {
            $response = $_.Exception.Response
            if (-not $response) { throw }
            try { $code = [int]$response.StatusCode } finally { $response.Close() }
        }
        $sw.Stop()
        $ms = [int]$sw.ElapsedMilliseconds
        return [pscustomobject]@{
            Ok = ($code -lt 500)
            Code = $code
            Ms = $ms
            Url = $url
            Detail = ('HTTP {0} in {1} ms' -f $code, $ms)
        }
    } catch {
        $sw.Stop()
        return [pscustomobject]@{
            Ok = $false
            Code = 0
            Ms = [int]$sw.ElapsedMilliseconds
            Url = $url
            Detail = $_.Exception.Message
        }
    }
}

function Format-Age($Span) {
    if ($Span.TotalSeconds -lt 0) { return '0s' }
    if ($Span.TotalDays -ge 1) { return ('{0}d {1}h' -f [int]$Span.TotalDays, $Span.Hours) }
    if ($Span.TotalHours -ge 1) { return ('{0}h {1}m' -f [int]$Span.TotalHours, $Span.Minutes) }
    if ($Span.TotalMinutes -ge 1) { return ('{0}m {1}s' -f [int]$Span.TotalMinutes, $Span.Seconds) }
    return ('{0}s' -f [int]$Span.TotalSeconds)
}

function Get-BootTask {
    return Get-ScheduledTask -TaskName $script:TaskName -ErrorAction SilentlyContinue
}

function Write-Status {
    Initialize-OqbPaths
    Write-Host '========================================'
    Write-Host ' OQB2 server'
    Write-Host '========================================'
    $task = Get-BootTask
    if ($task) {
        Write-Host ' Boot        Installed. Starts when Windows starts, even at the sign-in screen.'
        Write-Host (' Task        {0}    account {1}    logon {2}' -f $task.State, $task.Principal.UserId, $task.Principal.LogonType)
        if ([string]$task.Principal.LogonType -eq 'S4U') {
            Write-Host ' Word/PDF    may fail while nobody is signed in. Choose 8 to store the Windows password.'
        }
    } else {
        Write-Host ' Boot        Not installed. The server will not start at boot. Choose 8 to install.'
    }

    $listeners = @(Get-PortListeners $script:Port)
    if ($listeners.Count -eq 0) {
        Write-Host ' Server      Not listening on port 5000' -ForegroundColor Red
    } else {
        $procId = $listeners[0].ProcessId
        $info = Get-ProcInfo $procId
        $label = Get-ProcessLabel $info
        Write-Host (' Server      Running    {0}    pid {1}' -f $label, $procId) -ForegroundColor Green
        $via = Get-StartVia $info
        Write-Host (' Started by  {0}' -f $via)
        if ($via -ne 'the boot task') {
            Write-Host '             This process stops when that window closes. The boot task takes over after a reboot.'
        }
        try {
            $startedAt = (Get-Process -Id $procId -ErrorAction Stop).StartTime
            $age = (Get-Date) - $startedAt
            Write-Host (' Up since    {0:yyyy-MM-dd HH:mm:ss}    ({1})' -f $startedAt, (Format-Age $age))
        } catch { }
    }

    $http = Get-HttpHealth
    if ($http.Ok) {
        Write-Host (' Health      OK    login page {0}' -f $http.Detail) -ForegroundColor Green
    } else {
        Write-Host (' Health      DOWN    {0}' -f $http.Detail) -ForegroundColor Red
    }

    $probe = Get-DbProbe
    if (Test-DbUp) {
        Write-Host (' Database    OK    {0}:{1}' -f $probe.HostName, $probe.Port) -ForegroundColor Green
    } else {
        Write-Host (' Database    DOWN    {0}:{1} is not accepting connections' -f $probe.HostName, $probe.Port) -ForegroundColor Red
    }

    $service = Get-Service -Name 'mysql', 'mariadb', 'MariaDB' -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($service) {
        $mode = ''
        try {
            $mode = (Get-CimInstance Win32_Service -Filter ("Name='{0}'" -f $service.Name) -ErrorAction Stop).StartMode
        } catch { }
        if ($mode) {
            Write-Host (' DB service  {0}    {1}    start {2}' -f $service.Name, $service.Status, $mode)
        } else {
            Write-Host (' DB service  {0}    {1}' -f $service.Name, $service.Status)
        }
    }

    Write-Host (' Log         {0}' -f $script:LogFile)
    Write-Host ' Site        http://127.0.0.1:5000/ on this PC (LAN clients use this computer''s address)'
}

function Show-HealthDetail {
    Initialize-OqbPaths
    Write-Host ''
    Write-Host ('Checking {0}' -f $script:HealthUrl)
    $http = Get-HttpHealth
    if ($http.Ok) {
        Write-Host ('Web server is answering: {0}' -f $http.Detail) -ForegroundColor Green
    } else {
        Write-Host ('Web server is not answering: {0}' -f $http.Detail) -ForegroundColor Red
    }
    $listeners = @(Get-PortListeners $script:Port)
    if ($listeners.Count -eq 0) {
        Write-Host 'Port 5000 is not listening.'
    } else {
        $info = Get-ProcInfo $listeners[0].ProcessId
        Write-Host ('Port 5000 is listening. pid {0} ({1}), started by {2}.' -f $listeners[0].ProcessId, (Get-ProcessLabel $info), (Get-StartVia $info))
    }
    $probe = Get-DbProbe
    if (Test-DbUp) {
        Write-Host ('Database {0}:{1} is accepting connections.' -f $probe.HostName, $probe.Port) -ForegroundColor Green
    } else {
        Write-Host ('Database {0}:{1} is not accepting connections.' -f $probe.HostName, $probe.Port) -ForegroundColor Red
    }
    Write-Host 'This check only opens the login page and the database port. It does not sign in.'
}

function Show-LogTail {
    Initialize-OqbPaths
    Write-Host ''
    Write-Host ('Last lines of {0}' -f $script:LogFile)
    Write-Host '----------------------------------------'
    $text = Read-LogText 65536
    if (-not $text) {
        Write-Host '(no log yet)'
        return
    }
    $rows = $text -split '\r?\n'
    $start = [Math]::Max(0, $rows.Length - 80)
    for ($i = $start; $i -lt $rows.Length; $i++) {
        if ($rows[$i] -ne '' -or $i -lt ($rows.Length - 1)) { Write-Host $rows[$i] }
    }
}

function Show-LogFollow {
    Initialize-OqbPaths
    $interactive = $true
    try { $null = [Console]::KeyAvailable } catch { $interactive = $false }
    if (-not $interactive) {
        Show-LogTail
        Write-Host 'Follow needs this console window.'
        return
    }
    Write-Host ''
    Write-Host 'Following the log. Press Q or Esc to go back.'
    Write-Host '----------------------------------------'
    $utf8 = New-Object System.Text.UTF8Encoding $false
    $pos = 0
    if (Test-Path -LiteralPath $script:LogFile) {
        $len = (Get-Item -LiteralPath $script:LogFile).Length
        $pos = [Math]::Max(0, $len - 4000)
    }
    while ($true) {
        if ([Console]::KeyAvailable) {
            $key = [Console]::ReadKey($true)
            if ($key.Key -eq 'Q' -or $key.Key -eq 'Escape') { return }
        }
        if (Test-Path -LiteralPath $script:LogFile) {
            $len = (Get-Item -LiteralPath $script:LogFile).Length
            if ($len -lt $pos) { $pos = 0 }
            if ($len -gt $pos) {
                $stream = [IO.File]::Open($script:LogFile, [IO.FileMode]::Open, [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
                try {
                    [void]$stream.Seek($pos, [IO.SeekOrigin]::Begin)
                    $buffer = New-Object byte[] ($len - $pos)
                    [void]$stream.Read($buffer, 0, $buffer.Length)
                    $pos = $len
                    Write-Host -NoNewline ($utf8.GetString($buffer))
                } finally {
                    $stream.Close()
                }
            }
        }
        Start-Sleep -Milliseconds 400
    }
}

function Hold-Console {
    Write-Host ''
    Write-Host 'Press Enter to return.'
    [void](Read-Host)
}

function New-OqbAction {
    $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $argument = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $PSCommandPath + '" -Command Serve'
    return New-ScheduledTaskAction -Execute $powershell -Argument $argument -WorkingDirectory $script:Repo
}

function New-OqbSettings {
    $settings = New-ScheduledTaskSettingsSet `
        -AllowStartIfOnBatteries `
        -DontStopIfGoingOnBatteries `
        -StartWhenAvailable `
        -RestartCount 3 `
        -RestartInterval (New-TimeSpan -Minutes 1) `
        -MultipleInstances IgnoreNew
    $settings.ExecutionTimeLimit = 'PT0S'
    $settings.DisallowStartIfOnBatteries = $false
    $settings.StopIfGoingOnBatteries = $false
    $settings.AllowDemandStart = $true
    $settings.RunOnlyIfIdle = $false
    if ($settings.IdleSettings) {
        $settings.IdleSettings.StopOnIdleEnd = $false
        $settings.IdleSettings.RestartOnIdle = $false
    }
    return $settings
}

function Install-DesktopShortcut {
    $desktop = [Environment]::GetFolderPath('Desktop')
    if (-not $desktop) { return }
    $path = Join-Path $desktop 'OQB Server.lnk'
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($path)
    $shortcut.TargetPath = Join-Path $script:Repo 'oqb.bat'
    $shortcut.WorkingDirectory = $script:Repo
    $shortcut.WindowStyle = 1
    $shortcut.Description = 'OQB2 server status, logs, health, start, stop, and restart'
    $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $shortcut.IconLocation = $powershell + ',0'
    $shortcut.Save()
    Write-Host ('Desktop shortcut: {0}' -f $path)
}

function Invoke-Elevated([string]$ExtraArgs) {
    $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $argument = '-NoProfile -ExecutionPolicy Bypass -File "' + $PSCommandPath + '" ' + $ExtraArgs
    Start-Process -FilePath $powershell -Verb RunAs -Wait -ArgumentList $argument
}

function Install-BootTask {
    Initialize-OqbPaths
    if (-not (Test-IsAdmin)) {
        Write-Host 'Windows needs an administrator approval to register the boot task.'
        $extra = '-Command Install -Pause'
        if ($Logon) { $extra += ' -Logon ' + $Logon }
        Invoke-Elevated $extra
        return
    }

    $mode = $Logon
    if (-not $mode) {
        Write-Host ''
        Write-Host 'The server will start when Windows starts, before anyone signs in.'
        Write-Host 'Word and PDF are more reliable if Task Scheduler stores this account''s password.'
        Write-Host 'Windows stores that password. It is not written into the OQB folder.'
        $answer = Read-Host 'Store the Windows password for this account? [y/N]'
        if ($answer -match '^[yY]') { $mode = 'Password' } else { $mode = 'S4U' }
    }

    $user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
    $action = New-OqbAction
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $trigger.Delay = 'PT15S'
    $settings = New-OqbSettings
    $description = 'Start the OQB2 web server when Windows starts, including before anyone signs in. Open oqb.bat for status, logs, health, and start/stop.'

    if ($mode -eq 'Password') {
        Write-Host ('Enter the Windows password for {0}.' -f $user)
        $secure = Read-Host 'Password' -AsSecureString
        if ($secure.Length -eq 0) {
            Write-Host 'No password entered. The boot task was not changed.'
            return
        }
        $bstr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
        try {
            $plain = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($bstr)
            Register-ScheduledTask -TaskName $script:TaskName -Action $action -Trigger $trigger -Settings $settings -User $user -Password $plain -RunLevel Limited -Force -Description $description | Out-Null
        } finally {
            if ($bstr -ne [IntPtr]::Zero) {
                [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($bstr)
            }
        }
    } else {
        $principal = New-ScheduledTaskPrincipal -UserId $user -LogonType S4U -RunLevel Limited
        Register-ScheduledTask -TaskName $script:TaskName -Action $action -Trigger $trigger -Settings $settings -Principal $principal -Force -Description $description | Out-Null
    }

    Install-DesktopShortcut
    Write-SupervisorLog ("Boot task registered for {0} ({1})." -f $user, $mode)
    Write-Host ''
    Write-Host 'Boot task installed.'
    Write-Host 'It runs about 15 seconds after Windows starts, whether or not anyone is signed in.'
    Write-Host 'The server that is already running was left alone.'
    if ($mode -eq 'Password') {
        Write-Host 'The Windows password is stored in the task.'
        Write-Host 'It is used the next time the server starts. Restart from this window when you want that. It interrupts the site for a few seconds.'
    } else {
        Write-Host 'Word and PDF may fail while the computer is sitting at the sign-in screen.'
        Write-Host 'Choose 8 again and store the Windows password if a signed-out PDF export fails.'
    }
}

function Uninstall-BootTask {
    if (-not (Get-BootTask)) {
        Write-Host 'The boot task is not installed.'
        return
    }
    if (-not (Test-IsAdmin)) {
        Write-Host 'Windows needs an administrator approval to remove the boot task.'
        Invoke-Elevated '-Command Uninstall -Pause'
        return
    }
    $task = Get-BootTask
    if ($task.State -eq 'Running') {
        Stop-ScheduledTask -TaskName $script:TaskName
        Write-Host 'Stopped the boot task. If it was the process serving the site, the site is down until you start it again.'
    }
    Unregister-ScheduledTask -TaskName $script:TaskName -Confirm:$false
    Write-SupervisorLog 'Boot task removed.'
    Write-Host 'Boot task removed. Windows will not start the server at the next boot.'
}

function Stop-OqbServer {
    Initialize-OqbPaths
    $task = Get-BootTask
    if ($task -and [string]$task.State -eq 'Running') {
        Stop-ScheduledTask -TaskName $script:TaskName
        Write-Host 'Stopped the boot task.'
    }
    $targets = @(Get-ServerProcesses)
    foreach ($info in $targets) {
        Write-Host ('Stopping {0} (pid {1})' -f (Get-ProcessLabel $info), $info.ProcessId)
        Stop-PidTree $info.ProcessId
    }
    $deadline = (Get-Date).AddSeconds(20)
    do {
        $listeners = @(Get-PortListeners $script:Port)
        $ours = $false
        foreach ($listener in $listeners) {
            if (Test-ServerProcess (Get-ProcInfo $listener.ProcessId)) { $ours = $true }
        }
        if (-not $ours) { break }
        Start-Sleep -Milliseconds 400
    } while ((Get-Date) -lt $deadline)

    $listeners = @(Get-PortListeners $script:Port)
    if ($listeners.Count -eq 0) {
        Write-Host 'Server is stopped. The boot task is still installed, so it starts again at the next reboot.' -ForegroundColor Yellow
        return
    }
    $info = Get-ProcInfo $listeners[0].ProcessId
    if (Test-ServerProcess $info) {
        Write-Host ('Port 5000 is still held by pid {0}.' -f $listeners[0].ProcessId) -ForegroundColor Red
    } else {
        Write-Host ('Port 5000 is still in use by pid {0} ({1}), which is not the OQB server. It was left running.' -f $listeners[0].ProcessId, $info.Name) -ForegroundColor Yellow
    }
}

function Start-HiddenSupervisor {
    $powershell = Join-Path $env:SystemRoot 'System32\WindowsPowerShell\v1.0\powershell.exe'
    $argument = '-NoProfile -NonInteractive -ExecutionPolicy Bypass -WindowStyle Hidden -File "' + $PSCommandPath + '" -Command Serve'
    Start-Process -FilePath $powershell -ArgumentList $argument -WorkingDirectory $script:Repo -WindowStyle Hidden | Out-Null
}

function Wait-ForHealth([int]$Seconds) {
    $deadline = (Get-Date).AddSeconds($Seconds)
    do {
        $http = Get-HttpHealth
        if ($http.Ok -and (Test-PortBusy)) {
            Write-Host ('Server is up. {0}' -f $http.Detail) -ForegroundColor Green
            return $true
        }
        Start-Sleep -Seconds 1
    } while ((Get-Date) -lt $deadline)
    Write-Host 'The server is not answering yet. Choose 3 to read the log.' -ForegroundColor Yellow
    return $false
}

function Start-OqbServer {
    Initialize-OqbPaths
    if (Test-PortBusy) {
        $listeners = @(Get-PortListeners $script:Port)
        Write-Host ('Already running (pid {0}). Not starting a second server.' -f $listeners[0].ProcessId)
        return
    }
    if (Get-BootTask) {
        Start-ScheduledTask -TaskName $script:TaskName
        Write-Host 'Boot task started.'
    } else {
        Write-Host 'The boot task is not installed. Starting for this sign-in only. It stops when you sign out.'
        Write-Host 'Choose 8 to start it at every boot.'
        Start-HiddenSupervisor
    }
    Wait-ForHealth 30 | Out-Null
}

function Restart-OqbServer {
    Write-Host 'Stopping the server...'
    Stop-OqbServer
    if (Test-PortBusy) {
        Write-Host 'The port is still in use, so a new server was not started.' -ForegroundColor Red
        return
    }
    Start-Sleep -Seconds 1
    Start-OqbServer
}

function Test-OtherSupervisor {
    if (-not (Test-Path -LiteralPath $script:PidFile)) { return $false }
    try { $text = [IO.File]::ReadAllText($script:PidFile).Trim() } catch { return $false }
    $oldId = 0
    if (-not [int]::TryParse($text, [ref]$oldId)) { return $false }
    if ($oldId -eq $PID) { return $false }
    $info = Get-ProcInfo $oldId
    if ($info -and $info.CommandLine -like '*oqb-server.ps1*' -and $info.CommandLine -match '(^|\s)Serve(\s|$)') {
        Write-SupervisorLog ("Another supervisor is already running (pid {0})." -f $oldId)
        return $true
    }
    return $false
}

function Remove-PidIfOurs {
    try {
        if (-not (Test-Path -LiteralPath $script:PidFile)) { return }
        $text = [IO.File]::ReadAllText($script:PidFile).Trim()
        if ($text -eq "$PID") {
            Remove-Item -LiteralPath $script:PidFile -Force
        }
    } catch { }
}

function Invoke-ServerProcess([string]$PythonExe) {
    Initialize-OqbLog
    $runPy = Join-Path $script:Repo 'run.py'
    Write-SupervisorLog ("Starting {0} -u run.py" -f $PythonExe)

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $PythonExe
    $psi.Arguments = '-u "' + $runPy + '"'
    $psi.WorkingDirectory = $script:Repo
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $utf8 = New-Object System.Text.UTF8Encoding $false
    $psi.StandardOutputEncoding = $utf8
    $psi.StandardErrorEncoding = $utf8
    $psi.EnvironmentVariables['PYTHONUNBUFFERED'] = '1'
    $psi.EnvironmentVariables['PYTHONIOENCODING'] = 'utf-8'

    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    $proc.EnableRaisingEvents = $true
    $onLine = {
        $line = $EventArgs.Data
        if ($null -eq $line) { return }
        [OqbLog]::Append([string]$Event.MessageData, [string]$line)
    }
    $subs = @()
    $started = Get-Date
    $code = 1
    try {
        $subs += Register-ObjectEvent -InputObject $proc -EventName OutputDataReceived -MessageData $script:LogFile -Action $onLine
        $subs += Register-ObjectEvent -InputObject $proc -EventName ErrorDataReceived -MessageData $script:LogFile -Action $onLine
        if (-not $proc.Start()) {
            Write-SupervisorLog 'Could not start the server process.'
        } else {
            $proc.BeginOutputReadLine()
            $proc.BeginErrorReadLine()
            while (-not $proc.HasExited) {
                Start-Sleep -Milliseconds 400
            }
            [void]$proc.WaitForExit()
            Start-Sleep -Milliseconds 300
            $proc.Refresh()
            $code = $proc.ExitCode
        }
    } catch {
        Write-SupervisorLog ("Could not start the server process: {0}" -f $_.Exception.Message)
        $code = 1
    } finally {
        foreach ($sub in $subs) {
            Unregister-Event -SourceIdentifier $sub.Name -ErrorAction SilentlyContinue
            Remove-Job -Id $sub.Id -Force -ErrorAction SilentlyContinue
        }
        if ($proc) { $proc.Dispose() }
    }
    $elapsed = ((Get-Date) - $started).TotalSeconds
    if ($elapsed -lt 15) { return [pscustomobject]@{ Code = $code; Delay = 10 } }
    return [pscustomobject]@{ Code = $code; Delay = 3 }
}

function Start-Supervisor {
    Initialize-OqbPaths
    if (Test-OtherSupervisor) { exit 0 }
    try {
        [IO.File]::WriteAllText($script:PidFile, "$PID")
        Write-SupervisorLog 'Supervisor started.'
        $python = Find-Python
        if (-not $python) {
            Write-SupervisorLog 'python.exe was not found.'
            exit 1
        }
        if (-not (Test-Path -LiteralPath (Join-Path $script:Repo 'run.py'))) {
            Write-SupervisorLog ('run.py is missing from {0}.' -f $script:Repo)
            exit 1
        }
        $attempt = 0
        while ($true) {
            $attempt++
            if (Test-PortBusy) {
                if ($attempt -eq 1) {
                    Write-SupervisorLog 'Port 5000 is already in use. Not starting a second server.'
                    exit 0
                }
                Write-SupervisorLog 'Port 5000 is still busy after the server exited. Waiting for it to clear.'
                $clearBy = (Get-Date).AddSeconds(15)
                while ((Get-Date) -lt $clearBy -and (Test-PortBusy)) {
                    Start-Sleep -Seconds 1
                }
                if (Test-PortBusy) {
                    Write-SupervisorLog 'Port 5000 is in use by another process. Not starting a second server.'
                    exit 0
                }
            }
            if ($attempt -eq 1) { Wait-Database 120 | Out-Null } else { Wait-Database 20 | Out-Null }
            if (Test-PortBusy) {
                Write-SupervisorLog 'Port 5000 became busy while waiting for the database. Not starting a second server.'
                exit 0
            }
            Move-LogIfLarge
            $result = Invoke-ServerProcess $python
            Write-SupervisorLog ("Server process exited with code {0}. Restarting in {1} seconds." -f $result.Code, $result.Delay)
            Start-Sleep -Seconds $result.Delay
        }
    } catch {
        Write-SupervisorLog ("Supervisor error: {0}" -f $_.Exception.Message)
        exit 1
    } finally {
        Remove-PidIfOurs
    }
}

function Show-Console {
    try { $Host.UI.RawUI.WindowTitle = 'OQB Server' } catch { }
    try { chcp 65001 | Out-Null } catch { }
    while ($true) {
        Clear-Host
        Write-Status
        Write-Host ''
        Write-Host '  1  Refresh status'
        Write-Host '  2  Check health'
        Write-Host '  3  View log'
        Write-Host '  4  Follow log'
        Write-Host '  5  Start'
        Write-Host '  6  Stop'
        Write-Host '  7  Restart'
        Write-Host '  8  Install or repair boot start'
        Write-Host '  9  Remove boot start'
        Write-Host '  0  Exit'
        Write-Host ''
        $choice = Read-Host 'Choice'
        try {
            switch ($choice.Trim()) {
                '1' { }
                '2' { Show-HealthDetail; Hold-Console }
                '3' { Show-LogTail; Hold-Console }
                '4' { Show-LogFollow }
                '5' { Write-Host ''; Start-OqbServer; Hold-Console }
                '6' {
                    Write-Host ''
                    Write-Host 'Stop takes the site offline until you start it again or Windows reboots.'
                    $answer = Read-Host 'Stop now? [y/N]'
                    if ($answer -match '^[yY]') { Stop-OqbServer }
                    Hold-Console
                }
                '7' {
                    Write-Host ''
                    Write-Host 'Restart takes the site offline for a few seconds.'
                    $answer = Read-Host 'Restart now? [y/N]'
                    if ($answer -match '^[yY]') { Restart-OqbServer }
                    Hold-Console
                }
                '8' { Write-Host ''; Install-BootTask; Hold-Console }
                '9' {
                    Write-Host ''
                    Write-Host 'This removes the boot task. The server will not start at the next reboot.'
                    $answer = Read-Host 'Remove boot start? [y/N]'
                    if ($answer -match '^[yY]') { Uninstall-BootTask }
                    Hold-Console
                }
                '0' { return }
                default { }
            }
        } catch {
            Write-Host ''
            Write-Host ('Error: {0}' -f $_.Exception.Message) -ForegroundColor Red
            Hold-Console
        }
    }
}

switch ($Command) {
    'Serve' { Start-Supervisor }
    'Install' {
        Install-BootTask
        if ($Pause) {
            Write-Host ''
            Write-Host 'Press Enter to close.'
            [void](Read-Host)
        }
    }
    'Uninstall' {
        Uninstall-BootTask
        if ($Pause) {
            Write-Host ''
            Write-Host 'Press Enter to close.'
            [void](Read-Host)
        }
    }
    'Start' { Start-OqbServer }
    'Stop' { Stop-OqbServer }
    'Restart' { Restart-OqbServer }
    'Status' { Write-Status }
    'Health' {
        Write-Status
        Write-Host ''
        Show-HealthDetail
        $http = Get-HttpHealth
        if ($http.Ok) { exit 0 } else { exit 1 }
    }
    'Logs' { Show-LogTail }
    default { Show-Console }
}

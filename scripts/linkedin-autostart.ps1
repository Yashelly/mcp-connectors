param(
    [ValidateSet("Install", "Export", "Status", "Start", "Stop")][string]$Action = "Status",
    [ValidateRange(1, 65535)][int]$Port = 8001,
    [string]$StateRoot,
    [string]$ChromePath
)
$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$Sha = [System.Security.Cryptography.SHA256]::Create()
try {
    $Hash = $Sha.ComputeHash([Text.Encoding]::UTF8.GetBytes("$Sid|$($Root.ToLowerInvariant())"))
    $Suffix = ([BitConverter]::ToString($Hash)).Replace("-", "").Substring(0, 12)
} finally {
    $Sha.Dispose()
}
$Name = "MCP LinkedIn $Suffix"
$Description = "MCP Connectors managed LinkedIn backend: $Root; user: $Sid"
$Existing = Get-ScheduledTask -TaskPath "\" | Where-Object { $_.TaskName -eq $Name }
if ($Existing -and $Existing.Description -ne $Description) {
    throw "Task name collision. Refusing to modify an existing unmanaged task."
}
if ($Action -in @("Install", "Export")) {
    if (-not $StateRoot) {
        $StateRoot = Join-Path ([Environment]::GetFolderPath("CommonApplicationData")) "MCPConnectors-LinkedIn-$Sid"
    }
    if (-not $ChromePath) {
        $ChromePath = @("$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
                        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
                        "$env:LOCALAPPDATA\Google\Chrome\Application\chrome.exe") |
            Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
    }
    $Executable = Join-Path $Root ".venv-linkedin\Scripts\pythonw.exe"
    if (-not (Test-Path -LiteralPath $Executable -PathType Leaf)) { throw "Run LinkedIn setup first." }
    if (-not $ChromePath -or -not (Test-Path -LiteralPath $ChromePath -PathType Leaf)) { throw "Provide a browser with -ChromePath." }
    $Launcher = Join-Path $PSScriptRoot "linkedin_service.py"
    $StateRoot = [IO.Path]::GetFullPath($StateRoot)
    $ChromePath = [IO.Path]::GetFullPath($ChromePath)
    if ($StateRoot.Contains('"') -or $ChromePath.Contains('"')) { throw "Invalid state or browser path." }
    $Start = New-ScheduledTaskAction -Execute $Executable -WorkingDirectory $Root -Argument (
        '"{0}" --port {1} --state-root "{2}" --chrome-path "{3}"' -f $Launcher, $Port, $StateRoot, $ChromePath)
    $Principal = New-ScheduledTaskPrincipal -UserId $Sid -LogonType Interactive -RunLevel Limited
    $Logon = New-ScheduledTaskTrigger -AtLogOn -User $Sid
    $Recovery = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 1)
    $Settings = New-ScheduledTaskSettingsSet -MultipleInstances IgnoreNew -ExecutionTimeLimit ([TimeSpan]::Zero) -StartWhenAvailable
    $Task = New-ScheduledTask -Action $Start -Trigger @($Logon, $Recovery) -Principal $Principal -Settings $Settings -Description $Description
    if ($Action -eq "Export") { $Task | Export-ScheduledTask; return }
    if ($Existing) {
        Disable-ScheduledTask -InputObject $Existing | Out-Null
        Stop-ScheduledTask -InputObject $Existing
    }
    Register-ScheduledTask -TaskName $Name -InputObject $Task -Force | Out-Null
    Start-ScheduledTask -TaskName $Name
    return
}
if (-not $Existing) { Write-Host "No managed LinkedIn task is installed."; return }
switch ($Action) {
    "Status" { $Existing | Select-Object TaskName, State }
    "Start" { Enable-ScheduledTask -InputObject $Existing | Out-Null; Start-ScheduledTask -InputObject $Existing }
    "Stop" { Disable-ScheduledTask -InputObject $Existing | Out-Null; Stop-ScheduledTask -InputObject $Existing }
}

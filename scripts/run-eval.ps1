<#
.SYNOPSIS
  Start a paid llm-router evaluation as a detached process with its own log.

.DESCRIPTION
  The run is started through WMI, outside the terminal's process tree, so it keeps going if
  the terminal or the app that launched it closes. It stops on its own at the hard spending
  cap. If it stops early (cap, crash, reboot), run the same command with -Resume <run id>:
  every call already paid for is read from the ledger and never billed again.

  ANTHROPIC_API_KEY is read by the Python process itself (environment, then the Windows
  user environment, then .env). This script never reads, prints or logs it.

.EXAMPLE
  .\scripts\run-eval.ps1 -Split dev -PerType 2 -Cap 1 -Workers 1 -Label smoke
.EXAMPLE
  .\scripts\run-eval.ps1 -Split dev -Cap 2.5 -Label dev-1
.EXAMPLE
  .\scripts\run-eval.ps1 -Split dev -Cap 2.5 -Resume 20261230-140255-2968cf
#>
param(
    [ValidateSet("dev", "heldout", "all")] [string] $Split = "dev",
    [Parameter(Mandatory = $true)] [double] $Cap,
    [int] $Limit = 0,
    [int] $PerType = 0,
    [string] $Label = "",
    [string] $Resume = "",
    [string] $ModelProfile = "claude",
    [int] $Workers = 4
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $root ".venv\Scripts\llm-router.exe"
if (-not (Test-Path $exe)) { throw "Not found: $exe. Install first (see README)." }

$logDir = Join-Path $root ".llm-router\logs"
New-Item -ItemType Directory -Force $logDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd-HHmmss"
$log = Join-Path $logDir "run-$stamp.log"

$capText = $Cap.ToString([System.Globalization.CultureInfo]::InvariantCulture)
$runArgs = "run --profile $ModelProfile --split $Split --cap $capText --workers $Workers --allow-paid"
if ($Limit -gt 0) { $runArgs += " --limit $Limit" }
if ($PerType -gt 0) { $runArgs += " --per-type $PerType" }
if ($Label) { $runArgs += " --label $Label" }
if ($Resume) { $runArgs += " --resume $Resume" }

$commandLine = "cmd.exe /c `"`"$exe`" $runArgs > `"$log`" 2>&1`""
$result = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{
    CommandLine = $commandLine
    CurrentDirectory = $root
}
if ($result.ReturnValue -ne 0) { throw "Could not start the run (WMI code $($result.ReturnValue))." }

Write-Output "Started process $($result.ProcessId) with a hard cap of `$$capText."
Write-Output "Follow it with:  Get-Content '$log' -Wait"
Write-Output "Check it is running:  Get-Process -Id $($result.ProcessId)"
Write-Output "The run id is on the first line of the log; resume with -Resume <run id>."

param([Parameter(Mandatory)][string]$Game, [Parameter(Mandatory)][string]$Run, [switch]$KkMaterialCheck)
$ErrorActionPreference='Stop'
if (Get-Process -Name CharaStudio -ErrorAction SilentlyContinue) { throw 'An existing Studio session is running' }
if (Test-Path -LiteralPath $Run) { throw 'Choose a fresh calibration run' }
$null=New-Item -ItemType Directory -Path $Run
$env:STUDIOMCP_ALLOW_WRITES='1'
$flag=if($KkMaterialCheck){'-sbcstKKMaterialTestOut'}else{'-sbcstStudioProbeOut'}
$arguments='-screen-fullscreen 0 -screen-width 1024 -screen-height 768 '+$flag+' "'+$Run+'" -logFile "'+$Run+'/player.log"'
$p=Start-Process -FilePath "$Game/CharaStudio.exe" -WorkingDirectory $Game -ArgumentList $arguments -WindowStyle Hidden -PassThru
[IO.File]::WriteAllText("$Run/test.pid",$p.Id.ToString())
$deadline=[DateTime]::UtcNow.AddMinutes(15)
try {
    while (!$p.WaitForExit(1000) -and [DateTime]::UtcNow -lt $deadline) {
        if (Test-Path -LiteralPath "$Run/mcp.finished") { break }
    }
} finally {
    if (!$p.HasExited) {
        $null=$p.CloseMainWindow()
        if (!$p.WaitForExit(5000)) { $p.Kill(); $p.WaitForExit() }
    }
}
"Dedicated Studio process $($p.Id) exited."

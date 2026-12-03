param(
    [Parameter(Mandatory)][ValidateSet('KK','KKS')][string]$Target,
    [Parameter(Mandatory)][string]$Game,
    [Parameter(Mandatory)][string]$Runtime,
    [Parameter(Mandatory)][string]$OutputDirectory
)
$ErrorActionPreference='Stop'
$m=Join-Path $Game 'CharaStudio_Data/Managed'
$sdk=[regex]::Match(@(& dotnet --list-sdks)[-1],'^(\S+) \[(.+)\]')
$csc=Join-Path $sdk.Groups[2].Value ($sdk.Groups[1].Value+'/Roslyn/bincore/csc.dll')
$assemblies=@('mscorlib','System','System.Core','Assembly-CSharp','Assembly-CSharp-firstpass','UnityEngine','UnityEngine.UI')
$sources=@((Join-Path $PSScriptRoot 'KksBindingProbe.cs'))
$flags=@()
if($Target -eq 'KK'){
    $flags+='/define:ORIGINAL_KK'
    $sources+=Join-Path $PSScriptRoot 'KkMaterialCheck.cs'
}else{
    $assemblies+=@('netstandard','UnityEngine.CoreModule','UnityEngine.AnimationModule','UnityEngine.UIModule','UniTask')
}
$refs=@('/r:'+$Runtime)
$refs+='/r:'+(Join-Path $Game 'BepInEx/core/BepInEx.dll')
$refs+=$assemblies|ForEach-Object{'/r:'+(Join-Path $m ($_+'.dll'))}
$null=New-Item -ItemType Directory -Force -Path $OutputDirectory
$out=Join-Path $OutputDirectory "SBCST.$Target.BindingProbe.dll"
& dotnet $csc /nologo /noconfig /nostdlib+ /target:library /optimize+ "/out:$out" @flags @refs @sources
if($LASTEXITCODE){exit $LASTEXITCODE}

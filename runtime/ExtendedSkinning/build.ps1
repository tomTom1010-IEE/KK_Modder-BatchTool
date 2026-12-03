param(
    [Parameter(Mandatory)][ValidateSet('KK','KKS')][string]$Target,
    [Parameter(Mandatory)][string]$Managed,
    [Parameter(Mandatory)][string]$BepInExCore,
    [Parameter(Mandatory)][string]$OutputDirectory,
    [string]$FrameworkProfile = $Managed
)
$ErrorActionPreference='Stop'
$sdks = & dotnet --list-sdks
$sdk = [regex]::Match(@($sdks)[-1],'^(\S+) \[(.+)\]')
$compiler = Join-Path $sdk.Groups[2].Value ($sdk.Groups[1].Value+'/Roslyn/bincore/csc.dll')
$refs = @('mscorlib','System','System.Core') | ForEach-Object { '/reference:' + (Join-Path $FrameworkProfile ($_+'.dll')) }
$gameAssemblies = @('UnityEngine','Assembly-CSharp','Assembly-CSharp-firstpass','UnityEngine.UI')
$source = @('WeightAttachment.cs','AttachmentBinding.cs','AttachmentCatalog.cs','ExtendedGarmentPlugin.cs')
$defines = @()
if ($Target -eq 'KK') {
    $source += 'KkHybridSkin.cs'
    $defines += '/define:ORIGINAL_KK'
} else {
    $source += 'KksNativeSkin.cs'
    $gameAssemblies += @('netstandard','UnityEngine.CoreModule','UnityEngine.AnimationModule')
}
$refs += $gameAssemblies | ForEach-Object { '/reference:' + (Join-Path $Managed ($_+'.dll')) }
$refs += '/reference:' + (Join-Path $BepInExCore 'BepInEx.dll')
$paths = $source | ForEach-Object { Join-Path $PSScriptRoot $_ }
$null=New-Item -ItemType Directory -Force -Path $OutputDirectory
$outFile = Join-Path $OutputDirectory ("SBCST.$Target.ExtendedSkinning.dll")
& dotnet $compiler /nologo /noconfig /nostdlib+ /target:library /optimize+ /langversion:7.3 "/out:$outFile" @defines @refs @paths
if ($LASTEXITCODE) { exit $LASTEXITCODE }

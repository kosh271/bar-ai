[CmdletBinding()]
param(
    [string] $DataRoot,
    [string] $PreviousPackage
)

$ErrorActionPreference = 'Stop'
$build = Join-Path $PSScriptRoot 'target'
$triple = 'x86_64-pc-windows-msvc'
cargo build --offline --locked --release --target $triple --target-dir $build --manifest-path (Join-Path $PSScriptRoot 'Cargo.toml')
if ($LASTEXITCODE -ne 0) {
    throw "Vein build failed with exit code $LASTEXITCODE."
}

$destination = Join-Path $build 'package/AI/Skirmish/Vein/0.1'
$sources = @(
    (Join-Path $build "$triple/release/SkirmishAI.dll")
    (Join-Path $PSScriptRoot 'package/AIInfo.lua')
    (Join-Path $PSScriptRoot 'package/AIOptions.lua')
    (Join-Path $PSScriptRoot 'package/factory-weights.json')
    (Join-Path $PSScriptRoot 'package/defense-weights.json')
    (Join-Path $PSScriptRoot 'package/air-weights.json')
    (Join-Path $PSScriptRoot 'package/mission-weights.json')
    (Join-Path $PSScriptRoot 'package/tech-weights.json')
)
New-Item -ItemType Directory -Force -Path $destination | Out-Null
foreach ($source in $sources) {
    Copy-Item -LiteralPath $source -Destination $destination
}
if ($DataRoot) {
    $engine = (Resolve-Path -LiteralPath $DataRoot).Path
    $installArgs = @($engine, $destination)
    if ($PreviousPackage) {
        $installArgs += @('--previous-package', (Resolve-Path -LiteralPath $PreviousPackage).Path)
    }
    Push-Location (Join-Path $PSScriptRoot '../..')
    try {
        python -m ai.Vein.install @installArgs
        if ($LASTEXITCODE -ne 0) {
            throw "Vein installation failed with exit code $LASTEXITCODE."
        }
    } finally {
        Pop-Location
    }
} else {
    Get-Item -LiteralPath $destination
}

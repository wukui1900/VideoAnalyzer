# Requires Visual Studio C++ tools, Git and CMake; no Developer Shell required.
param(
    [string]$Destination = (Join-Path $PSScriptRoot '..\vendor\vtm'),
    [int]$Jobs = 3,
    [string]$Generator = 'Visual Studio 17 2022',
    [string]$Architecture = 'x64'
)
$ErrorActionPreference = 'Stop'
if ($Jobs -lt 1) { throw 'Jobs must be positive' }
foreach ($Command in @('git', 'cmake')) { Get-Command $Command -ErrorAction Stop | Out-Null }
$Destination = [IO.Path]::GetFullPath($Destination)
$Source = Join-Path $Destination 'src'
$PinnedCommit = 'ba166fd31acc050329d40012cd945b52023fdf57'
New-Item -ItemType Directory -Force $Destination | Out-Null
if (-not (Test-Path (Join-Path $Source '.git'))) {
    & git clone --depth 1 --branch VTM-23.14 'https://vcgit.hhi.fraunhofer.de/jvet/VVCSoftware_VTM.git' $Source
    if ($LASTEXITCODE -ne 0) { throw 'VTM clone failed' }
}
$Revision = & git -C $Source rev-parse HEAD
if ($LASTEXITCODE -ne 0 -or $Revision.Trim() -ne $PinnedCommit) {
    throw 'Existing source is not the verified VTM-23.14 commit; use another destination. No source was reset.'
}
$Patches = @('vtm-analysis-stages.patch', 'vtm-analysis-stop.patch', 'vtm-block-frame.patch', 'vtm-block-session.patch', 'vtm-idr-access.patch', 'vtm-reference-poc.patch') |
    ForEach-Object { [IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\packaging\patches\$_")) }
function Test-AppliedPatch([string]$PatchFile) {
    $PreviousPreference = $ErrorActionPreference
    try {
        # A failed reverse check is expected on an unpatched checkout. Windows
        # PowerShell can otherwise promote native stderr to a terminating error.
        $ErrorActionPreference = 'Continue'
        & git -C $Source apply --reverse --check $PatchFile 2>$null
        return ($LASTEXITCODE -eq 0)
    } finally { $ErrorActionPreference = $PreviousPreference }
}
$AppliedCount = 0
for ($i = $Patches.Count - 1; $i -ge 0; $i--) {
    if (Test-AppliedPatch $Patches[$i]) { $AppliedCount = $i + 1; break }
}
for ($i = $AppliedCount; $i -lt $Patches.Count; $i++) {
    $Patch = $Patches[$i]
    & git -C $Source apply --check $Patch
    if ($LASTEXITCODE -ne 0) { throw "Patch conflict: $Patch. Existing source preserved." }
    & git -C $Source apply $Patch
    if ($LASTEXITCODE -ne 0) { throw "Failed to apply $Patch" }
}
$BuildName = '_build_stats_windows_' + ($Generator -replace '[^A-Za-z0-9]', '_') + '_' + ($Architecture -replace '[^A-Za-z0-9]', '_')
$Build = Join-Path $Source $BuildName
# An inherited NMake default needs cl/nmake on PATH. The VS generator discovers
# the installed toolchain, including in an ordinary Actions PowerShell shell.
& cmake -S $Source -B $Build -G $Generator -A $Architecture -DENABLE_TRACING=ON
if ($LASTEXITCODE -ne 0) { throw 'CMake configure failed' }
& cmake --build $Build --target DecoderApp --config Release --parallel $Jobs
if ($LASTEXITCODE -ne 0) { throw 'DecoderApp build failed' }
$Binary = Get-ChildItem (Join-Path $Source 'bin'), $Build -Filter DecoderApp.exe -Recurse -File |
    Where-Object { $_.FullName -match '[\\/]Release[\\/]' } |
    Sort-Object LastWriteTime -Descending | Select-Object -First 1
if (-not $Binary) { throw 'Release DecoderApp.exe not found' }
$Installed = Join-Path $Destination 'DecoderApp.exe'
$PreviousPreference = $ErrorActionPreference
try {
    $ErrorActionPreference = 'Continue'
    $HelpText = (& $Binary.FullName --help 2>&1 | Out-String)
    $HelpStatus = $LASTEXITCODE
    $ChannelText = (& $Binary.FullName --TraceChannelsList 2>&1 | Out-String)
    $ChannelStatus = $LASTEXITCODE
} finally { $ErrorActionPreference = $PreviousPreference }
if ($HelpStatus -gt 1 -or $ChannelStatus -gt 1 -or $HelpText -notmatch 'VABlockSession' -or
    $ChannelText -notmatch 'D_VA_STAGE\b' -or $ChannelText -notmatch 'D_VA_SIGNALS\b' -or
    $ChannelText -notmatch 'D_VA_COMPLETE\b' -or $ChannelText -notmatch 'D_VA_BLOCK_SESSION\b' -or $ChannelText -notmatch 'D_VA_IDR_ACCESS\b') {
    throw 'Backend self-check failed: incremental block session or verified IDR access missing'
}
Copy-Item $Binary.FullName $Installed -Force
Copy-Item (Join-Path $Source 'COPYING') (Join-Path $Destination 'COPYING') -Force
$Manifest = [ordered]@{
    schema_version = '1.0'
    source_commit = $PinnedCommit
    source_url = 'https://vcgit.hhi.fraunhofer.de/jvet/VVCSoftware_VTM.git'
    configuration = 'Release'
    generator = $Generator
    architecture = $Architecture
    tracing = $true
    decoder_sha256 = (Get-FileHash $Installed -Algorithm SHA256).Hash.ToLowerInvariant()
    cmake_version = (& cmake --version | Out-String).Trim()
    patches = @($Patches | ForEach-Object {
        [ordered]@{ name = [IO.Path]::GetFileName($_); sha256 = (Get-FileHash $_ -Algorithm SHA256).Hash.ToLowerInvariant() }
    })
}
$Manifest | ConvertTo-Json -Depth 5 | Set-Content -Encoding utf8 (Join-Path $Destination 'build-manifest.json')
Write-Host "Installed: $Installed"
Write-Host 'Incremental VVC block analysis enabled; restart VideoAnalyzer.'

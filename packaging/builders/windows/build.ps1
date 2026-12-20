param(
  [switch]$Clean,
  [switch]$PostBuildOnly,
  [string]$Msys2Root = "C:\msys64"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Die([string]$Message) {
  Write-Error $Message
  exit 1
}
function Log([string]$Message) {
  $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
  Write-Host "[$ts] $Message"
}
function Assert-AsciiPath([string]$Path, [string]$Label) {
  if ($Path -match '[^\x20-\x7E]') { Die "$Label contains non-ASCII characters: $Path. Move to an ASCII-only path and retry." }
}

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = (Resolve-Path (Join-Path $ScriptDir "..\..\..")).Path
$WorkRoot = Join-Path $ScriptDir "work"
$SourceDir = Join-Path $WorkRoot "sources"
$BuildDir = Join-Path $WorkRoot "build"
$Prefix = Join-Path $WorkRoot "prefix"
$LogDir = Join-Path $WorkRoot "logs"
$StageDir = Join-Path $WorkRoot "stage-windows-x86_64"
$DestDir = Join-Path $ProjectRoot "packaging\ffmpeg\windows-x86_64"

$FFmpegVersion = "9.1"
$FFmpegArchive = "ffmpeg-$FFmpegVersion.tar.xz"
$FFmpegUrl = "https://ffmpeg.org/releases/$FFmpegArchive"
$FFmpegSigUrl = "$FFmpegUrl.asc"
$FFmpegKeyUrl = "https://ffmpeg.org/ffmpeg-devel.asc"
$FFmpegKeyFile = "ffmpeg-release-signing-key.asc"
$FFmpegSigningFingerprint = "FCF986EA15E6E293A5644F10B4322F04D67658D8"

$X264Revision = "0480cb05fa188d37ae87e8f4fd8f1aea3711f7ee"
$X264Repository = "https://code.videolan.org/videolan/x264.git"

$X265Version = "4.3"
$X265Revision = "e9b8812"
$X265Archive = "x265_$X265Version.tar.gz"
$X265Url = "https://github.com/Multicorewareinc/x265/releases/download/$X265Version/$X265Archive"
$X265Sha256 = "83c53e4c8bbb8f1e33ed59e10a7d621d1d7801ca853910c3eb41f038b8ffb121"

if ([Environment]::Is64BitOperatingSystem -eq $false) { Die "Windows x64 is required." }
$arch = $env:PROCESSOR_ARCHITECTURE
if ($arch -ne "AMD64" -and $env:PROCESSOR_ARCHITEW6432 -ne "AMD64") {
  if (-not ([Environment]::Is64BitProcess -eq $false -and [Environment]::Is64BitOperatingSystem)) {
    Die "Windows x86_64 is required; detected PROCESSOR_ARCHITECTURE=$arch."
  }
  Log "Warning: running 32-bit PowerShell on 64-bit Windows; build will target x64 via MSYS2 UCRT64."
}

foreach ($p in @($ScriptDir,$ProjectRoot,$WorkRoot,$DestDir)) { Assert-AsciiPath $p "Build path" }
if ($env:TEMP -and ($env:TEMP -match '[^\x20-\x7E]')) { Die "TEMP contains non-ASCII characters: $($env:TEMP)" }

$Bash = Join-Path $Msys2Root "usr\bin\bash.exe"
if (!(Test-Path -LiteralPath $Bash)) {
  Die @"
MSYS2 bash not found at $Bash.
Install MSYS2 (https://www.msys2.org/) and then install required packages in an MSYS2 UCRT64 shell:
  pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-cmake mingw-w64-ucrt-x86_64-nasm mingw-w64-ucrt-x86_64-pkgconf mingw-w64-ucrt-x86_64-make make git curl tar xz p7zip
Then rerun this script (optionally: -Msys2Root C:\msys64).
"@
}

$workReal = [IO.Path]::GetFullPath($WorkRoot)
$expectedWork = [IO.Path]::GetFullPath((Join-Path $ScriptDir "work"))
if ($workReal.TrimEnd('\') -ne $expectedWork.TrimEnd('\')) { Die "Unsafe builder work path." }

$destReal = [IO.Path]::GetFullPath($DestDir)
$expectedDest = [IO.Path]::GetFullPath((Join-Path $ProjectRoot "packaging\ffmpeg\windows-x86_64"))
if ($destReal.TrimEnd('\') -ne $expectedDest.TrimEnd('\')) { Die "Unsafe output path: $DestDir" }
if (Test-Path -LiteralPath $DestDir) {
  $destItem = Get-Item -LiteralPath $DestDir -Force
  if ($destItem.Attributes -band [IO.FileAttributes]::ReparsePoint) { Die "Refusing symlinked output directory: $DestDir" }
  if (!(Test-Path -LiteralPath $DestDir -PathType Container)) { Die "Output path exists and is not a directory: $DestDir" }
  if (Get-ChildItem -LiteralPath $DestDir -Force | Select-Object -First 1) { Die "Refusing to overwrite non-empty output directory: $DestDir" }
}

if ($PostBuildOnly) {
  if ($Clean) { Die "-PostBuildOnly cannot be combined with -Clean (post-build mode must not delete work/stage/build/sources)." }
  foreach ($p in @($SourceDir,$BuildDir,$Prefix,$LogDir,$StageDir)) {
    if (Test-Path -LiteralPath $p) {
      $item = Get-Item -LiteralPath $p -Force
      if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { Die "Builder directory must not be a symlink/reparse point: $p" }
      if (!(Test-Path -LiteralPath $p -PathType Container)) { Die "Builder path is not a directory: $p" }
    }
  }
  if (!(Test-Path -LiteralPath $StageDir -PathType Container)) { Die "Post-build mode requires existing stage directory: $StageDir" }
  Log "Post-build-only mode: will NOT compile, download, clean, or overwrite existing staged binaries. Using existing artifacts in $StageDir"
} else {
  if ($Clean) {
    foreach ($p in @($BuildDir,$LogDir,$StageDir)) {
      if (Test-Path -LiteralPath $p) {
        $item = Get-Item -LiteralPath $p -Force
        if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { Die "Refusing to clean symlink/reparse point: $p" }
        Remove-Item -LiteralPath $p -Recurse -Force
      }
    }
  }

  foreach ($p in @($BuildDir,$StageDir)) {
    if (Test-Path -LiteralPath $p) {
      $item = Get-Item -LiteralPath $p -Force
      if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { Die "Refusing to clean symlink/reparse point: $p" }
      Remove-Item -LiteralPath $p -Recurse -Force
    }
  }

  foreach ($p in @($SourceDir,$BuildDir,$Prefix,$LogDir,$StageDir)) {
    if (Test-Path -LiteralPath $p) {
      $item = Get-Item -LiteralPath $p -Force
      if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { Die "Builder directory must not be a symlink/reparse point: $p" }
      if (!(Test-Path -LiteralPath $p -PathType Container)) { Die "Builder path is not a directory: $p" }
    } else {
      New-Item -ItemType Directory -Force -Path $p | Out-Null
    }
  }
}

$stamp = (Get-Date).ToUniversalTime().ToString("yyyyMMddTHHmmssZ")
$BuildLog = Join-Path $LogDir "build-$stamp-$PID.log"
"[$((Get-Date).ToUniversalTime().ToString('o'))] Build log started" | Out-File -FilePath $BuildLog -Encoding utf8
Log "Project root: $ProjectRoot"
Log "Build log: $BuildLog"
"Project root: $ProjectRoot" | Tee-Object -FilePath $BuildLog -Append | Out-Null
"MSYS2 root: $Msys2Root" | Tee-Object -FilePath $BuildLog -Append | Out-Null

function Get-Sha256([string]$Path) {
  return (Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash.ToLowerInvariant()
}
function Download-File([string]$Url, [string]$Dest) {
  if (Test-Path -LiteralPath $Dest) {
    $item = Get-Item -LiteralPath $Dest -Force
    if ($item.Attributes -band [IO.FileAttributes]::ReparsePoint) { Die "Refusing symlinked download path: $Dest" }
    if ($item.Length -gt 0) { Log "Using existing download: $Dest"; return }
  }
  $part = "$Dest.part"
  if (Test-Path -LiteralPath $part) { Remove-Item -LiteralPath $part -Force }
  Log "Downloading pinned source: $Url"
  Invoke-WebRequest -Uri $Url -OutFile $part -UseBasicParsing
  Move-Item -LiteralPath $part -Destination $Dest
}
function To-MsysPath([string]$WinPath) {
  $p = [IO.Path]::GetFullPath($WinPath)
  $drive = $p.Substring(0,1).ToLowerInvariant()
  $rest = $p.Substring(2).Replace('\','/')
  return "/$drive$rest"
}
function Invoke-MsysBashScript([string]$Command, [string]$FailMessage) {
  # Execute Bash via a temporary LF-only script file to avoid fragile inline quoting
  # and CRLF/newline issues when passing multi-line commands through bash -lc.
  $env:MSYSTEM = "UCRT64"
  $env:CHERE_INVOKING = "1"
  $scriptName = "_cmd_$([Guid]::NewGuid().ToString('N')).sh"
  $scriptPath = Join-Path $WorkRoot $scriptName
  $scriptBody = (@(
    '#!/usr/bin/env bash'
    'export MSYSTEM=UCRT64'
    'export PATH=/ucrt64/bin:/usr/bin:$PATH'
    'set -Eeuo pipefail'
    $Command
  ) -join "`n")
  $scriptBody = $scriptBody.Replace("`r`n", "`n").Replace("`r", "`n") + "`n"
  $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
  [System.IO.File]::WriteAllText($scriptPath, $scriptBody, $utf8NoBom)
  $msysScript = To-MsysPath $scriptPath
  $prevEAP = $ErrorActionPreference
  $prevNative = $null
  $hasNativePref = $null -ne (Get-Variable -Name PSNativeCommandUseErrorActionPreference -Scope Global -ErrorAction SilentlyContinue)
  if ($hasNativePref) { $prevNative = $global:PSNativeCommandUseErrorActionPreference; $global:PSNativeCommandUseErrorActionPreference = $false }
  $ErrorActionPreference = 'Continue'
  $keepScript = $false
  try {
    # Syntax-check the generated script before execution so quoting/escaping errors
    # fail early with a clear message (and the script is preserved for diagnosis).
    $syntaxOut = & $Bash --noprofile --norc -n $msysScript 2>&1 | ForEach-Object { $_.ToString() }
    $syntaxCode = $LASTEXITCODE
    $syntaxLines = @($syntaxOut)
    foreach ($line in $syntaxLines) { $line | Tee-Object -FilePath $BuildLog -Append | Out-Host }
    if ($syntaxCode -ne 0) {
      $keepScript = $true
      Die "$FailMessage (generated Bash script failed syntax check, exit $syntaxCode). Script preserved at: $scriptPath. See $BuildLog"
    }

    # Run the script file directly (no inline command quoting). stderr is logged but
    # does NOT fail the step by itself; only a real non-zero exit code fails.
    $output = & $Bash --noprofile --norc $msysScript 2>&1 | ForEach-Object { $_.ToString() }
    $code = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $prevEAP
    if ($hasNativePref) { $global:PSNativeCommandUseErrorActionPreference = $prevNative }
    if (-not $keepScript) { Remove-Item -LiteralPath $scriptPath -Force -ErrorAction SilentlyContinue }
  }
  $lines = @($output)
  foreach ($line in $lines) { $line | Tee-Object -FilePath $BuildLog -Append | Out-Host }
  if ($code -ne 0) { Die "$FailMessage (exit $code). See $BuildLog" }
  return ,$lines
}

function Invoke-MsysBash([string]$Command, [string]$FailMessage) {
  [void](Invoke-MsysBashScript -Command $Command -FailMessage $FailMessage)
}

function Invoke-MsysBashCapture([string]$Command, [string]$FailMessage) {
  return ,(Invoke-MsysBashScript -Command $Command -FailMessage $FailMessage)
}

$msysSource = To-MsysPath $SourceDir
$msysWork = To-MsysPath $WorkRoot

if ($PostBuildOnly) {
  Log "Checking MSYS2 runtime tools required for post-build verification (ldd/tool versions)..."
  $checkCmd = @'
for t in ldd gcc g++ cmake nasm pkg-config make git curl gpg python3; do command -v "$t" >/dev/null || { echo "MISSING:$t"; exit 2; }; done
echo TOOLCHAIN_OK
'@
  Invoke-MsysBash $checkCmd "Missing MSYS2/UCRT64 tools required for post-build verification. Install: pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-cmake mingw-w64-ucrt-x86_64-nasm mingw-w64-ucrt-x86_64-pkgconf mingw-w64-ucrt-x86_64-make make git curl tar xz p7zip"

  $ffmpegArchivePath = Join-Path $SourceDir $FFmpegArchive
  $ffmpegSigPath = Join-Path $SourceDir "$FFmpegArchive.asc"
  $ffmpegKeyPath = Join-Path $SourceDir $FFmpegKeyFile
  $x265ArchivePath = Join-Path $SourceDir $X265Archive
  $x264ArchivePath = Join-Path $SourceDir "x264-$X264Revision.tar.gz"
  foreach ($req in @($ffmpegArchivePath,$ffmpegSigPath,$ffmpegKeyPath,$x265ArchivePath,$x264ArchivePath)) {
    if (!(Test-Path -LiteralPath $req)) { Die "Post-build mode requires existing source artifact (missing): $req. Do not re-run full build in this mode; restore the missing file or run a normal build." }
  }

  $msysSource2 = $msysSource
  $msysWork2 = $msysWork
  $verifySourcesCmd = @"
SRC='$msysSource2'
WORK='$msysWork2'
export GNUPGHOME="`$WORK/gnupg"
mkdir -p "`$GNUPGHOME"; chmod 700 "`$GNUPGHOME"
gpg --batch --import "`$SRC/$FFmpegKeyFile"
actual=`$(gpg --batch --with-colons --fingerprint '$FFmpegSigningFingerprint' | awk -F: '`$1=="fpr"{print toupper(`$10); exit}')
[ "`$actual" = '$FFmpegSigningFingerprint' ] || { echo "FFmpeg key fingerprint mismatch: `$actual"; exit 1; }
gpg --batch --verify "`$SRC/$FFmpegArchive.asc" "`$SRC/$FFmpegArchive"
ffmpeg_sha=`$(sha256sum "`$SRC/$FFmpegArchive" | awk '{print `$1}')
echo "FFMPEG_SHA256=`$ffmpeg_sha"
actual_x265=`$(sha256sum "`$SRC/$X265Archive" | awk '{print `$1}')
[ "`$actual_x265" = '$X265Sha256' ] || { echo "x265 SHA-256 mismatch: `$actual_x265"; exit 1; }
echo "X265_SHA256=`$actual_x265"
actual_x264=`$(sha256sum "`$SRC/x264-$X264Revision.tar.gz" | awk '{print `$1}')
echo "X264_SHA256=`$actual_x264"
"@
  $verifyOut = Invoke-MsysBashCapture $verifySourcesCmd "Source verification failed (FFmpeg GPG signature / SHA-256 verification must pass)"
  $ffmpegSha = (($verifyOut | ForEach-Object { $_.ToString() }) | Where-Object { $_ -match '^FFMPEG_SHA256=' } | Select-Object -Last 1) -replace '^FFMPEG_SHA256=',''
  $x265ShaActual = (($verifyOut | ForEach-Object { $_.ToString() }) | Where-Object { $_ -match '^X265_SHA256=' } | Select-Object -Last 1) -replace '^X265_SHA256=',''
  $x264Sha = (($verifyOut | ForEach-Object { $_.ToString() }) | Where-Object { $_ -match '^X264_SHA256=' } | Select-Object -Last 1) -replace '^X264_SHA256=',''
  if (!$ffmpegSha -or !$x265ShaActual -or !$x264Sha) { Die "Could not determine source archive SHA-256 values from verification output." }
  Log "Verified existing source archives (FFmpeg signature + SHA-256 checks passed)"
} else {
  Log "Checking MSYS2 UCRT64 toolchain..."
  $checkCmd = @'
for t in gcc g++ make cmake nasm pkg-config git curl gpg tar xz sha256sum python3; do command -v "$t" >/dev/null || { echo "MISSING:$t"; exit 2; }; done
for t in gcc g++ gcc-ar gcc-ranlib; do
  p="$(command -v "$t")"
  case "$p" in
    /ucrt64/bin/*) ;;
    *) echo "WRONG_TOOLCHAIN:$t=$p"; exit 3 ;;
  esac
done
echo TOOLCHAIN_OK
'@
  Invoke-MsysBash $checkCmd "Missing or wrong MSYS2/UCRT64 tools. Expected gcc/g++/gcc-ar/gcc-ranlib from /ucrt64/bin; if MSYS2 is installed outside C:\msys64, pass -Msys2Root <path>. Install: pacman -S --needed --noconfirm mingw-w64-ucrt-x86_64-gcc mingw-w64-ucrt-x86_64-cmake mingw-w64-ucrt-x86_64-nasm mingw-w64-ucrt-x86_64-pkgconf mingw-w64-ucrt-x86_64-make make git curl tar xz p7zip"

  Download-File $FFmpegUrl (Join-Path $SourceDir $FFmpegArchive)
  Download-File $FFmpegSigUrl (Join-Path $SourceDir "$FFmpegArchive.asc")
  Download-File $FFmpegKeyUrl (Join-Path $SourceDir $FFmpegKeyFile)
  Download-File $X265Url (Join-Path $SourceDir $X265Archive)

  $verifySourcesCmd = @"
SRC='$msysSource'
WORK='$msysWork'
export GNUPGHOME="`$WORK/gnupg"
mkdir -p "`$GNUPGHOME"; chmod 700 "`$GNUPGHOME"
gpg --batch --import "`$SRC/$FFmpegKeyFile"
actual=`$(gpg --batch --with-colons --fingerprint '$FFmpegSigningFingerprint' | awk -F: '`$1=="fpr"{print toupper(`$10); exit}')
[ "`$actual" = '$FFmpegSigningFingerprint' ] || { echo "FFmpeg key fingerprint mismatch: `$actual"; exit 1; }
gpg --batch --verify "`$SRC/$FFmpegArchive.asc" "`$SRC/$FFmpegArchive"
ffmpeg_sha=`$(sha256sum "`$SRC/$FFmpegArchive" | awk '{print `$1}')
echo "FFMPEG_SHA256=`$ffmpeg_sha"
actual_x265=`$(sha256sum "`$SRC/$X265Archive" | awk '{print `$1}')
[ "`$actual_x265" = '$X265Sha256' ] || { echo "x265 SHA-256 mismatch: `$actual_x265"; exit 1; }
echo "X265_SHA256=`$actual_x265"
"@
  $verifyOut = Invoke-MsysBashCapture $verifySourcesCmd "Source verification failed (FFmpeg GPG signature / SHA-256 verification must pass)"
  $ffmpegSha = (($verifyOut | ForEach-Object { $_.ToString() }) | Where-Object { $_ -match '^FFMPEG_SHA256=' } | Select-Object -Last 1) -replace '^FFMPEG_SHA256=',''
  $x265ShaActual = (($verifyOut | ForEach-Object { $_.ToString() }) | Where-Object { $_ -match '^X265_SHA256=' } | Select-Object -Last 1) -replace '^X265_SHA256=',''
  if (!$ffmpegSha) { Die "Could not determine FFmpeg archive SHA-256 from verification output." }
  Log "Verified FFmpeg 9.1 signature; SHA-256: $ffmpegSha"
  Log "Verified x265 $X265Version SHA-256: $x265ShaActual"

  $x264Checkout = Join-Path $SourceDir "x264-$X264Revision"
  $x264ArchivePath = Join-Path $SourceDir "x264-$X264Revision.tar.gz"
  $msysX264Checkout = To-MsysPath $x264Checkout
  $msysX264Archive = To-MsysPath $x264ArchivePath
  $x264Cmd = @"
set -Eeuo pipefail
CO='$msysX264Checkout'
ARCHIVE='$msysX264Archive'
REPO='$X264Repository'
REV='$X264Revision'
if [ -L "`$CO" ]; then echo 'Refusing symlinked x264 checkout'; exit 1; fi
if [ -e "`$CO" ] && [ ! -d "`$CO/.git" ]; then echo 'Unexpected x264 checkout path'; exit 1; fi
if [ ! -d "`$CO/.git" ]; then
  mkdir -p "`$CO"
  git -C "`$CO" init
  git -C "`$CO" remote add origin "`$REPO"
fi
origin_url=`$(git -C "`$CO" remote get-url origin 2>/dev/null || true)
[ "`$origin_url" = "`$REPO" ] || { echo "Unexpected x264 origin: `$origin_url"; exit 1; }
if [ "`$(git -C "`$CO" rev-parse HEAD 2>/dev/null || true)" != "`$REV" ]; then
  git -C "`$CO" fetch --no-tags --depth=1 origin "`$REV"
  git -C "`$CO" checkout --detach FETCH_HEAD
fi
git -C "`$CO" diff --quiet --exit-code || { echo 'Pinned x264 checkout has local modifications'; exit 1; }
actual=`$(git -C "`$CO" rev-parse HEAD)
[ "`$actual" = "`$REV" ] || { echo "x264 revision mismatch: `$actual"; exit 1; }
tmp="`$ARCHIVE.expected.tar.gz"
[ ! -L "`$tmp" ] || { echo 'Refusing symlinked temp archive'; exit 1; }
git -C "`$CO" archive --format=tar.gz --prefix="x264-`$REV/" "`$REV" > "`$tmp"
expected=`$(sha256sum "`$tmp" | awk '{print `$1}')
if [ -s "`$ARCHIVE" ]; then
  actual_arch=`$(sha256sum "`$ARCHIVE" | awk '{print `$1}')
  [ "`$actual_arch" = "`$expected" ] || { echo "Existing x264 archive hash mismatch"; exit 1; }
  rm -f -- "`$tmp"
else
  mv -- "`$tmp" "`$ARCHIVE"
fi
echo "X264_SHA256=`$expected"
"@
  $x264Out = Invoke-MsysBashCapture $x264Cmd "x264 source preparation failed"
  $x264Sha = (($x264Out | ForEach-Object { $_.ToString() }) | Where-Object { $_ -match '^X264_SHA256=' } | Select-Object -Last 1) -replace '^X264_SHA256=',''
  if (!$x264Sha) { Die "Could not determine x264 archive SHA-256." }
  Log "Verified x264 $X264Revision SHA-256: $x264Sha"
}

$msysBuild = To-MsysPath $BuildDir
$msysPrefix = To-MsysPath $Prefix
$msysStage = To-MsysPath $StageDir
$ffmpegSrcName = "ffmpeg-$FFmpegVersion"
$x264SrcName = "x264-$X264Revision"
$x265SrcName = "x265-$X265Version"

if ($PostBuildOnly) {
  Log "Post-build mode: validating existing staged binaries/runtime artifacts (no compile/download/clean)."
  $ffmpegExe = Join-Path $StageDir "ffmpeg.exe"
  $ffprobeExe = Join-Path $StageDir "ffprobe.exe"
  if (!(Test-Path -LiteralPath $ffmpegExe)) { Die "Post-build mode requires existing staged ffmpeg.exe: $ffmpegExe" }
  if (!(Test-Path -LiteralPath $ffprobeExe)) { Die "Post-build mode requires existing staged ffprobe.exe: $ffprobeExe" }
  # Ensure no unexpected pre-existing metadata is published accidentally; stage metadata is regenerated below.
  $existingMeta = Join-Path $StageDir "BUILD_INFO.json"
  if (Test-Path -LiteralPath $existingMeta) {
    Log "Found existing stage BUILD_INFO.json; it will be replaced with freshly generated metadata after verification inputs are collected."
  }
  # LICENSES.txt is required for distribution; if missing in stage but present in dest we do not copy it silently.
  $stageLic = Join-Path $StageDir "LICENSES.txt"
  $buildFfmpegLicense = Join-Path $BuildDir "$ffmpegSrcName/COPYING.GPLv2"
  $buildX264License = Join-Path $BuildDir "$x264SrcName/COPYING"
  $buildX265License = Join-Path $BuildDir "$x265SrcName/COPYING"
  if (!(Test-Path -LiteralPath $stageLic)) {
    if ((Test-Path -LiteralPath $buildFfmpegLicense) -and (Test-Path -LiteralPath $buildX264License) -and (Test-Path -LiteralPath $buildX265License)) {
      Log "LICENSES.txt missing in stage; regenerating from existing build/source license files (no recompilation)."
      $licenseText = @()
      $licenseText += 'HexGlitcher Evolution bundled FFmpeg components'
      $licenseText += "FFmpeg $FFmpegVersion; x264 $X264Revision; x265 $X265Version ($X265Revision). GPL build; no --enable-nonfree."
      $licenseText += ''
      foreach ($lic in @($buildFfmpegLicense,$buildX264License,$buildX265License)) {
        $licName = (Split-Path -Leaf (Split-Path -Parent $lic)) + '/' + (Split-Path -Leaf $lic)
        $licenseText += ''
        $licenseText += "===== $licName ====="
        $licenseText += (Get-Content -LiteralPath $lic -Raw)
      }
      $licenseText += ''
      $licenseText += 'Patent notice: H.264 and HEVC implementations may be subject to patent claims. This build does not establish patent clearance.'
      ($licenseText -join "`n") | Out-File -FilePath $stageLic -Encoding utf8
    } else {
      Die "Post-build mode requires LICENSES.txt in stage or existing license source files in build dirs. Missing: $stageLic"
    }
  }
} else {
$buildCmd = @"
set -Eeuo pipefail
export PATH=/ucrt64/bin:/usr/bin:`$PATH
SRC='$msysSource'
BUILD='$msysBuild'
PREFIX='$msysPrefix'
STAGE='$msysStage'
JOBS=`$(nproc)
mkdir -p "`$BUILD/$ffmpegSrcName" "`$BUILD/$x264SrcName" "`$BUILD/$x265SrcName" "`$PREFIX/lib/pkgconfig" "`$PREFIX/include" "`$STAGE"

tar -xJf "`$SRC/$FFmpegArchive" -C "`$BUILD/$ffmpegSrcName" --strip-components=1
tar -xzf "`$SRC/x264-$X264Revision.tar.gz" -C "`$BUILD/$x264SrcName" --strip-components=1
tar -xzf "`$SRC/$X265Archive" -C "`$BUILD/$x265SrcName" --strip-components=1

PKG_CONFIG=`$(command -v pkg-config)
export PKG_CONFIG
export PKG_CONFIG_PATH="`$PREFIX/lib/pkgconfig:`$PREFIX/lib64/pkgconfig"
unset PKG_CONFIG_LIBDIR PKG_CONFIG_SYSROOT_DIR

if [ -s "`$PREFIX/lib/pkgconfig/x264.pc" ] && [ -s "`$PREFIX/lib/libx264.a" ] && \
   [ -s "`$PREFIX/lib/pkgconfig/x265.pc" ] && [ -s "`$PREFIX/lib/libx265.a" ]; then
  x264v=`$("`$PKG_CONFIG" --modversion x264 || true)
  x265v=`$("`$PKG_CONFIG" --modversion x265 || true)
  echo "Found existing codec prefix: x264=`$x264v x265=`$x265v"
  [[ "`$x264v" == 0.165* ]] || { echo "Unexpected x264 version in prefix: `$x264v"; exit 1; }
  [ "`$x265v" = '$X265Version' ] || { echo "Unexpected x265 version in prefix: `$x265v"; exit 1; }
  "`$PKG_CONFIG" --static --exists x264
  "`$PKG_CONFIG" --static --exists x265
  echo "Reusing existing x264/x265 prefix"
else
  count=0
  for p in "`$PREFIX/lib/pkgconfig/x264.pc" "`$PREFIX/lib/libx264.a" "`$PREFIX/lib/pkgconfig/x265.pc" "`$PREFIX/lib/libx265.a"; do [ -e "`$p" ] && count=`$((count+1)); done
  [ "`$count" -eq 0 ] || { echo "Incomplete x264/x265 prefix; inspect manually."; exit 1; }

  echo "Building static x264..."
  (cd "`$BUILD/$x264SrcName" && ./configure --prefix="`$PREFIX" --enable-static --disable-shared --disable-cli --enable-pic --disable-opencl --bit-depth=8 --chroma-format=all && make -j"`$JOBS" && make install)

  echo "Building static x265..."
  cmake -S "`$BUILD/$x265SrcName/source" -B "`$BUILD/x265-build" -G "MSYS Makefiles" -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="`$PREFIX" -DENABLE_SHARED=OFF -DENABLE_CLI=OFF -DENABLE_LIBNUMA=OFF -DENABLE_ASSEMBLY=ON
  cmake --build "`$BUILD/x265-build" --parallel "`$JOBS"
  cmake --install "`$BUILD/x265-build"
fi

"`$PKG_CONFIG" --static --exists x264
"`$PKG_CONFIG" --static --exists x265

echo "Configuring FFmpeg..."
cd "`$BUILD/$ffmpegSrcName"
./configure \
  --prefix="`$PREFIX" \
  --pkg-config="`$PKG_CONFIG" \
  --target-os=mingw64 \
  --arch=x86_64 \
  --enable-gpl \
  --enable-static \
  --disable-shared \
  --pkg-config-flags=--static \
  --extra-ldflags='-static-libgcc -static-libstdc++' \
  --disable-autodetect \
  --disable-network \
  --disable-ffplay \
  --disable-doc \
  --disable-debug \
  --enable-ffmpeg \
  --enable-ffprobe \
  --disable-encoders \
  --enable-encoder=libx264 \
  --enable-encoder=libx265 \
  --enable-encoder=mpeg4 \
  --enable-encoder=aac \
  --enable-libx264 \
  --enable-libx265 \
  --enable-decoder=rawvideo \
  --disable-protocols \
  --enable-protocol=file \
  --enable-protocol=pipe \
  --enable-demuxer=mov \
  --enable-demuxer=avi \
  --enable-demuxer=matroska \
  --enable-demuxer=mpegps \
  --disable-muxers \
  --enable-muxer=mp4 \
  --enable-muxer=mov \
  --enable-muxer=null

make -j"`$JOBS"
make install DESTDIR="`$BUILD/ffmpeg-install"

INSTALLED="`$BUILD/ffmpeg-install`$PREFIX/bin"
test -x "`$INSTALLED/ffmpeg.exe" || { echo 'ffmpeg.exe missing'; exit 1; }
test -x "`$INSTALLED/ffprobe.exe" || { echo 'ffprobe.exe missing'; exit 1; }
install -m 755 "`$INSTALLED/ffmpeg.exe" "`$STAGE/ffmpeg.exe"
install -m 755 "`$INSTALLED/ffprobe.exe" "`$STAGE/ffprobe.exe"

copy_dep() {
  local bin="`$1"
  ldd "`$bin" 2>/dev/null | awk '/=>/ {print `$3}' | while read -r dep; do
    [ -n "`$dep" ] || continue
    case "`$dep" in
      /ucrt64/bin/*|/mingw64/bin/*|/usr/bin/*) : ;;
      *) continue ;;
    esac
    base=`$(basename "`$dep")
    case "`$(echo "`$base" | tr 'A-Z' 'a-z')" in
      kernel32.dll|user32.dll|advapi32.dll|bcrypt.dll|ole32.dll|oleaut32.dll|shell32.dll|shlwapi.dll|ws2_32.dll|secur32.dll|crypt32.dll|gdi32.dll|comdlg32.dll|imm32.dll|winmm.dll|avrt.dll|uuid.dll|ntdll.dll|msvcrt.dll|ucrtbase.dll|api-ms-*|ext-ms-*) continue ;;
      libav*.dll|libsw*.dll|libpostproc*.dll|avcodec*.dll|avformat*.dll|avutil*.dll|avfilter*.dll|avdevice*.dll|swresample*.dll|swscale*.dll|postproc*.dll) echo "Unexpected FFmpeg shared DLL dependency: `$base"; exit 1 ;;
    esac
    if [ ! -e "`$STAGE/`$base" ]; then
      cp -f "`$dep" "`$STAGE/`$base"
      echo "BUNDLED_DLL=`$base"
    fi
  done
}
copy_dep "`$STAGE/ffmpeg.exe"
copy_dep "`$STAGE/ffprobe.exe"
for pass in 1 2 3; do
  for dll in "`$STAGE"/*.dll; do
    [ -e "`$dll" ] || break
    copy_dep "`$dll"
  done
done

{
  printf 'HexGlitcher Evolution bundled FFmpeg components\n'
  printf 'FFmpeg %s; x264 %s; x265 %s. GPL build; no --enable-nonfree.\n\n' '$FFmpegVersion' '$X264Revision' '$X265Version ($X265Revision)'
  for lic in "`$BUILD/$ffmpegSrcName/COPYING.GPLv2" "`$BUILD/$x264SrcName/COPYING" "`$BUILD/$x265SrcName/COPYING"; do
    [ -s "`$lic" ] || { echo "Missing license: `$lic"; exit 1; }
    lic_name="`$(basename "`$(dirname "`$lic")")/`$(basename "`$lic")"
    printf '\n\n===== %s =====\n' "`$lic_name"
    cat "`$lic"
  done
  printf '\n\nPatent notice: H.264 and HEVC implementations may be subject to patent claims. This build does not establish patent clearance.\n'
} > "`$STAGE/LICENSES.txt"

echo "BUILD_DONE"
"@

Log "Building FFmpeg/x264/x265 via MSYS2 UCRT64 (this can take a while)..."
Invoke-MsysBash $buildCmd "FFmpeg build failed"
}

function Get-RuntimeDeps([string]$BinaryPath) {
  $msysBin = To-MsysPath $BinaryPath
  $cmd = "ldd '$msysBin'"
  $out = Invoke-MsysBashCapture $cmd "ldd failed for $BinaryPath"
  $lines = @($out | Where-Object { $_ -and $_.ToString().Trim() -ne '' } | ForEach-Object { $_.ToString().TrimEnd() })
  $deps = @()
  foreach ($line in $lines) {
    $t = $line.Trim()
    if (!$t) { continue }
    if ($t -match '^\s*([^\s]+)\s+=>\s+([^\s]+)\s+\(0x[0-9a-fA-F]+\)\s*$') {
      $name = $Matches[1]; $path = $Matches[2]
      if ($path -eq 'not') { Die "Unresolved runtime dependency for ${BinaryPath}: $t" }
      $pLower = $path.ToLowerInvariant()
      $windowsSystem = $pLower -match '^/c/windows/' -or $pLower -match '^[a-z]:/windows/'
      $msysRuntime = $pLower -match '^/ucrt64/bin/' -or $pLower -match '^/mingw64/bin/' -or $pLower -match '^/usr/bin/'
      $stageMsys = (To-MsysPath $StageDir).ToLowerInvariant()
      $stageDep = $pLower.StartsWith($stageMsys)
      $kind = if ($windowsSystem) { 'windows-system' } elseif ($stageDep -or $msysRuntime) { 'bundled-runtime' } else { 'shared-runtime' }
      $deps += [ordered]@{ name = $name; path = $path; kind = $kind }
    } elseif ($t -match '^\s*([^\s].*?)\s+\(0x[0-9a-fA-F]+\)\s*$') {
      $path = $Matches[1].Trim()
      $name = Split-Path -Leaf $path
      $pLower = $path.ToLowerInvariant()
      $kind = if ($pLower -match '/c/windows/' -or $pLower -match '^[a-z]:/windows/') { 'windows-system' } else { 'shared-runtime' }
      $deps += [ordered]@{ name = $name; path = $path; kind = $kind }
    } else {
      Die "Could not parse ldd output line for ${BinaryPath}: $t"
    }
  }
  return [pscustomobject]@{ Lines = @($lines); Deps = @($deps) }
}

$ffmpegExe = Join-Path $StageDir "ffmpeg.exe"
$ffprobeExe = Join-Path $StageDir "ffprobe.exe"
if (!(Test-Path -LiteralPath $ffmpegExe)) { Die "Missing staged ffmpeg.exe" }
if (!(Test-Path -LiteralPath $ffprobeExe)) { Die "Missing staged ffprobe.exe" }

$ffmpegDepInfo = Get-RuntimeDeps $ffmpegExe
$ffprobeDepInfo = Get-RuntimeDeps $ffprobeExe
$ffmpegLddLines = @($ffmpegDepInfo.Lines)
$ffmpegDeps = @($ffmpegDepInfo.Deps)
$ffprobeLddLines = @($ffprobeDepInfo.Lines)
$ffprobeDeps = @($ffprobeDepInfo.Deps)

function Assert-DepsOk([string]$BinaryName, [object[]]$Deps) {
  foreach ($d in $Deps) {
    $n = [string]$d.name
    $nl = $n.ToLowerInvariant()
    if ($nl -match '^(lib)?(x264|x265|avcodec|avformat|avutil|avfilter|avdevice|swresample|swscale|postproc)(-|\.|$)') {
      Die "$BinaryName has unexpected FFmpeg/codec DLL dependency: $n"
    }
    if ($d.kind -ne 'windows-system') {
      $bundled = Join-Path $StageDir $n
      if (!(Test-Path -LiteralPath $bundled)) {
        Die "$BinaryName depends on non-system runtime '$n' but it was not bundled in stage: $($d.path)"
      }
    }
  }
}
Assert-DepsOk "ffmpeg.exe" $ffmpegDeps
Assert-DepsOk "ffprobe.exe" $ffprobeDeps

$ffmpegHash = Get-Sha256 $ffmpegExe
$ffprobeHash = Get-Sha256 $ffprobeExe

function Invoke-Native([string]$File, [string[]]$Arguments, [string]$FailMessage) {
  # Native tools (ffmpeg/ffprobe) often write normal diagnostics to stderr.
  # In PS5.1 with $ErrorActionPreference=Stop that becomes a NativeCommandError
  # record even when the command succeeds. Capture output, then check exit code.
  $prevEAP = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $output = & $File @Arguments 2>&1 | ForEach-Object { $_.ToString() }
    $code = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $prevEAP
  }
  $lines = @($output)
  foreach ($line in $lines) { $line | Tee-Object -FilePath $BuildLog -Append | Out-Host }
  if ($code -ne 0) { Die "$FailMessage (exit $code). See $BuildLog" }
  return ,$lines
}

$ffVersionOut = Invoke-Native $ffmpegExe @('-version') "ffmpeg.exe -version failed"
$ffVersionLine = ($ffVersionOut | Select-Object -First 1)
if ($ffVersionLine -notmatch [regex]::Escape("ffmpeg version $FFmpegVersion")) { Die "Unexpected FFmpeg version output: $ffVersionLine" }
$buildconfOut = Invoke-Native $ffmpegExe @('-buildconf') "ffmpeg.exe -buildconf failed"
$encodersOut = Invoke-Native $ffmpegExe @('-hide_banner','-encoders') "ffmpeg.exe -encoders failed"
foreach ($enc in @('libx264','libx265','mpeg4','aac')) {
  if (-not ($encodersOut | Where-Object { $_ -match "\s$([regex]::Escape($enc))(\s|$)" })) { Die "Missing required encoder: $enc" }
}
if (($buildconfOut -join "`n") -match '--enable-nonfree') { Die "Refusing build containing --enable-nonfree" }

function MsysVer([string]$cmd) {
  $prevEAP = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $o = Invoke-MsysBashCapture $cmd "Failed to query tool version: $cmd"
  } finally {
    $ErrorActionPreference = $prevEAP
  }
  return (($o | Select-Object -First 1) -as [string])
}

$configArgs = @(
  "--target-os=mingw64","--arch=x86_64",
  "--enable-gpl","--enable-static","--disable-shared","--pkg-config-flags=--static",
  "--extra-ldflags=-static-libgcc -static-libstdc++",
  "--disable-autodetect","--disable-network","--disable-ffplay","--disable-doc","--disable-debug",
  "--enable-ffmpeg","--enable-ffprobe",
  "--disable-encoders","--enable-encoder=libx264","--enable-encoder=libx265","--enable-encoder=mpeg4","--enable-encoder=aac",
  "--enable-libx264","--enable-libx265","--enable-decoder=rawvideo",
  "--disable-protocols","--enable-protocol=file","--enable-protocol=pipe",
  "--enable-demuxer=mov","--enable-demuxer=avi","--enable-demuxer=matroska","--enable-demuxer=mpegps",
  "--disable-muxers","--enable-muxer=mp4","--enable-muxer=mov","--enable-muxer=null"
)

$metadata = [ordered]@{
  target = "windows-x86_64"
  ffmpeg_version = $FFmpegVersion
  source = "Official FFmpeg release archive ffmpeg-9.1.tar.xz with verified detached PGP signature"
  license = "GPL-2.0-or-later (FFmpeg GPL build with x264/x265)"
  ffmpeg_revision = "n$FFmpegVersion"
  ffmpeg_release_version_output = $ffVersionLine
  ffmpeg_signing_key_fingerprint = $FFmpegSigningFingerprint
  x264_revision = $X264Revision
  x265_version = $X265Version
  x265_revision = $X265Revision
  source_archive_sha256 = [ordered]@{
    "ffmpeg-9.1.tar.xz" = $ffmpegSha
    "x264-pinned-git-archive.tar.gz" = $x264Sha
    "x265_4.3.tar.gz" = $x265ShaActual
  }
  configuration = [ordered]@{
    ffmpeg_configure_args = $configArgs
    x264_configure_args = @("--prefix=$Prefix","--enable-static","--disable-shared","--disable-cli","--enable-pic","--disable-opencl","--bit-depth=8","--chroma-format=all")
    x265_cmake_args = @("-G","MSYS Makefiles","-DCMAKE_BUILD_TYPE=Release","-DCMAKE_INSTALL_PREFIX=$Prefix","-DENABLE_SHARED=OFF","-DENABLE_CLI=OFF","-DENABLE_LIBNUMA=OFF","-DENABLE_ASSEMBLY=ON")
  }
  buildconf_output = ($buildconfOut -join "`n")
  enabled_encoders = @("libx264","libx265","mpeg4","aac")
  linkage = "dynamic"
  ffprobe_linkage = "dynamic"
  linkage_model = "FFmpeg and codec static archives embedded; Windows system DLLs plus any required MinGW/UCRT runtime DLLs dynamically linked (bundled when non-system)"
  runtime_dependencies = [ordered]@{
    ffmpeg = $ffmpegDeps
    ffprobe = $ffprobeDeps
  }
  ldd_output = [ordered]@{
    ffmpeg = ($ffmpegLddLines -join "`n")
    ffprobe = ($ffprobeLddLines -join "`n")
  }
  toolchain = [ordered]@{
    gcc = MsysVer "gcc --version | head -n 1"
    gxx = MsysVer "g++ --version | head -n 1"
    cmake = MsysVer "cmake --version | head -n 1"
    nasm = MsysVer "nasm --version | head -n 1"
    pkg_config = MsysVer "pkg-config --version | head -n 1"
    make = MsysVer "make --version | head -n 1"
    git = MsysVer "git --version | head -n 1"
    curl = MsysVer "curl --version | head -n 1"
    gpg = MsysVer "gpg --version | head -n 1"
    python = MsysVer "python3 --version 2>&1 | head -n 1"
  }
  build_host = [ordered]@{
    os = "Windows"
    os_version = [System.Environment]::OSVersion.VersionString
    architecture = "x86_64"
    msys2_root = $Msys2Root
    msystem = "UCRT64"
  }
  build_date_utc = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
  source_code_location = "packaging/builders/windows/work/sources (retain and distribute with this build)"
  builder_script_sha256 = Get-Sha256 $MyInvocation.MyCommand.Path
  verify_script_sha256 = Get-Sha256 (Join-Path $ScriptDir "verify.ps1")
  ffmpeg_sha256 = $ffmpegHash
  ffprobe_sha256 = $ffprobeHash
  nonfree_components = @()
}

$metaPath = Join-Path $StageDir "BUILD_INFO.json"
$metaJson = $metadata | ConvertTo-Json -Depth 8
[System.IO.File]::WriteAllText($metaPath, $metaJson + "`n", [System.Text.UTF8Encoding]::new($false))

Log "Running verification..."
$prevEAP = $ErrorActionPreference
$ErrorActionPreference = 'Continue'
try {
  & (Join-Path $ScriptDir "verify.ps1") -BinDir $StageDir
  $verifyExit = $LASTEXITCODE
} finally {
  $ErrorActionPreference = $prevEAP
}
if ($verifyExit -ne 0) { Die "Verification failed (exit $verifyExit). See $BuildLog" }

New-Item -ItemType Directory -Force -Path $DestDir | Out-Null
foreach ($f in @(Get-ChildItem -LiteralPath $StageDir -File)) {
  $dest = Join-Path $DestDir $f.Name
  if (Test-Path -LiteralPath $dest) { Die "Refusing to overwrite existing file: $dest" }
  Copy-Item -LiteralPath $f.FullName -Destination $dest
}

Log "Build and verification succeeded. Artifacts staged at: $DestDir"
Log "Retain $SourceDir, logs, and build metadata for reproducibility/GPL correspondence."

param(
  [string]$BinDir = ""
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version Latest

function Die([string]$Message) { Write-Error "FAIL: $Message"; exit 1 }
function Pass([string]$Message) { Write-Host "PASS: $Message" }

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$ProjectRoot = (Resolve-Path (Join-Path $ScriptDir "..\..\..")).Path
if (-not $BinDir) { $BinDir = Join-Path $ProjectRoot "packaging\ffmpeg\windows-x86_64" }
$BinDir = (Resolve-Path -LiteralPath $BinDir).Path

$FFmpeg = Join-Path $BinDir "ffmpeg.exe"
$FFprobe = Join-Path $BinDir "ffprobe.exe"
$Info = Join-Path $BinDir "BUILD_INFO.json"

if (!(Test-Path -LiteralPath $FFmpeg)) { Die "Missing executable: $FFmpeg" }
if (!(Test-Path -LiteralPath $FFprobe)) { Die "Missing executable: $FFprobe" }
if (!(Test-Path -LiteralPath $Info)) { Die "Missing build metadata: $Info" }

function Resolve-PythonExe() {
  $candidates = @()
  if (Get-Command python -ErrorAction SilentlyContinue) { $candidates += ,@('python', @()) }
  if (Get-Command py -ErrorAction SilentlyContinue) { $candidates += ,@('py', @('-3')) }
  foreach ($cand in $candidates) {
    $exe = $cand[0]; $prefix = [string[]]$cand[1]
    $prevEAP = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
      & $exe @($prefix + @('-c', 'import sys; print(sys.executable)')) 1>$null 2>$null
      $code = $LASTEXITCODE
    } catch { $code = 1 } finally { $ErrorActionPreference = $prevEAP }
    if ($code -eq 0) { return @{ Exe = $exe; Prefix = $prefix } }
  }
  Die "python or py is required for verification fixtures (a working Python launcher was not found)."
}
$pyCmd = Resolve-PythonExe
$pyExe = $pyCmd.Exe
$pyPrefix = [string[]]$pyCmd.Prefix
function Invoke-Py([string[]]$Arguments) {
  $prevEAP = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { $o = & $pyExe @($pyPrefix + $Arguments) 2>&1 | ForEach-Object { $_.ToString() }; $c = $LASTEXITCODE } finally { $ErrorActionPreference = $prevEAP }
  return @{ Code = $c; Output = $o }
}

function Invoke-Native([string]$File, [string[]]$Arguments, [string]$FailMessage) {
  # Native tools may emit normal diagnostics to stderr; PS5.1 + $ErrorActionPreference=Stop
  # would turn that into a terminating NativeCommandError even on success.
  $prevEAP = $ErrorActionPreference
  $ErrorActionPreference = 'Continue'
  try {
    $output = & $File @Arguments 2>&1 | ForEach-Object { $_.ToString() }
    $code = $LASTEXITCODE
  } finally {
    $ErrorActionPreference = $prevEAP
  }
  $lines = @($output)
  foreach ($line in $lines) { Write-Host $line }
  if ($code -ne 0) { Die "$FailMessage (exit $code)" }
  return ,$lines
}

[void](Invoke-Native $FFmpeg @('-version') 'ffmpeg -version failed')
[void](Invoke-Native $FFprobe @('-version') 'ffprobe -version failed')
[void](Invoke-Native $FFmpeg @('-buildconf') 'ffmpeg -buildconf failed')

$encOut = Invoke-Native $FFmpeg @('-hide_banner','-encoders') 'ffmpeg -encoders failed'
foreach ($enc in @("libx264","libx265","mpeg4","aac")) {
  $found = $false
  foreach ($line in $encOut) { if ($line -match "\s$([regex]::Escape($enc))(\s|$)") { $found = $true; break } }
  if (-not $found) { Die "Encoder missing: $enc" }
  Pass "encoder available: $enc"
}

$tmp = Join-Path ([IO.Path]::GetTempPath()) ("hexglitcher-ffmpeg-verify-" + [Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Force -Path $tmp | Out-Null
try {
  $pipePy = Join-Path $tmp "pipe_rgba.py"
  @'
import subprocess, sys
frames = int(sys.argv[1])
ffmpeg = sys.argv[2]
args = sys.argv[3:]
width = height = 64
frame = bytearray(width * height * 4)
for y in range(height):
    for x in range(width):
        pos = (y * width + x) * 4
        frame[pos:pos + 4] = bytes((x * 3 % 256, y * 5 % 256, (x + y) % 256, 255))
payload = bytes(frame) * frames
p = subprocess.run([ffmpeg] + args, input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
sys.stdout.buffer.write(p.stdout)
sys.stderr.buffer.write(p.stderr)
sys.exit(p.returncode)
'@ | Set-Content -LiteralPath $pipePy -Encoding ascii

  function Invoke-FFmpegPipe([int]$Frames, [string[]]$FfmpegArgs) {
    $all = @($pipePy, "$Frames", $FFmpeg) + $FfmpegArgs
    $r = Invoke-Py $all
    return @{ Code = $r.Code; Output = ($r.Output -join "`n") }
  }

  function Probe-Video([string]$File, [int]$ExpectedFrames, [string]$ExpectedPixFmt) {
    $probeJson = Join-Path $tmp "probe.json"
    $prevEAP = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    try {
      $probeOut = & $FFprobe -v error -count_frames -show_streams -show_format -of json $File 2>&1 | ForEach-Object { $_.ToString() }
      $probeCode = $LASTEXITCODE
    } finally { $ErrorActionPreference = $prevEAP }
    if ($probeCode -ne 0) { Die "ffprobe failed for $File" }
    [System.IO.File]::WriteAllText($probeJson, (($probeOut -join "`n") + "`n"), [System.Text.UTF8Encoding]::new($false))
    $checkPy = Join-Path $tmp "check_probe.py"
    @"
import json, sys
data = json.load(open(sys.argv[1], encoding='utf-8-sig'))
video = next((s for s in data.get('streams', []) if s.get('codec_type') == 'video'), None)
if video is None: raise SystemExit('FFprobe found no video stream')
if int(video.get('nb_read_frames', -1)) != int(sys.argv[2]): raise SystemExit(f'wrong frame count: {video.get("nb_read_frames")}')
if video.get('pix_fmt') != sys.argv[3]: raise SystemExit(f'wrong pixel format: {video.get("pix_fmt")} (expected {sys.argv[3]})')
if not data.get('format', {}).get('format_name'): raise SystemExit('FFprobe did not report format metadata')
print('ok')
"@ | Set-Content -LiteralPath $checkPy -Encoding ascii
    $r = Invoke-Py @($checkPy, $probeJson, "$ExpectedFrames", $ExpectedPixFmt)
    if ($r.Code -ne 0) { Die "Probe check failed for ${File}: $($r.Output -join ' ')" }
  }

  foreach ($encoder in @("libx264","libx265","mpeg4")) {
    $expectedPixFmt = if ($encoder -eq "mpeg4") { "yuv420p" } else { "yuv444p" }
    $args = @("-hide_banner","-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgba","-s","64x64","-r","2","-i","pipe:0","-frames:v","2","-c:v",$encoder,"-pix_fmt",$expectedPixFmt,"-f","null","-")
    $r = Invoke-FFmpegPipe 2 $args
    if ($r.Code -ne 0) { Die "$encoder failed RGBA-to-$expectedPixFmt smoke test: $($r.Output)" }
    Pass "$encoder accepts RGBA pipe input and produces $expectedPixFmt in the null smoke test"
    foreach ($muxer in @("mp4","mov")) {
      $outFile = Join-Path $tmp "$encoder.$muxer"
      $args2 = @("-hide_banner","-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgba","-s","64x64","-r","2","-i","pipe:0","-frames:v","2","-c:v",$encoder,"-pix_fmt",$expectedPixFmt,"-movflags","+faststart","-f",$muxer,$outFile)
      $r2 = Invoke-FFmpegPipe 2 $args2
      if ($r2.Code -ne 0) { Die "$encoder could not write $muxer output: $($r2.Output)" }
      Probe-Video $outFile 2 $expectedPixFmt
      Pass "$encoder $muxer output and FFprobe frame/format inspection"
    }
  }

  $aacSrc = Join-Path $tmp "source-audio.mov"
  [void](Invoke-Native $FFmpeg @('-hide_banner','-loglevel','error','-y','-f','lavfi','-i','sine=frequency=440:duration=1','-c:a','aac','-b:a','64k',$aacSrc) 'Failed to create AAC source fixture')
  $audioCopy = Join-Path $tmp "audio-copy.mp4"
  $args3 = @("-hide_banner","-loglevel","error","-y","-f","rawvideo","-pix_fmt","rgba","-s","64x64","-r","2","-i","pipe:0","-i",$aacSrc,"-map","0:v:0","-map","1:a:0?","-c:v","libx264","-pix_fmt","yuv444p","-frames:v","2","-c:a","copy","-movflags","+faststart","-f","mp4",$audioCopy)
  $r3 = Invoke-FFmpegPipe 2 $args3
  if ($r3.Code -ne 0) { Die "AAC copy encode failed: $($r3.Output)" }
  $audioJson = Join-Path $tmp "audio.json"
  $prevEAP = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { $aOut = & $FFprobe -v error -select_streams a:0 -show_entries stream=codec_type,codec_name -of json $audioCopy 2>&1 | ForEach-Object { $_.ToString() }; $probeCode = $LASTEXITCODE } finally { $ErrorActionPreference = $prevEAP }
  if ($probeCode -ne 0) { Die "ffprobe audio check failed" }
  [System.IO.File]::WriteAllText($audioJson, (($aOut -join "`n") + "`n"), [System.Text.UTF8Encoding]::new($false))
  $checkAudio = Join-Path $tmp "check_audio.py"
  @'
import json,sys
streams = json.load(open(sys.argv[1], encoding='utf-8')).get('streams', [])
if not streams or streams[0].get('codec_type') != 'audio' or streams[0].get('codec_name') != 'aac':
    raise SystemExit(f'AAC audio stream not copied correctly: {streams!r}')
print('ok')
'@ | Set-Content -LiteralPath $checkAudio -Encoding ascii
  $r = Invoke-Py @($checkAudio, $audioJson)
  if ($r.Code -ne 0) { Die "AAC copy verification failed: $($r.Output -join ' ')" }
  Probe-Video $audioCopy 2 "yuv444p"
  Pass "AAC source audio copied into MP4 and detected by FFprobe"

  $prevEAP = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
  try { $audioDetect = (& $FFprobe -v error -select_streams a:0 -show_entries stream=codec_type -of csv=p=0 $audioCopy 2>&1 | ForEach-Object { $_.ToString().Trim() }) -join ""; $adCode = $LASTEXITCODE } finally { $ErrorActionPreference = $prevEAP }
  if ($adCode -ne 0) { Die "ffprobe audio stream detection command failed (exit $adCode)" }
  if ($audioDetect -ne "audio") { Die "Application-style audio stream detection returned '$audioDetect'." }
  Pass "application-style FFprobe audio detection"

  $checkMeta = Join-Path $tmp "check_meta.py"
  @'
import hashlib, json, pathlib, sys
bin_dir = pathlib.Path(sys.argv[1])
info_path = bin_dir / 'BUILD_INFO.json'
info = json.loads(info_path.read_text(encoding='utf-8'))
for key, name in (('ffmpeg_sha256','ffmpeg.exe'), ('ffprobe_sha256','ffprobe.exe')):
    p = bin_dir / name
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
    if h.hexdigest().lower() != str(info.get(key,'')).lower():
        raise SystemExit(f'SHA-256 mismatch for {name}: {h.hexdigest()}')
print('PASS: executable SHA-256 values match BUILD_INFO.json')

expected = info.get('runtime_dependencies', {})
if not isinstance(expected, dict):
    raise SystemExit('runtime_dependencies must be an object')
forbidden = ('x264','x265','avcodec','avformat','avutil','avfilter','avdevice','swresample','swscale','postproc')
for key, name in (('ffmpeg','ffmpeg.exe'), ('ffprobe','ffprobe.exe')):
    deps = expected.get(key)
    if not isinstance(deps, list) or not deps:
        raise SystemExit(f'Missing runtime_dependencies for {key}')
    saw_windows = False
    for dep in deps:
        n = str(dep.get('name',''))
        nl = n.lower()
        if any(nl == f or nl.startswith(f+'.') or nl.startswith('lib'+f) or nl.startswith(f+'-') for f in forbidden):
            raise SystemExit(f'Forbidden FFmpeg/codec DLL dependency recorded: {dep}')
        kind = dep.get('kind')
        path = str(dep.get('path','')).lower()
        if kind == 'windows-system' or '/c/windows/' in path or path.startswith('c:/windows/'):
            saw_windows = True
        else:
            if not (bin_dir / n).exists():
                raise SystemExit(f'Non-system dependency {n} for {key} is not bundled next to binaries')
    if not saw_windows:
        raise SystemExit(f'No Windows system dependency recorded for {key}; dependency capture looks wrong')
    print(f'PASS: {key} runtime dependencies recorded and non-system DLLs are bundled')
'@ | Set-Content -LiteralPath $checkMeta -Encoding ascii
  $mr = Invoke-Py @($checkMeta, $BinDir)
  $mr.Output | ForEach-Object { Write-Host $_ }
  if ($mr.Code -ne 0) { Die "Metadata/dependency checks failed" }

  Write-Host ""
  Write-Host "All Windows FFmpeg verification checks passed. Temporary test files will now be removed."
}
finally {
  if (Test-Path -LiteralPath $tmp) { Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue }
}

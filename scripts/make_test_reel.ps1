# Builds a fake 30s "reel" (voiceover + on-screen text) for testing without Instagram:
#   powershell -File scripts\make_test_reel.ps1 ; uv run omnaton add $env:TEMP\omnaton-test\test_reel.mp4 web
$d = Join-Path $env:TEMP "omnaton-test"
New-Item -ItemType Directory -Force $d | Out-Null
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SetOutputToWaveFile("$d\voice.wav")
$s.Speak("Stop writing CSS keyframes by hand. This library is called Motion. It is a tiny animation library for the web. You can animate any element with one line: animate, then the selector, then the properties. It also supports scroll linked animations and spring physics. Install it with npm install motion. Save this for your next project.")
$s.Dispose()
$ff = (Get-Command ffmpeg -ErrorAction SilentlyContinue).Source
if (-not $ff) { $ff = (Get-ChildItem "$env:LOCALAPPDATA\Microsoft\WinGet\Packages\Gyan.FFmpeg*\*\bin\ffmpeg.exe" | Select-Object -Last 1).FullName }
$font = "fontfile='C\:/Windows/Fonts/arialbd.ttf'"
function dt($t, $size, $y, $a, $b) { "drawtext=${font}:text='$t':fontcolor=white:fontsize=${size}:x=(w-text_w)/2:y=${y}:enable='between(t,$a,$b)'" }
$vf = @(
  (dt 'STOP writing keyframes' 56 400 0 5), (dt 'Use Motion instead' 56 500 0 5),
  (dt 'animate(.box, x 100)' 44 600 5 11),
  (dt 'Scroll-linked animations' 50 500 11 16), (dt 'Spring physics' 50 600 11 16),
  (dt 'npm install motion' 60 600 16 40)
) -join ","
& $ff -v error -y -f lavfi -i "color=c=0x1a1a2e:s=720x1280:r=30" -i "$d\voice.wav" -vf $vf -shortest -c:v libx264 -pix_fmt yuv420p -c:a aac "$d\test_reel.mp4"
Write-Output "$d\test_reel.mp4"

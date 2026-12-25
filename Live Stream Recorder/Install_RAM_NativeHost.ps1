$ErrorActionPreference = 'Stop'
$base = [System.IO.Path]::GetFullPath((Split-Path -Parent $MyInvocation.MyCommand.Path))
$source = Join-Path $base 'RAMNativeHost.cs'
$exe = Join-Path $base 'RAMNativeHost.exe'
$manifestPath = Join-Path $base 'com.livestreamrecorder.bridge.json'
$launcher = Join-Path $base 'run_hidden.vbs'
$extensionManifestPath = Join-Path $base 'edge_extension\manifest.json'

if (!(Test-Path -LiteralPath $source)) { throw "Native host source missing: $source" }
if (!(Test-Path -LiteralPath $launcher)) { throw "App launcher missing: $launcher" }
if (!(Test-Path -LiteralPath $extensionManifestPath)) { throw "Extension manifest missing: $extensionManifestPath" }

# Native Host executable and its manifest live beside the app. Check permissions now,
# so protected folders fail with a clear message instead of a cryptic csc/registry error.
$probe = Join-Path $base ('.lsr_nativehost_write_probe_' + [guid]::NewGuid().ToString('N') + '.tmp')
try {
  [System.IO.File]::WriteAllText($probe, 'LSR')
  Remove-Item -LiteralPath $probe -Force
} catch {
  if (Test-Path -LiteralPath $probe) { Remove-Item -LiteralPath $probe -Force -ErrorAction SilentlyContinue }
  throw "설치 폴더에 쓸 수 없습니다: $base`nProgram Files 등 보호 폴더 대신 쓰기 가능한 로컬 폴더에 압축을 풀어 주세요. 원인: $($_.Exception.Message)"
}

$extensionManifest = Get-Content -LiteralPath $extensionManifestPath -Raw | ConvertFrom-Json
if ([string]::IsNullOrWhiteSpace([string]$extensionManifest.key)) {
  throw 'edge_extension\manifest.json에 고정 확장 프로그램 key가 없습니다.'
}
try {
  $publicKeyBytes = [Convert]::FromBase64String([string]$extensionManifest.key)
} catch {
  throw "확장 프로그램 key가 Base64 형식이 아닙니다: $($_.Exception.Message)"
}
$sha = [System.Security.Cryptography.SHA256]::Create()
try {
  $hash = $sha.ComputeHash($publicKeyBytes)
} finally {
  $sha.Dispose()
}
$hex = -join ($hash[0..15] | ForEach-Object { $_.ToString('x2') })
$extensionId = -join ($hex.ToCharArray() | ForEach-Object { [char](97 + [Convert]::ToInt32([string]$_, 16)) })

$candidates = @(
  (Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'),
  (Join-Path $env:WINDIR 'Microsoft.NET\Framework\v4.0.30319\csc.exe')
)
$csc = $candidates | Where-Object { Test-Path -LiteralPath $_ } | Select-Object -First 1
if (!$csc) { throw '.NET Framework C# compiler(csc.exe)를 찾지 못했습니다.' }

$compilerArgs = @(
  '/nologo', '/target:exe', '/optimize+',
  '/reference:System.dll', '/reference:System.Core.dll', '/reference:System.Web.Extensions.dll',
  ("/out:$exe"), $source
)
& $csc @compilerArgs
if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $exe)) { throw "Native host 컴파일 실패 (exit=$LASTEXITCODE)" }

$manifest = [ordered]@{
  name = 'com.livestreamrecorder.bridge'
  description = 'LiveStream Recorder RAM capture bridge'
  path = $exe
  type = 'stdio'
  allowed_origins = @("chrome-extension://$extensionId/")
}
$manifestJson = $manifest | ConvertTo-Json -Depth 5
[System.IO.File]::WriteAllText($manifestPath, $manifestJson, (New-Object System.Text.UTF8Encoding($false)))

$registryPaths = @(
  'HKCU:\Software\Microsoft\Edge\NativeMessagingHosts\com.livestreamrecorder.bridge',
  'HKCU:\Software\Google\Chrome\NativeMessagingHosts\com.livestreamrecorder.bridge'
)
foreach ($registryPath in $registryPaths) {
  New-Item -Path $registryPath -Force | Out-Null
  Set-Item -Path $registryPath -Value $manifestPath
}
Write-Host ''
Write-Host 'LiveStream Recorder RAM Native Host 설치 완료.' -ForegroundColor Green
Write-Host "설치 폴더: $base"
Write-Host "확장 프로그램 ID: $extensionId"
Write-Host '다른 폴더로 프로그램을 이동한 경우 이 설치 파일을 다시 실행해야 합니다.' -ForegroundColor Yellow
Write-Host 'Edge/Chrome을 완전히 종료했다가 다시 실행한 뒤 확장 아이콘을 클릭하세요.'

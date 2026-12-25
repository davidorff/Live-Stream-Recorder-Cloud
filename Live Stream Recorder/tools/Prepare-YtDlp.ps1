$ErrorActionPreference = 'Stop'
$ProgressPreference = 'Continue'
$destination = Join-Path $PSScriptRoot 'yt-dlp.exe'
$temporary = Join-Path $env:TEMP ('lsr-yt-dlp-' + [guid]::NewGuid().ToString('N') + '.exe')
$uri = 'https://github.com/yt-dlp/yt-dlp/releases/download/2026.10.26/yt-dlp.exe'
$expectedSha256 = 'f5389d3698ecde4ef06f4e6b1ce0294fe9ac1396228c8990b8d3416d6d177a7d'
try {
    if (Test-Path -LiteralPath $destination) {
        $existing = (Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($existing -eq $expectedSha256) {
            Write-Host 'yt-dlp 2026.10.26 is already installed and verified.' -ForegroundColor Green
            exit 0
        }
        Write-Host 'The existing yt-dlp helper has a different hash; downloading the verified official release.' -ForegroundColor Yellow
    }
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    Write-Host 'Downloading official yt-dlp Windows helper (about 22.5 MB)...' -ForegroundColor Cyan
    Write-Host 'This one-time download enables native concurrent HLS fragment downloads.'
    Invoke-WebRequest -Uri $uri -OutFile $temporary -UseBasicParsing -TimeoutSec 300
    $actual = (Get-FileHash -LiteralPath $temporary -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expectedSha256) {
        throw ('SHA-256 mismatch. Expected ' + $expectedSha256 + ', received ' + $actual)
    }
    Move-Item -LiteralPath $temporary -Destination $destination -Force
    Write-Host 'yt-dlp downloaded and SHA-256 verified.' -ForegroundColor Green
    exit 0
}
catch {
    Write-Host ('Could not install yt-dlp: ' + $_.Exception.Message) -ForegroundColor Red
    Write-Host 'LiveStream Recorder can still run, but HLS VOD will use the older fallback path.' -ForegroundColor Yellow
    if (Test-Path -LiteralPath $temporary) { Remove-Item -LiteralPath $temporary -Force -ErrorAction SilentlyContinue }
    exit 1
}

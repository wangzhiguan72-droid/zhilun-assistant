$ErrorActionPreference = 'Stop'
$root = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$output = Join-Path $root 'build/window'
$sdk = Join-Path $output 'sdk'
$version = '1.0.4370.26'
$expectedHash = '1C0DACAC84B70109B3FD42F90C53A0BA942ABC3A87590D7A4E0CCD86E4A06CF4'
$package = Join-Path $output 'WebView2.nupkg'
$compiler = 'C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe'
if (-not (Test-Path -LiteralPath $compiler)) { throw '.NET Framework 4 x64 compiler is required' }
New-Item -ItemType Directory -Force -Path $output | Out-Null
if (-not (Test-Path -LiteralPath (Join-Path $sdk 'lib/net462/Microsoft.Web.WebView2.Core.dll'))) {
    Invoke-WebRequest "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/$version/microsoft.web.webview2.$version.nupkg" -UseBasicParsing -OutFile $package
    if ((Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash -cne $expectedHash) { throw 'WebView2 SDK hash mismatch' }
    # Windows PowerShell 5.1 only accepts .zip in Expand-Archive.
    Copy-Item -LiteralPath $package -Destination "$package.zip" -Force
    Expand-Archive -LiteralPath "$package.zip" -DestinationPath $sdk -Force
    Remove-Item -LiteralPath "$package.zip"
}
if (-not (Test-Path -LiteralPath $package) -or (Get-FileHash -LiteralPath $package -Algorithm SHA256).Hash -cne $expectedHash) { throw 'WebView2 SDK hash mismatch' }
$library = Join-Path $sdk 'lib/net462'
Copy-Item -LiteralPath (Join-Path $library 'Microsoft.Web.WebView2.Core.dll'),(Join-Path $library 'Microsoft.Web.WebView2.WinForms.dll') -Destination $output -Force
Copy-Item -LiteralPath (Join-Path $sdk 'runtimes/win-x64/native/WebView2Loader.dll') -Destination $output -Force
Copy-Item -LiteralPath (Join-Path $sdk 'LICENSE.txt'),(Join-Path $sdk 'NOTICE.txt') -Destination $output -Force
$args = @('/nologo', '/target:winexe', '/platform:x64', '/codepage:65001', "/win32icon:$root/assets/icon.ico",
    "/out:$output/DeskHost.exe", '/reference:System.dll', '/reference:System.Core.dll',
    '/reference:System.Drawing.dll', '/reference:System.Windows.Forms.dll',
    "/reference:$output/Microsoft.Web.WebView2.Core.dll",
    "/reference:$output/Microsoft.Web.WebView2.WinForms.dll",
    (Join-Path $root 'native/DesktopHost.cs'))
& $compiler @args
if ($LASTEXITCODE -ne 0) { throw "Desktop host compilation failed ($LASTEXITCODE)" }
Write-Host "Desktop host ready in $output"

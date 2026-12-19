param(
    [switch]$Lint,
    [string]$Gradle = (Join-Path $PSScriptRoot 'android/gradlew.bat')
)

$ErrorActionPreference = 'Stop'
$projectDir = Join-Path $PSScriptRoot 'android'
$tasks = @(':app:assembleDebug')
if ($Lint) { $tasks += ':app:lintDebug' }
& $Gradle -p $projectDir --console=plain @tasks
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }

$sourceApk = Join-Path $projectDir 'app/build/outputs/apk/debug/app-debug.apk'
$outputDirectory = Join-Path $PSScriptRoot 'dist/android'
New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
$outputApk = Join-Path $outputDirectory 'AShareWatch-Android.apk'
Copy-Item -LiteralPath $sourceApk -Destination $outputApk
Get-Item -LiteralPath $outputApk

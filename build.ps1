param([string]$Python = 'python')
$ErrorActionPreference = 'Stop'
$projectDirectory = $PSScriptRoot
$workDirectory = Join-Path $projectDirectory 'build'
$specDirectory = Join-Path $workDirectory 'specs'
$outputDirectory = Join-Path $projectDirectory 'dist\ship-spec-index'
New-Item -ItemType Directory -Path $specDirectory, $outputDirectory -Force | Out-Null

foreach ($entry in @(@('maintainer.py', '它船规格索引-维护端'), @('viewer.py', '它船规格索引-查询端'))) {
    & $Python -m PyInstaller --clean --noconfirm --onefile --windowed --name $entry[1] --distpath $outputDirectory --workpath (Join-Path $workDirectory $entry[0].Replace('.py','-build')) --specpath $specDirectory (Join-Path $projectDirectory $entry[0])
    if ($LASTEXITCODE -ne 0) { throw '索引程序打包失败' }
    $application = Join-Path $outputDirectory ($entry[1] + '.exe')
    & icacls.exe $application /setintegritylevel M
    if ($LASTEXITCODE -ne 0) { Write-Warning '请从普通桌面会话运行修复程序启动.vbs，复核最终EXE的执行标签。' }
}

Copy-Item -LiteralPath (Join-Path $projectDirectory '修复程序启动.vbs') -Destination $outputDirectory -Force
Copy-Item -LiteralPath (Join-Path $projectDirectory 'docs\DEPLOYMENT.md') -Destination (Join-Path $outputDirectory 'README.md') -Force
Copy-Item -LiteralPath (Join-Path $projectDirectory 'LICENSE'), (Join-Path $projectDirectory 'THIRD_PARTY_NOTICES.md') -Destination $outputDirectory -Force
Copy-Item -LiteralPath (Join-Path $projectDirectory 'licenses') -Destination $outputDirectory -Recurse -Force
$checksums = Get-ChildItem -LiteralPath $outputDirectory -Filter '*.exe' | Sort-Object Name | ForEach-Object { '{0}  {1}' -f (Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash.ToLowerInvariant(), $_.Name }
[System.IO.File]::WriteAllLines((Join-Path $outputDirectory 'SHA256SUMS.txt'), [string[]]$checksums, [System.Text.UTF8Encoding]::new($false))
Write-Host "构建完成：$outputDirectory"

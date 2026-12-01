param(
    [Parameter(Mandatory=$true)][string]$InputEvents,
    [Parameter(Mandatory=$true)][string]$Project,
    [Parameter(Mandatory=$true)][string]$Model,
    [Parameter(Mandatory=$true)][string]$OutputDirectory,
    [string]$Python = 'python'
)
$ErrorActionPreference = 'Stop'
$taskProject = (Resolve-Path -LiteralPath $Project).Path
$taskInput = (Resolve-Path -LiteralPath $InputEvents).Path
$taskOutput = [System.IO.Path]::GetFullPath($OutputDirectory)
if ($taskOutput -split '[\\/]' | Where-Object { $_.TrimEnd('.', ' ').ToLowerInvariant() -eq '.model-desk' }) {
    throw '报告目录不能位于 .model-desk'
}
New-Item -ItemType Directory -Force -Path $taskOutput | Out-Null
$taskNormalized = Join-Path $taskOutput 'usage-events.jsonl'
$taskReport = Join-Path $taskOutput 'heatmap-report.json'
$taskHtml = Join-Path $taskOutput 'heatmap.html'
if (@($taskNormalized, $taskReport, $taskHtml) -contains $taskInput) {
    throw '输入路径不能与报告输出相同'
}
& $Python (Join-Path $PSScriptRoot 'usage_import.py') --input $taskInput --project $taskProject --model $Model --output $taskNormalized
if ($LASTEXITCODE -ne 0) { throw '用量元数据转换失败，未继续生成报告' }
& $Python (Join-Path $PSScriptRoot 'heatmap.py') --input $taskNormalized --project $taskProject --output $taskReport --html $taskHtml
if ($LASTEXITCODE -ne 0) { throw '热力图生成失败' }
Write-Output $taskHtml

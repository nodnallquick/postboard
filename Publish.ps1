# One-time initial publication from a clean extracted project.
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
function Invoke-Checked([string]$Program, [string[]]$Arguments) {
    & $Program @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$Program failed. No further steps run." }
}
if (Test-Path .git) { throw 'This is already a Git checkout. Review its history and remote manually.' }
$owner = 'nodnallquick'
$repo = "$owner/lantern-arena"
$current = Invoke-Checked gh @('api','user','--jq','.login','--hostname','github.com')
if ($current -ne $owner) { throw "Expected $owner. Check gh auth status." }
$env:GH_HOST='github.com'
$files = @('.gitignore','README.md','HANDOFF.md','app.py','core.py','test_app.py','index.html','Start.bat','Publish.ps1')
foreach ($file in $files) {
    if (-not (Test-Path $file -PathType Leaf)) { throw "Missing $file" }
}
Invoke-Checked git @('init','-b','main')
Invoke-Checked git (@('add','--') + $files)
Invoke-Checked git @('commit','-m','Build local Arena tracker with seat-aware UUID deduplication')
Invoke-Checked gh @('repo','create',$repo,'--private','--source=.','--remote=origin')
$private = Invoke-Checked gh @('repo','view',$repo,'--json','visibility','--jq','.visibility')
if ($private -ne 'PRIVATE') { throw 'Private visibility could not be verified. Nothing pushed.' }
Invoke-Checked git @('-c','credential.https://github.com.helper=!gh auth git-credential','push','-u','origin','main')
Invoke-Checked gh @('repo','view',$repo,'--json','url,visibility')

<#
.SYNOPSIS
  Builda e rilascia una nuova immagine su Azure App Service for Containers.

.PARAMETER Tag
  Il tag dell'immagine da rilasciare (es: v4). Verra usato come qa-frt-app:<Tag>.

.PARAMETER NoCache
  Se presente, forza docker build --no-cache.

.PARAMETER Tail
  Se presente, al termine fa il tail dei log dell'app.

.PARAMETER RollbackTo
  Se valorizzato (es: v3), salta build/push e fa rollback puntando direttamente al tag indicato.

.EXAMPLES
  ./deploy.ps1 -Tag v6 -NoCache -Tail
  ./deploy.ps1 -RollbackTo v5 -Tail
#>

[CmdletBinding()]
param(
  [Parameter(ParameterSetName="release", Mandatory=$true)] [string]$Tag,
  [Parameter(ParameterSetName="release")] [switch]$NoCache,
  [Parameter(ParameterSetName="release")] [switch]$Tail,
  [Parameter(ParameterSetName="rollback", Mandatory=$true)] [string]$RollbackTo,
  [Parameter()] [switch]$VerboseOutput
)

if ($VerboseOutput) { $VerbosePreference = "Continue" }
$ErrorActionPreference = "Stop"

$env:RGAPP   = $env:RGAPP   -as [string] ? $env:RGAPP   : "rg-mars-test"
$env:APP     = $env:APP     -as [string] ? $env:APP     : "qa-hiq"
$env:ACRRG   = $env:ACRRG   -as [string] ? $env:ACRRG   : "rg-mars-test"
$env:ACRNAME = $env:ACRNAME -as [string] ? $env:ACRNAME : "acrmarstest22027"

Write-Host "RGAPP=$env:RGAPP  APP=$env:APP  ACRRG=$env:ACRRG  ACRNAME=$env:ACRNAME" -ForegroundColor Cyan

function Require-Cli([string]$cmd) {
  if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
    throw "Comando richiesto non trovato: $cmd"
  }
}

Require-Cli az
Require-Cli docker

Write-Host "Login a Azure (se non gia autenticato)..." -ForegroundColor Yellow
az account show 1>$null 2>$null
if ($LASTEXITCODE -ne 0) { az login | Out-Null }

$LOGIN_SERVER = az acr show -g $env:ACRRG -n $env:ACRNAME --query loginServer -o tsv
if (-not $LOGIN_SERVER) { throw "Impossibile risolvere loginServer per ACR $($env:ACRNAME)" }

az acr update -g $env:ACRRG -n $env:ACRNAME --admin-enabled true | Out-Null
$ACR_USER = az acr credential show -g $env:ACRRG -n $env:ACRNAME --query username -o tsv
$ACR_PASS = az acr credential show -g $env:ACRRG -n $env:ACRNAME --query passwords[0].value -o tsv
docker login $LOGIN_SERVER -u $ACR_USER -p $ACR_PASS | Out-Null

function Set-AppImage([string]$imageRef) {
  Write-Host "Aggiorno Web App a immagine: $imageRef" -ForegroundColor Yellow
  az webapp config container set `
    -g $env:RGAPP -n $env:APP `
    --docker-custom-image-name $imageRef `
    --container-registry-url "https://$LOGIN_SERVER" | Out-Null

  $current = az webapp config appsettings list -g $env:RGAPP -n $env:APP --query "[?name=='WEBSITES_PORT'].value" -o tsv
  if ($current -ne "8000") {
    az webapp config appsettings set -g $env:RGAPP -n $env:APP --settings WEBSITES_PORT=8000 | Out-Null
  }

  az webapp restart -g $env:RGAPP -n $env:APP | Out-Null
}

function Tail-Logs {
  Write-Host "Tail dei log (CTRL+C per uscire)..." -ForegroundColor Yellow
  az webapp log tail -g $env:RGAPP -n $env:APP
}

if ($PSCmdlet.ParameterSetName -eq "rollback") {
  $image = "qa-frt-app:$RollbackTo"
  $imageRef = "$LOGIN_SERVER/$image"
  Write-Host "Rollback verso $imageRef" -ForegroundColor Cyan
  $tags = az acr repository show-tags -n $env:ACRNAME --repository qa-frt-app -o tsv
  if ($tags -notcontains $RollbackTo) {
    throw "Il tag 'qa-frt-app:$RollbackTo' non esiste in ACR."
  }
  Set-AppImage -imageRef $imageRef
  Tail-Logs
  exit 0
}

$image = "qa-frt-app:$Tag"
$imageRef = "$LOGIN_SERVER/$image"

$buildArgs = @("build","-t", $imageRef, ".")
if ($NoCache) { $buildArgs = @("build","--no-cache","-t",$imageRef,".") }
Write-Host "Docker $($buildArgs -join ' ')" -ForegroundColor Yellow
docker @buildArgs

Write-Host "Docker push $imageRef" -ForegroundColor Yellow
docker push $imageRef

Set-AppImage -imageRef $imageRef

if ($Tail) { Tail-Logs }

$hostName = az webapp show -g $env:RGAPP -n $env:APP --query defaultHostName -o tsv
Write-Host ""
Write-Host "Deploy completato." -ForegroundColor Green
Write-Host "URL: https://$hostName" -ForegroundColor Cyan
Write-Host "Immagine: $imageRef" -ForegroundColor Cyan

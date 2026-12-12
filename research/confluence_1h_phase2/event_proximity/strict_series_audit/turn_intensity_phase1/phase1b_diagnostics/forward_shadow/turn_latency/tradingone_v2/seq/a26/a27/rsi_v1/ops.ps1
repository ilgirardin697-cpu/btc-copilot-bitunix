param(
  [ValidateSet('Verify','Publish','Compare','Build')]
  [string]$Action='Verify',
  [string]$Output=''
)
$ErrorActionPreference='Stop'
$Candidate=Get-Item -LiteralPath $PSScriptRoot
while($Candidate -and -not (Test-Path -LiteralPath (Join-Path $Candidate.FullName '.git'))) {
  $Candidate=$Candidate.Parent
}
if(-not $Candidate) { throw 'No Git worktree found' }
$RepoRoot=$Candidate.FullName
$RepoRoot=(& git -c "safe.directory=$RepoRoot" -C $RepoRoot rev-parse --show-toplevel).Trim()
if($LASTEXITCODE -ne 0) { throw 'No Git worktree found' }
$PaperModule='research.confluence_1h_phase2.event_proximity.strict_series_audit.turn_intensity_phase1.phase1b_diagnostics.forward_shadow.turn_latency.tradingone_v2.seq.a26.a27.rsi_v1'
Push-Location -LiteralPath $RepoRoot
try {
  switch($Action) {
    'Verify' { & python -m unittest ($PaperModule+'.test_pilot') ($PaperModule+'.test_isolation') ($PaperModule+'.test_storage') -v }
    'Publish' {
      $branch=(& git -c "safe.directory=$RepoRoot" branch --show-current).Trim()
      if($branch -ne 'igod-sequential-market-shadow') { throw 'Wrong branch; publication stopped' }
      & git -c "safe.directory=$RepoRoot" push origin igod-sequential-market-shadow
    }
    'Compare' {
      if(-not $Output) { $Output='research/cache/paper-december-'+[DateTime]::UtcNow.ToString('yyyyMMdd-HHmmss') }
      & python -m ($PaperModule+'.extend') --out $Output
    }
    'Build' {
      if(-not $Output) { $Output=[IO.Path]::GetFullPath((Join-Path $RepoRoot '../paper')) }
      & python -m ($PaperModule+'.build') --out $Output
    }
  }
  if($LASTEXITCODE -ne 0) { throw ('Operation failed with exit code '+$LASTEXITCODE) }
} finally { Pop-Location }

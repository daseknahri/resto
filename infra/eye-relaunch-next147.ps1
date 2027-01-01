# Combined-next147 eye relaunch (integrator, 1 Jan 2027).
# DO NOT RUN until: C acceptance recount finished, combined-next147
# sequential recount green (expect 11156 after content+xtenant fold) + FE recount/walk green,
# expected-head file written. Eye stays 2e89342c TEST NOW until then.
# Wallet gate assert (lane-B corrected copy, single-quoted values
# accepted) is inlined AFTER .env copy, BEFORE env-load/migrate/
# port-kill: a wallet flag not exactly false aborts with eye untouched.
$ErrorActionPreference='Continue'
$wt='D:\Temp\kepoli-combined-next147-20270101'
$old='D:\Temp\kepoli-combined-next146-20270101'
"head=$(git -C $wt rev-parse HEAD) dirty=$(@(git -C $wt status --porcelain).Count) oldHead=$(git -C $old rev-parse HEAD)"
$expected=(Get-Content 'D:\Temp\kep147-expected-head.txt' -Raw).Trim()
if((git -C $wt rev-parse HEAD) -ne $expected){ "HEAD MISMATCH expected=$expected - abort"; exit 1 }
if(@(git -C $wt status --porcelain).Count -ne 0){ "WT DIRTY - abort, eye untouched"; exit 1 }
$envSrc="$old\backend\.env"; if(-not (Test-Path $envSrc)){ $envSrc="$old\backend\.env.recount-bak" }
"envSrc=$envSrc exists=$(Test-Path $envSrc)"
Copy-Item $envSrc "$wt\backend\.env" -Force
if(Test-Path "$old\frontend\.env"){ Copy-Item "$old\frontend\.env" "$wt\frontend\.env" -Force }
# --- WALLET GATE ASSERT (fixed fail-closed 20:13, abort = eye untouched) ---
$walletFlags=@('SHARED_WALLET_ENABLED','WALLET_P2P_ENABLED','WALLET_PARTNER_P2P_ENABLED','WALLET_REAL_MONEY_ENABLED')
$seen=@{}
foreach($f in $walletFlags){ $seen[$f]=@() }
$bad=@()
Get-Content "$wt\backend\.env" | ForEach-Object {
  $line=$_
  if($line -match '^\s*(#.*)?$'){ return }
  if($line -match '^\s*(?:([A-Za-z]+)\s+)?([A-Za-z0-9_]+)\s*=\s*(?:"([^"]*)"|([^"\s#]*))\s*(?:#.*)?$'){
    $exp=$Matches[1]; $rawName=$Matches[2]; $val=$Matches[3]
    if([string]::IsNullOrEmpty($val)){ $val=$Matches[4] }
    $norm=$rawName.ToUpperInvariant()
    if($walletFlags -contains $norm){
      if([string]::IsNullOrEmpty($exp)){ $exp='-' }
      $seen[$norm] += "$rawName`t$val`t$exp"
    }
  } else {
    foreach($f in $walletFlags){
      if($line -match "(?i)\b$f\b"){ $bad += $f }
    }
  }
}
foreach($f in $walletFlags){
  $vals=@($seen[$f])
  if($bad -contains $f){ "WALLET GATE FAIL $f malformed mention - abort, eye untouched"; exit 1 }
  if($vals.Count -ne 1){ "WALLET GATE FAIL $f count=$($vals.Count) - abort, eye untouched"; exit 1 }
  $parts=$vals[0] -split "`t",3
  if($parts[0] -cne $f){ "WALLET GATE FAIL $f non-canonical name case '$($parts[0])' - abort, eye untouched"; exit 1 }
  if($parts[2] -cnotin @('-','export')){ "WALLET GATE FAIL $f non-canonical prefix '$($parts[2])' - abort, eye untouched"; exit 1 }
  if($parts[1].ToLowerInvariant() -notin @('false','0')){ "WALLET GATE FAIL $f not false - abort, eye untouched"; exit 1 }
  "$f=false OK"
}
# --- end wallet gate assert ---
if(-not (Test-Path "$wt\frontend\node_modules")){ "node_modules missing - junction to eye wt"; cmd /c mklink /J "$wt\frontend\node_modules" "$old\frontend\node_modules" }
Get-Content "$wt\backend\.env" | ForEach-Object { if($_ -match '^([A-Z0-9_]+)=(.*)$'){ [Environment]::SetEnvironmentVariable($Matches[1], $Matches[2], 'Process') } }
Set-Location "$wt\backend"
& 'C:\Users\Yassi\Documents\resto\backend\.venv\Scripts\python.exe' manage.py migrate --noinput 2>&1 | Select-Object -Last 12
"migrate exit=$LASTEXITCODE"
if($LASTEXITCODE -ne 0){ "MIGRATE FAILED - eye NOT relaunched"; exit 1 }
@"
Get-Content '$wt\backend\.env' | ForEach-Object {
  if (`$_ -match '^([A-Z0-9_]+)=(.*)$') { [Environment]::SetEnvironmentVariable(`$Matches[1], `$Matches[2], 'Process') }
}
Set-Location '$wt\backend'
& 'C:\Users\Yassi\Documents\resto\backend\.venv\Scripts\python.exe' manage.py runserver 127.0.0.1:8005 --noreload *>> 'C:\Users\Yassi\kepoli-comb147-backend.log'
"@ | Set-Content 'C:\Users\Yassi\kepoli-comb147-backend.ps1' -Encoding ASCII
@"
`$env:VITE_DEV_API_TARGET='http://127.0.0.1:8005'
`$env:VITE_API_BASE_URL='http://menu-only-demo.localhost:8005/api'
Set-Location '$wt\frontend'
npm run dev -- --host 127.0.0.1 --port 5185 *>> 'C:\Users\Yassi\kepoli-comb147-frontend.log'
"@ | Set-Content 'C:\Users\Yassi\kepoli-comb147-frontend.ps1' -Encoding ASCII
schtasks /end /tn KepoliCombBackend 2>$null; schtasks /end /tn KepoliCombFrontend 2>$null
Start-Sleep -Seconds 3
Get-NetTCPConnection -State Listen -LocalPort 5185,8005 -ErrorAction SilentlyContinue | ForEach-Object { "killing listener $($_.LocalPort) pid=$($_.OwningProcess)"; Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
Start-Sleep -Seconds 4
$still=Get-NetTCPConnection -State Listen -LocalPort 5185,8005 -ErrorAction SilentlyContinue
if($still){ $still | ForEach-Object { "STILL $($_.LocalPort) pid=$($_.OwningProcess)" } } else { "ports free" }
schtasks /create /tn KepoliCombBackend /tr "powershell.exe -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\Users\Yassi\kepoli-comb147-backend.ps1" /sc once /st 23:59 /ru Yassi /it /f | Out-Null
schtasks /create /tn KepoliCombFrontend /tr "powershell.exe -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\Users\Yassi\kepoli-comb147-frontend.ps1" /sc once /st 23:59 /ru Yassi /it /f | Out-Null
schtasks /run /tn KepoliCombBackend | Out-Null
schtasks /run /tn KepoliCombFrontend | Out-Null
"started $(Get-Date -Format o)"
exit 0


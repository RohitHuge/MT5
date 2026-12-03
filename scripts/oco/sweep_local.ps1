# sweep_local.ps1 - headless OCO parameter sweep on the LOCAL MT5.
#
# WHY THIS WORKS WHEN A PORTABLE COPY DID NOT:
# It uses the INSTALLED terminal at C:\Program Files\MetaTrader 5\terminal64.exe,
# which already has the demo account saved, so /config:<ini> logs in automatically.
# A portable copy has no saved account and fails with
# "tester not started because the account is not specified".
#
# RULES:
#   - MetaTrader 5 must be closed (terminal is single-instance). The script refuses
#     to run if MT5 is open unless you pass -Force (then it closes it).
#   - This never touches the VPS and never places live orders.
#   - It only deletes the TESTER agent's CSV, never the shared Common\Files copy.
#
# EXAMPLES:
#   powershell -ExecutionPolicy Bypass -File scripts\oco\sweep_local.ps1 -Days 2026.11.17 -SlList 30 -ActList 25 -TrailList 80 -Force
#   powershell -ExecutionPolicy Bypass -File scripts\oco\sweep_local.ps1 -Days 2026.11.17 -Force
#   powershell -ExecutionPolicy Bypass -File scripts\oco\sweep_local.ps1 -Days 2026.11.16,2026.11.17,2026.11.18,2026.11.19 -Force

param(
    [string[]]$Days      = @('2026.11.17'),
    # DistList sets InpDistancePips; if SlList is empty, InpInitialSlPips = dist as well
    [string[]]$DistList  = @('10'),
    [string[]]$SlList    = @(),
    [string[]]$ActList   = @('20','25','30'),
    [string[]]$TrailList = @('60','70','80','90','100'),
    [double]  $Deposit   = 1000,
    [string]  $Expert    = 'OCO_Tester',
    [switch]  $Force,
    # arm-on-close A/B: -ReferenceMethod 5 -ArmOnClose true
    [string]  $ReferenceMethod = '',
    [string]  $ArmOnClose      = '',
    [string]  $MaxCyclesPerBar = '',
    [string]  $OutFile   = 'E:\PROJECTS\MT5\oco_sweep.csv'
)

$ErrorActionPreference = 'Stop'

# When launched with -File, a comma list (e.g. -TrailList 5,10,20) arrives as a
# single string. Split any such argument into a real array.
foreach ($__n in 'Days','DistList','SlList','ActList','TrailList') {
    $__v = Get-Variable -Name $__n -ValueOnly
    if (@($__v).Count -eq 1 -and "$(@($__v)[0])" -match ',') {
        Set-Variable -Name $__n -Value @("$(@($__v)[0])".Split(','))
    }
}

$DATA   = Join-Path $env:APPDATA 'MetaQuotes\Terminal\D0E8209F77C8CF37AD8BF550E51FF075'
$TESTER = Join-Path $env:APPDATA 'MetaQuotes\Tester'
$TERM   = 'C:\Program Files\MetaTrader 5\terminal64.exe'

if (-not (Test-Path $TERM)) { throw "terminal64.exe not found: $TERM" }
if (-not (Test-Path $DATA)) { throw "MT5 data folder not found: $DATA" }

foreach ($d in $Days) {
    try { [void][datetime]::ParseExact($d, 'yyyy.MM.dd', $null) }
    catch { throw "Bad -Days value '$d' (expected yyyy.MM.dd)" }
}

# --- single-instance guard ----------------------------------------------------
$mt5 = Get-Process terminal64 -ErrorAction SilentlyContinue
if ($mt5 -and -not $Force) {
    throw "MetaTrader 5 is open (pid $($mt5.Id)). Close it first, or rerun with -Force."
}
if ($mt5) {
    Write-Host "Closing MT5 (pid $($mt5.Id)) for headless testing..."
    Get-Process terminal64, metatester64 -ErrorAction SilentlyContinue | Stop-Process -Force
    Start-Sleep -Seconds 2
}

# --- ini builder --------------------------------------------------------------
function New-OcoIni {
    param([hashtable]$Overrides, [string]$From, [string]$To, [string]$Path)

    $base = [ordered]@{
        InpEnabled='true';              InpPort='8002'
        InpMagic='234100';              InpLots='0.01';              InpPipPoints='10'
        InpReferenceMethod='4';         InpMidpointBars='20'
        InpDistancePips='10.0';         InpInitialSlPips='80.0'
        InpTrailActivationPips='20.0';  InpTrailDistancePips='30.0'; InpTrailStepPips='5.0'
        InpUseAtrTrail='false';         InpTrailAtrMultiplier='1.5'; InpAtrPeriod='14'
        InpTrailTightenAfterBars='0';   InpTrailTightenStepPips='0.0'; InpTrailMinDistancePips='0.0'
        InpHardTpPips='0.0';            InpPartialTpPips='0.0';      InpPartialClosePct='50.0'
        InpMaxHoldingBars='0';          InpPendingExpiryBars='1';    InpCooldownBars='0'
        InpArmOnClose='false';          InpMaxCyclesPerBar='3'
        InpSessionFilter='0';           InpTrendFilter='false'
        InpEmaFast='8';                 InpEmaSlow='21'
        InpMinAtrPips='0.0';            InpMaxSpreadPoints='0'
        MinTradesPerPass='20'
    }
    foreach ($k in $Overrides.Keys) { $base[$k] = "$($Overrides[$k])" }
    if ($ReferenceMethod -ne '') { $base['InpReferenceMethod'] = $ReferenceMethod }
    if ($ArmOnClose -ne '')      { $base['InpArmOnClose']     = $ArmOnClose }
    if ($MaxCyclesPerBar -ne '') { $base['InpMaxCyclesPerBar'] = $MaxCyclesPerBar }

    $L = New-Object System.Collections.Generic.List[string]
    $L.Add('[Tester]')
    $L.Add("Expert=$Expert")
    $L.Add('Symbol=XAUUSD')
    $L.Add('Period=M1')
    $L.Add('Model=4')
    $L.Add("FromDate=$From")
    $L.Add("ToDate=$To")
    $L.Add("Deposit=$Deposit")
    $L.Add('Leverage=100')
    $L.Add('Optimization=0')
    $L.Add('Visual=0')
    $L.Add('ShutdownTerminal=1')
    $L.Add('')
    $L.Add('[TesterInputs]')
    foreach ($k in $base.Keys) { $L.Add("$k=$($base[$k])") }

    Set-Content -Path $Path -Value $L -Encoding Unicode
}

# --- one run ------------------------------------------------------------------
function Invoke-One {
    param([int]$Dist, [int]$Sl, [int]$Act, [int]$Trail, [string]$From)

    $To  = ([datetime]::ParseExact($From, 'yyyy.MM.dd', $null)).AddDays(1).ToString('yyyy.MM.dd')
    $tag = "d$Dist-sl$Sl-act$Act-tr$Trail-$From"
    $ini = Join-Path $DATA "t_$tag.ini"

    New-OcoIni @{
        InpDistancePips        = $Dist
        InpInitialSlPips       = $Sl
        InpTrailActivationPips = $Act
        InpTrailDistancePips   = $Trail
    } $From $To $ini

    Get-Process metatester64 -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
    Get-ChildItem $TESTER -Recurse -Filter 'oco_trades.csv' -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue

    $log0 = Get-ChildItem $TESTER -Recurse -Filter '*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    $pre  = if ($log0) { @(Get-Content $log0.FullName -ErrorAction SilentlyContinue).Count } else { 0 }

    $p = Start-Process $TERM -ArgumentList @("/config:`"$ini`"") -PassThru
    if (-not $p.WaitForExit(600000)) { try { $p.Kill() } catch {} ; throw "timeout: $tag" }

    $log1 = Get-ChildItem $TESTER -Recurse -Filter '*.log' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    $new  = if ($log1) { @(Get-Content $log1.FullName -Encoding Unicode | Select-Object -Skip $pre) } else { @() }

    $skipped = @($new | Select-String 'candle levels invalid').Count
    $setups  = @($new | Select-String 'setup candle').Count
    $errors  = @($new | Select-String 'OCO ERROR').Count
    $noacct  = @($new | Select-String 'account is not specified').Count

    if ($noacct -gt 0) {
        throw "tester reported 'account is not specified' - use the installed terminal, not a portable copy"
    }

    $csv = Get-ChildItem $TESTER -Recurse -Filter 'oco_trades.csv' -ErrorAction SilentlyContinue | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $csv) {
        return [pscustomobject]@{
            day=$From; dist=$Dist; sl=$Sl; act=$Act; trail=$Trail; trades=0; net=0; pf=0
            win_pct=0; breakeven_pct=0; avg_win=0; avg_loss=0; worst=0
            setups=$setups; skipped=$skipped; errors=$errors
        }
    }

    $t   = Import-Csv $csv.FullName
    $pr  = @($t | ForEach-Object { [double]$_.profit })
    $win = @($pr | Where-Object { $_ -gt 0 })
    $los = @($pr | Where-Object { $_ -le 0 })
    $sw  = ($win | Measure-Object -Sum).Sum
    $sln = ($los | Measure-Object -Sum).Sum
    $aw  = if ($win.Count) { ($win | Measure-Object -Average).Average } else { 0 }
    $al  = if ($los.Count) { ($los | Measure-Object -Average).Average } else { 0 }
    $pf  = if ($sln -ne 0) { [math]::Round([math]::Abs($sw / $sln), 2) } else { 999 }
    $be  = if (($aw + [math]::Abs($al)) -ne 0) { [math]::Round(100 * [math]::Abs($al) / ($aw + [math]::Abs($al)), 1) } else { 0 }

    [pscustomobject]@{
        day=$From; dist=$Dist; sl=$Sl; act=$Act; trail=$Trail; trades=$t.Count
        net=[math]::Round(($pr | Measure-Object -Sum).Sum, 2); pf=$pf
        win_pct=[math]::Round(100 * $win.Count / [math]::Max(1, $t.Count), 1); breakeven_pct=$be
        avg_win=[math]::Round($aw, 2); avg_loss=[math]::Round($al, 2)
        worst=[math]::Round(($pr | Measure-Object -Minimum).Minimum, 2)
        setups=$setups; skipped=$skipped; errors=$errors
    }
}

# --- sweep --------------------------------------------------------------------
# If SlList is empty, sl tracks dist; otherwise use the explicit SlList
$_effSlList = if ($SlList.Count -gt 0) { $SlList } else { $null }
$_slCount   = if ($_effSlList) { $_effSlList.Count } else { 1 }
$total = $Days.Count * $DistList.Count * $_slCount * $ActList.Count * $TrailList.Count
$i = 0
$results = New-Object System.Collections.Generic.List[object]

foreach ($d in $Days) {
    foreach ($dist in $DistList) {
        $slRange = if ($_effSlList) { $_effSlList } else { @($dist) }
        foreach ($sl in $slRange) {
            foreach ($act in $ActList) {
                foreach ($tr in $TrailList) {
                    $i++
                    Write-Host ("[{0}/{1}] {2}  dist={3} sl={4} act={5} trail={6}" -f $i, $total, $d, $dist, $sl, $act, $tr)
                    try {
                        $r = Invoke-One ([int]$dist) ([int]$sl) ([int]$act) ([int]$tr) $d
                        $results.Add($r)
                        Write-Host ("        trades={0,3}  net={1,9}  pf={2,5}  win={3,5}%  skip={4}" -f $r.trades, $r.net, $r.pf, $r.win_pct, $r.skipped)
                    } catch {
                        Write-Host ("        ERROR: " + $_.Exception.Message) -ForegroundColor Yellow
                    }
                }
            }
        }
    }
}

$results | Export-Csv $OutFile -NoTypeInformation
Write-Host ("Raw results -> {0}" -f $OutFile)

Write-Host "=== aggregate by sl / act / trail ==="
$results |
    Group-Object { "d$($_.dist)-sl$($_.sl)-act$($_.act)-tr$($_.trail)" } |
    ForEach-Object {
        [pscustomobject]@{
            set          = $_.Name
            days         = $_.Count
            positive     = @($_.Group | Where-Object { [double]$_.net -gt 0 }).Count
            total_net    = [math]::Round((($_.Group | Measure-Object net -Sum).Sum), 2)
            avg_pf       = [math]::Round((($_.Group | Measure-Object pf -Average).Average), 2)
            total_trades = ($_.Group | Measure-Object trades -Sum).Sum
            skipped      = ($_.Group | Measure-Object skipped -Sum).Sum
            errors       = ($_.Group | Measure-Object errors -Sum).Sum
        }
    } |
    Sort-Object avg_pf -Descending |
    Format-Table -AutoSize

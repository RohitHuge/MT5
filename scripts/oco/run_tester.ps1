param(
  [Parameter(Mandatory = $true)][string]$Ini,
  [string]$SetFile = "",
  [string]$SshHost = "mt5",
  [string]$RemoteDir = "/root/ocosrc",
  [string]$CsvOut = ""
)

$ErrorActionPreference = "Stop"
$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path

# Keep the remote runner in sync
scp "$scriptDir/run_tester.sh" "${SshHost}:${RemoteDir}/run_tester.sh"
scp "$scriptDir/parse_csv.py" "${SshHost}:${RemoteDir}/parse_csv.py"
scp "$scriptDir/compare_csv.py" "${SshHost}:${RemoteDir}/compare_csv.py"
ssh $SshHost "chmod +x ${RemoteDir}/run_tester.sh"

$iniName = Split-Path -Leaf $Ini
scp $Ini "${SshHost}:${RemoteDir}/${iniName}"

$remoteCmd = "bash ${RemoteDir}/run_tester.sh ${RemoteDir}/${iniName}"
if ($SetFile) {
  $setName = Split-Path -Leaf $SetFile
  scp $SetFile "${SshHost}:${RemoteDir}/${setName}"
  $remoteCmd += " ${RemoteDir}/${setName}"
}

ssh $SshHost $remoteCmd

if (-not $CsvOut) { $CsvOut = [IO.Path]::ChangeExtension($Ini, ".csv") }
scp "${SshHost}:/root/.mt5/drive_c/users/root/AppData/Roaming/MetaQuotes/Terminal/Common/Files/oco_trades.csv" $CsvOut
python "$scriptDir/parse_csv.py" $CsvOut

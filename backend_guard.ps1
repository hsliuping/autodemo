$env:PYTHONIOENCODING = 'utf-8'
$env:PYTHONUTF8 = '1'
while ($true) {
    $conn = Get-NetTCPConnection -LocalPort 4756 -State Listen -ErrorAction SilentlyContinue
    if (-not $conn) {
        Start-Process -FilePath 'D:\TradingAgentsCN4.1\vendors\python\python.exe' -ArgumentList 'D:\TradingAgentsCN4.1\app\__main__.py' -WorkingDirectory 'D:\TradingAgentsCN4.1' -WindowStyle Hidden -RedirectStandardOutput 'D:\TradingAgentsCN4.1\logs\guard_out.log' -RedirectStandardError 'D:\TradingAgentsCN4.1\logs\guard_err.log'
    }
    Start-Sleep -Seconds 8
}

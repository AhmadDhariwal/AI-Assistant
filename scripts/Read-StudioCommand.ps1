param([Threading.EventWaitHandle]$Signal, [Diagnostics.Process]$Server)
if ([Console]::IsInputRedirected) {
    $reader = [IO.StreamReader]::new([Console]::OpenStandardInput())
    try {
        while (!$Server.HasExited) {
            $pending = $reader.ReadLineAsync()
            while (!$pending.IsCompleted) {
                if ($Signal.WaitOne(100) -or $Server.HasExited) { return 'stop' }
            }
            $line = $pending.GetAwaiter().GetResult()
            if ($null -eq $line -or $line.Trim() -eq 'stop') { return 'stop' }
            if ($line.Trim() -eq 'pair') { return 'pair' }
        }
    } finally { $reader.Dispose() }
    return 'stop'
}
[Console]::Write('Studio> ')
$line = ''
while (!$Server.HasExited -and !$Signal.WaitOne(75)) {
    while ([Console]::KeyAvailable) {
        $key = [Console]::ReadKey($true)
        if ($key.Key -eq 'Enter') {
            [Console]::WriteLine()
            return $line
        }
        if ($key.Key -eq 'Backspace' -and $line.Length) {
            $line = $line.Substring(0,$line.Length-1)
            [Console]::Write("`b `b")
        } elseif ($line.Length -lt 16 -and $key.KeyChar -match '[a-zA-Z]') {
            $line += $key.KeyChar
            [Console]::Write($key.KeyChar)
        }
    }
}
return 'stop'

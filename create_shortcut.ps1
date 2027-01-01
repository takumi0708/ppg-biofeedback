$desktop = [Environment]::GetFolderPath('Desktop')
$ws = New-Object -ComObject WScript.Shell
$link = $ws.CreateShortcut((Join-Path $desktop 'Still PPG.lnk'))
$link.TargetPath = (Join-Path $PSScriptRoot 'start.bat')
$link.WorkingDirectory = $PSScriptRoot
$link.Description = 'Still PPG - local biofeedback monitor'
$link.Save()

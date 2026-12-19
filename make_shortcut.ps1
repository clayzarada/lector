# Creates "Lector" shortcuts on the Desktop and in the Start menu.
# Run again any time (right-click > Run with PowerShell) if you move the app folder.
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$shell = New-Object -ComObject WScript.Shell
$places = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))
foreach ($dir in $places) {
    $lnk = $shell.CreateShortcut((Join-Path $dir 'Lector.lnk'))
    $lnk.TargetPath = Join-Path $root '.venv\Scripts\pythonw.exe'
    $lnk.Arguments = '"' + (Join-Path $root 'launch.pyw') + '"'
    $lnk.WorkingDirectory = $root
    $lnk.IconLocation = (Join-Path $root 'static\icon.ico')
    $lnk.Description = 'Read German and Latin books with every word explained on hover'
    $lnk.Save()
    Write-Host "Created shortcut in $dir"
    # Same app ID as the window (launch.pyw), so Lector gets its own taskbar button
    & (Join-Path $root '.venv\Scripts\python.exe') (Join-Path $root 'tools\tag_shortcuts.py') (Join-Path $dir 'Lector.lnk')
}

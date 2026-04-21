param($outFile)
$ErrorActionPreference = 'Stop'
$os = Get-CimInstance Win32_OperatingSystem
$totalRamMB = [math]::Round($os.TotalVisibleMemorySize / 1024, 0)
$freeRamMB = [math]::Round($os.FreePhysicalMemory / 1024, 0)
$cores = [Environment]::ProcessorCount

if ($cores -lt 2) {
    "INCOMPATIBLE:Requires at least 2 CPU threads" | Out-File -FilePath $outFile -Encoding ASCII
    exit 1
}
if ($totalRamMB -lt 3000) {
    "INCOMPATIBLE:Requires at least 3GB Total RAM" | Out-File -FilePath $outFile -Encoding ASCII
    exit 1
}

function Get-Recommendation {
    if ($cores -ge 8 -and $freeRamMB -ge 12000 -and $totalRamMB -ge 16000) {
        return 'high'
    }
    if ($cores -ge 4 -and $freeRamMB -ge 5000 -and $totalRamMB -ge 8000) {
        return 'medium'
    }
    return 'low'
}

$options = @('low', 'medium', 'high')
$recommended = Get-Recommendation
$selectedIndex = [Array]::IndexOf($options, $recommended)
if ($selectedIndex -lt 0) { $selectedIndex = 0 }

function Draw-Menu {
    Clear-Host
    Write-Host "========================================" -ForegroundColor Cyan
    Write-Host " Local RAG ChatBot - Resource Configuration" -ForegroundColor White
    Write-Host "========================================" -ForegroundColor Cyan
    Write-Host "System specs:"
    Write-Host "  CPU Threads: $cores"
    Write-Host "  Total RAM:   $totalRamMB MB"
    Write-Host "  Free RAM:    $freeRamMB MB"
    Write-Host ""
    Write-Host "Recommended mode: $recommended" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "Select resource level (Up/Down to navigate, Enter to select, Esc to exit):"
    
    for ($i = 0; $i -lt $options.Length; $i++) {
        $label = $options[$i]
        if ($label -eq $recommended) {
            $label = "$label (Recommended)"
        }
        if ($i -eq $selectedIndex) {
            Write-Host "  > $($label.PadRight(24))" -ForegroundColor Green
        } else {
            Write-Host "    $($label.PadRight(24))" -ForegroundColor Gray
        }
    }
}

Draw-Menu

while ($true) {
    if ([Console]::KeyAvailable) {
        $keyInfo = [Console]::ReadKey($true)
        $key = $keyInfo.Key
        
        if ($key -eq 'UpArrow') {
            $selectedIndex = ($selectedIndex - 1 + $options.Length) % $options.Length
            Draw-Menu
        } elseif ($key -eq 'DownArrow') {
            $selectedIndex = ($selectedIndex + 1) % $options.Length
            Draw-Menu
        } elseif ($key -eq 'Enter') {
            $sel = $options[$selectedIndex]
            
            $requiredRam = 1500
            if ($sel -eq 'medium') { $requiredRam = 2500 }
            if ($sel -eq 'high') { $requiredRam = 4000 }
            
            if ($freeRamMB -lt $requiredRam) {
                Clear-Host
                Write-Host "=== INSUFFICIENT RAM ===" -ForegroundColor Red
                Write-Host "'$sel' mode requires at least $requiredRam MB free RAM."
                Write-Host "You currently have $freeRamMB MB free."
                Write-Host ""
                if ($sel -eq 'low') {
                    Write-Host "This application cannot run on this device with current free RAM."
                    Write-Host "Please close some applications and rerun the application."
                    Write-Host ""
                    Write-Host "Press any key to exit..."
                    $null = [Console]::ReadKey($true)
                    "CLOSE_APPS:" | Out-File -FilePath $outFile -Encoding ASCII
                    exit 1
                } else {
                    Write-Host "Please close some applications to free up RAM, or select a lower mode."
                    Write-Host ""
                    Write-Host "Press any key to return to menu..."
                    $null = [Console]::ReadKey($true)
                    Draw-Menu
                }
            } else {
                Clear-Host
                "SELECTION:$sel" | Out-File -FilePath $outFile -Encoding ASCII
                exit 0
            }
            
        } elseif ($key -eq 'Escape') {
            Clear-Host
            "EXIT:" | Out-File -FilePath $outFile -Encoding ASCII
            exit 1
        }
    }
    Start-Sleep -Milliseconds 50
}

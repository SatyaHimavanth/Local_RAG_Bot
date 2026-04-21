param(
    [string]$OutFile,
    [string]$ResourceMode
)

$ErrorActionPreference = 'Stop'
$os = Get-CimInstance Win32_OperatingSystem
$totalRamMB = [math]::Round($os.TotalVisibleMemorySize / 1024, 0)
$freeRamMB = [math]::Round($os.FreePhysicalMemory / 1024, 0)
$cores = [Environment]::ProcessorCount

$normalizedMode = ''
if ($null -ne $ResourceMode) {
    $normalizedMode = [string]$ResourceMode
}
$normalizedMode = $normalizedMode.ToLowerInvariant()
if ($normalizedMode -eq 'low') {
    "SELECTION:off" | Out-File -FilePath $OutFile -Encoding ASCII
    exit 0
}

function Get-Recommendation {
    if ($normalizedMode -eq 'high' -and $cores -ge 8 -and $freeRamMB -ge 12000 -and $totalRamMB -ge 16000) {
        return 'on'
    }
    if ($normalizedMode -eq 'medium' -and $cores -ge 8 -and $freeRamMB -ge 10000 -and $totalRamMB -ge 16000) {
        return 'on'
    }
    return 'off'
}

$options = @('off', 'on')
$recommended = Get-Recommendation
$selectedIndex = [Array]::IndexOf($options, $recommended)
if ($selectedIndex -lt 0) { $selectedIndex = 0 }

function Get-ModeLabel([string]$value) {
    if ($value -eq 'on') { return 'Enable reasoning' }
    return 'Disable reasoning'
}

function Draw-Menu {
    Clear-Host
    Write-Host "========================================" -ForegroundColor Cyan
    Write-Host " Local RAG ChatBot - Reasoning Option" -ForegroundColor White
    Write-Host "========================================" -ForegroundColor Cyan
    Write-Host "Resource mode: $normalizedMode"
    Write-Host "CPU Threads:   $cores"
    Write-Host "Total RAM:     $totalRamMB MB"
    Write-Host "Free RAM:      $freeRamMB MB"
    Write-Host ""
    Write-Host "Recommended option: $recommended" -ForegroundColor Yellow
    Write-Host ""
    Write-Host "Select reasoning behavior (Up/Down to navigate, Enter to select, Esc to keep recommended):"

    for ($i = 0; $i -lt $options.Length; $i++) {
        $value = $options[$i]
        $label = Get-ModeLabel $value
        if ($value -eq $recommended) {
            $label = "$label (Recommended)"
        }
        if ($i -eq $selectedIndex) {
            Write-Host "  > $($label.PadRight(32))" -ForegroundColor Green
        } else {
            Write-Host "    $($label.PadRight(32))" -ForegroundColor Gray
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
            "SELECTION:$($options[$selectedIndex])" | Out-File -FilePath $OutFile -Encoding ASCII
            exit 0
        } elseif ($key -eq 'Escape') {
            "SELECTION:$recommended" | Out-File -FilePath $OutFile -Encoding ASCII
            exit 0
        }
    }
    Start-Sleep -Milliseconds 50
}

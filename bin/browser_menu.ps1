param(
    [string]$OutFile
)

$Host.UI.RawUI.WindowTitle = "Local RAG - Browser Selection"

$choices = @(
    @{ Name = "Open in Default Browser (Auto)"; Value = "default" },
    @{ Name = "Open in Google Chrome"; Value = "chrome" },
    @{ Name = "Open in Microsoft Edge"; Value = "msedge" },
    @{ Name = "Open in Mozilla Firefox"; Value = "firefox" },
    @{ Name = "Open in Brave"; Value = "brave" },
    @{ Name = "Do not open browser automatically"; Value = "none" }
)

$selectedIndex = 0

function Draw-Menu {
    Clear-Host
    Write-Host "=======================================================" -ForegroundColor Cyan
    Write-Host "                BROWSER SELECTION                     " -ForegroundColor Green
    Write-Host "=======================================================" -ForegroundColor Cyan
    Write-Host "Select which browser to use when the stack completes loading."
    Write-Host "Use UP/DOWN arrows to navigate, ENTER to select."
    Write-Host ""
    
    for ($i = 0; $i -lt $choices.Count; $i++) {
        if ($i -eq $selectedIndex) {
            Write-Host "  > $($choices[$i].Name)" -ForegroundColor Yellow
        } else {
            Write-Host "    $($choices[$i].Name)"
        }
    }
    Write-Host ""
    Write-Host "=======================================================" -ForegroundColor Cyan
}

while ($true) {
    Draw-Menu
    
    $key = $Host.UI.RawUI.ReadKey("NoEcho,IncludeKeyDown").VirtualKeyCode
    if ($key -eq 38) { # UP
        $selectedIndex--
        if ($selectedIndex -lt 0) { $selectedIndex = $choices.Count - 1 }
    } elseif ($key -eq 40) { # DOWN
        $selectedIndex++
        if ($selectedIndex -ge $choices.Count) { $selectedIndex = 0 }
    } elseif ($key -eq 13) { # ENTER
        break
    } elseif ($key -eq 27) { # ESC
        $selectedIndex = $choices.Count - 1
        break
    }
}

$selectedVal = $choices[$selectedIndex].Value
if ($OutFile) {
    Set-Content -Path $OutFile -Value $selectedVal -Encoding ASCII
} else {
    Write-Output $selectedVal
}

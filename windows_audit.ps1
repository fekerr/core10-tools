#!/usr/bin/env pwsh
<#
.SYNOPSIS
    Audit Windows 10 installation, categorize by safety, generate removal plan
#>

$ErrorActionPreference = "Continue"

# Registry paths
$RegistryPaths = @(
    "HKLM:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*",
    "HKLM:\Software\Wow6432Node\Microsoft\Windows\CurrentVersion\Uninstall\*",
    "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*"
)

# Programs NEVER to remove
$SystemCritical = @(
    "Windows",
    "Microsoft .NET",
    "Visual C++",
    "Windows Defender",
    "System",
    "PowerShell",
    "Git",
    "OneDrive"
)

# Safe to remove
$SafeToRemove = @(
    "Candy Crush",
    "Cortana",
    "Solitaire",
    "Xbox",
    "Zune",
    "Photos",
    "Movies",
    "Teams",
    "Skype",
    "Weather",
    "News",
    "Mail",
    "Calendar"
)

Write-Host "🔍 Auditing Windows 10 Installation..." -ForegroundColor Cyan

# Get installed programs
$programs = @()
foreach ($path in $RegistryPaths) {
    $programs += Get-ItemProperty $path -ErrorAction SilentlyContinue |
        Where-Object { $_.DisplayName } |
        Select-Object @{n='Name'; e={$_.DisplayName}}, @{n='Version'; e={$_.DisplayVersion}}, @{n='Publisher'; e={$_.Publisher}}
}

$programs = $programs | Sort-Object -Property Name -Unique | Where-Object { $_.Name }

# Categorize
$critical = @()
$keep = @()
$candidate = @()

foreach ($prog in $programs) {
    $name = $prog.Name
    
    # Check critical
    if ($SystemCritical | Where-Object { $name -like "*$_*" }) {
        $critical += $prog
    }
    # Check safe to remove
    elseif ($SafeToRemove | Where-Object { $name -like "*$_*" }) {
        $candidate += $prog
    }
    # Everything else - keep (developer tools, etc)
    else {
        $keep += $prog
    }
}

# Report
Write-Host ""
Write-Host "📊 Installation Summary" -ForegroundColor Green
Write-Host "  Total programs: $($programs.Count)"
Write-Host "  Critical (keep): $($critical.Count)"
Write-Host "  Safe to remove: $($candidate.Count)"
Write-Host "  Developer/Other (keep): $($keep.Count)"

# Save CSV
$timestamp = (Get-Date).ToString("yyyyMMdd-HHmmss")
$reportPath = "$env:TEMP\windows-audit-$timestamp.csv"
$candidate | Export-Csv -Path $reportPath -NoTypeInformation

Write-Host ""
Write-Host "🗑️  Candidates for removal ($($candidate.Count)):" -ForegroundColor Yellow
$candidate | ForEach-Object { Write-Host "  - $($_.Name) [$($_.Version)]" }

Write-Host ""
Write-Host "💾 Report saved to: $reportPath" -ForegroundColor Green
Write-Host "⚠️  Review before uninstalling!"

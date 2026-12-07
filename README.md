# core10-tools

Windows 10 maintenance toolkit for core10:
- **windows_audit.ps1** - Document installed programs, categorize by safety
- **onedrive_cleanup.py** - Archive OneDrive-backed files, free local disk
- **uninstall_plan.ps1** - Safe uninstall of bloatware (coming soon)

## Quick Start

\\\pwsh
git clone https://github.com/fekerr/core10-tools.git
cd core10-tools

# Step 1: Audit
pwsh windows_audit.ps1

# Step 2: Review CSV, then cleanup
python onedrive_cleanup.py C:\Users\username\Documents C:\Users\username\OneDrive --report-out report.json

# Step 3: (Optional) Coordinate with core11 via fekerr/core10-cleanup repo
\\\

## Tools

| Script | Purpose | Safety |
|--------|---------|--------|
| \windows_audit.ps1\ | List all installed programs, flag candidates for removal | 🟢 Read-only |
| \onedrive_cleanup.py\ | Archive old/duplicate files to OneDrive, free local space | 🟡 Destructive (dry-run first) |

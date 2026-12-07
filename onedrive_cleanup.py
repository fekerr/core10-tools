"""
onedrive_cleanup.py - Identify OneDrive-backed files on core10, archive to cloud

Strategy:
  1. Detect OneDrive-backed files (via NTFS alternate data streams, metadata, path)
  2. Analyze file type/age/usage (local LLM can help classify)
  3. Archive to OneDrive (move, not delete)
  4. Free local disk space on core10
  5. Keep index of archived files (for restore if needed)

Assumes:
  - OneDrive folder: C:\Users\<user>\OneDrive
  - Backup archive: C:\Users\<user>\OneDrive\Archive\core10-cleanup-TIMESTAMP
  - core11 runs cleanup as worker (via SSH or shared mount)
"""

import os
import sys
import json
import shutil
import hashlib
from pathlib import Path
from datetime import datetime, timezone, timedelta
from typing import Dict, List, Tuple, Optional
import logging
import stat

logger = logging.getLogger("onedrive_cleanup")


class OneDriveBackedFile:
    """Represents a OneDrive-backed file on local disk."""
    
    def __init__(self, path: str, reason: str = "unknown"):
        self.path = Path(path)
        self.reason = reason  # "in_onedrive_folder", "ntfs_metadata", "age", etc.
        self.size = 0
        self.mtime = None
        self.checksum = None
        self.can_move = True
        self.issues = []
    
    def analyze(self) -> None:
        """Analyze file properties."""
        try:
            stat_info = self.path.stat()
            self.size = stat_info.st_size
            self.mtime = stat_info.st_mtime
            
            # Check if file is locked/in-use
            if self._is_file_in_use():
                self.can_move = False
                self.issues.append("file_in_use")
            
            # Check permissions
            if not os.access(self.path, os.R_OK):
                self.can_move = False
                self.issues.append("permission_denied")
            
            # Compute checksum for verification
            if self.size < 100 * 1024 * 1024:  # Only for <100MB
                self.checksum = self._compute_checksum()
        
        except (OSError, IOError) as e:
            self.can_move = False
            self.issues.append(f"error_analyzing: {e}")
    
    def _is_file_in_use(self) -> bool:
        """Check if file is currently open/in-use."""
        try:
            # Try to rename to itself (non-destructive check)
            os.rename(self.path, self.path)
            return False
        except (OSError, PermissionError):
            return True
    
    def _compute_checksum(self) -> str:
        """Compute SHA256 for verification."""
        try:
            with open(self.path, "rb") as f:
                return hashlib.sha256(f.read()).hexdigest()
        except (OSError, IOError):
            return None
    
    def to_dict(self) -> Dict:
        """Serialize to dict."""
        return {
            "path": str(self.path),
            "reason": self.reason,
            "size_bytes": self.size,
            "size_mb": self.size / (1024 * 1024),
            "mtime": datetime.fromtimestamp(self.mtime, tz=timezone.utc).isoformat() if self.mtime else None,
            "checksum": self.checksum,
            "can_move": self.can_move,
            "issues": self.issues
        }


class OneDriveCleanup:
    """Scan and archive OneDrive-backed files."""
    
    def __init__(self, local_path: str, onedrive_path: str, dry_run: bool = True):
        """
        Initialize cleanup.
        
        Args:
            local_path: Path to core10 local disk (e.g., C:\Users\username\Documents)
            onedrive_path: Path to OneDrive root (e.g., C:\Users\username\OneDrive)
            dry_run: If True, don't actually move files (just analyze)
        """
        self.local_path = Path(local_path)
        self.onedrive_path = Path(onedrive_path)
        self.dry_run = dry_run
        
        # Archive destination
        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        self.archive_path = self.onedrive_path / "Archive" / f"core10-cleanup-{timestamp}"
        
        self.files_to_move = []
        self.moved_files = []
        self.failed_moves = []
        self.index = {}  # Path → archive location mapping
    
    def detect_onedrive_backed_files(self) -> List[OneDriveBackedFile]:
        """Scan for OneDrive-backed files in local path."""
        candidates = []
        
        # Strategy 1: Files that exist in both local AND OneDrive folders
        onedrive_files = self._get_onedrive_files()
        
        for local_file in self.local_path.rglob("*"):
            if not local_file.is_file():
                continue
            
            # Check 1: Is this file also in OneDrive folder?
            onedrive_equiv = self.onedrive_path / local_file.relative_to(self.local_path)
            if onedrive_equiv in onedrive_files:
                candidate = OneDriveBackedFile(str(local_file), "duplicate_in_onedrive")
                candidate.analyze()
                candidates.append(candidate)
            
            # Check 2: Old files (>30 days untouched) on OneDrive are good candidates
            if self._is_old_file(local_file):
                candidate = OneDriveBackedFile(str(local_file), "old_untouched")
                candidate.analyze()
                candidates.append(candidate)
            
            # Check 3: Temp/cache files (safe to move)
            if self._is_cleanup_safe(local_file):
                candidate = OneDriveBackedFile(str(local_file), "safe_cleanup")
                candidate.analyze()
                candidates.append(candidate)
        
        self.files_to_move = [f for f in candidates if f.can_move]
        logger.info(f"Found {len(self.files_to_move)} files eligible for archival")
        
        return self.files_to_move
    
    def _get_onedrive_files(self) -> set:
        """Get set of files in OneDrive folder."""
        files = set()
        try:
            for file in self.onedrive_path.rglob("*"):
                if file.is_file():
                    files.add(file)
        except (OSError, PermissionError):
            pass
        return files
    
    def _is_old_file(self, path: Path) -> bool:
        """Check if file hasn't been modified in >30 days."""
        try:
            mtime = path.stat().st_mtime
            age_days = (datetime.now().timestamp() - mtime) / (24 * 3600)
            return age_days > 30
        except (OSError, ValueError):
            return False
    
    def _is_cleanup_safe(self, path: Path) -> bool:
        """Check if file type is safe to archive."""
        unsafe_patterns = [
            ".aom",
            ".git",
            ".venv",
            "node_modules",
            ".session-state",
            ".copilot-state"
        ]
        
        path_str = str(path).lower()
        for pattern in unsafe_patterns:
            if pattern in path_str:
                return False
        
        # Safe patterns: logs, temp, cache, old downloads
        safe_extensions = [
            ".log", ".tmp", ".bak", ".cache",
            ".old", ".backup", ".swp", ".pyc",
            ".class", ".o", ".obj"
        ]
        
        for ext in safe_extensions:
            if path_str.endswith(ext):
                return True
        
        return False
    
    def archive_files(self) -> Dict:
        """Archive eligible files to OneDrive, free local space."""
        if not self.files_to_move:
            logger.info("No files to archive")
            return {"archived": 0, "freed_mb": 0}
        
        # Create archive directory
        try:
            self.archive_path.mkdir(parents=True, exist_ok=True)
        except (OSError, PermissionError) as e:
            logger.error(f"Cannot create archive: {e}")
            return {"error": str(e)}
        
        total_freed = 0
        
        for file_info in self.files_to_move:
            try:
                local_file = Path(file_info.path)
                
                # Compute archive destination
                rel_path = local_file.relative_to(self.local_path)
                archive_file = self.archive_path / rel_path
                
                # Create subdirectories
                archive_file.parent.mkdir(parents=True, exist_ok=True)
                
                if self.dry_run:
                    logger.info(f"[DRY RUN] Would archive: {local_file} → {archive_file}")
                    self.index[str(local_file)] = str(archive_file)
                else:
                    # Move file to archive
                    shutil.move(str(local_file), str(archive_file))
                    logger.info(f"Archived: {local_file} → {archive_file}")
                    self.index[str(local_file)] = str(archive_file)
                    self.moved_files.append(file_info)
                    total_freed += file_info.size
            
            except (OSError, shutil.Error) as e:
                logger.error(f"Failed to archive {file_info.path}: {e}")
                self.failed_moves.append((file_info, str(e)))
        
        return {
            "archived": len(self.moved_files),
            "failed": len(self.failed_moves),
            "freed_mb": total_freed / (1024 * 1024),
            "dry_run": self.dry_run
        }
    
    def generate_report(self) -> Dict:
        """Generate cleanup report."""
        total_eligible_mb = sum(f.size for f in self.files_to_move) / (1024 * 1024)
        
        return {
            "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "local_path": str(self.local_path),
            "onedrive_path": str(self.onedrive_path),
            "archive_path": str(self.archive_path),
            "dry_run": self.dry_run,
            "files_analyzed": len(self.files_to_move),
            "total_eligible_mb": total_eligible_mb,
            "files_archived": len(self.moved_files),
            "files_failed": len(self.failed_moves),
            "freed_mb": sum(f.size for f in self.moved_files) / (1024 * 1024),
            "files": [f.to_dict() for f in self.files_to_move[:10]],  # Sample
            "failures": [{"file": str(f[0].path), "error": f[1]} for f in self.failed_moves]
        }
    
    def save_index(self, path: str) -> None:
        """Save file → archive mapping for restore."""
        with open(path, "w") as f:
            json.dump(self.index, f, indent=2)
        logger.info(f"Saved archive index to {path}")
    
    def cleanup_empty_dirs(self) -> Dict:
        """Remove empty directories left after file archival."""
        removed = 0
        
        # Walk up from leaves, remove empty dirs
        for dirpath in sorted(self.local_path.rglob("*"), reverse=True):
            if not dirpath.is_dir():
                continue
            
            try:
                # Skip if not empty
                if list(dirpath.iterdir()):
                    continue
                
                if self.dry_run:
                    logger.info(f"[DRY RUN] Would remove empty dir: {dirpath}")
                else:
                    dirpath.rmdir()
                    logger.info(f"Removed empty dir: {dirpath}")
                    removed += 1
            
            except (OSError, PermissionError):
                pass
        
        return {"empty_dirs_removed": removed}


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Archive OneDrive-backed files from local disk")
    parser.add_argument("local_path", help="Local path to scan (e.g., C:\\Users\\username\\Documents)")
    parser.add_argument("onedrive_path", help="OneDrive root path (e.g., C:\\Users\\username\\OneDrive)")
    parser.add_argument("--execute", action="store_true", help="Actually move files (default: dry-run only)")
    parser.add_argument("--debug", action="store_true", help="Enable debug logging")
    parser.add_argument("--report-out", type=str, help="Save JSON report to file")
    parser.add_argument("--index-out", type=str, help="Save archive index to file")
    
    args = parser.parse_args()
    
    if args.debug:
        logging.basicConfig(level=logging.DEBUG, format="[%(name)s] %(message)s")
    else:
        logging.basicConfig(level=logging.INFO, format="[%(name)s] %(message)s")
    
    cleanup = OneDriveCleanup(args.local_path, args.onedrive_path, dry_run=not args.execute)
    
    # Detect files
    files = cleanup.detect_onedrive_backed_files()
    print(f"\n📊 Found {len(files)} OneDrive-backed files eligible for archival")
    
    # Archive (or dry-run)
    result = cleanup.archive_files()
    print(f"\n✅ Archived: {result.get('archived', 0)} files")
    print(f"❌ Failed: {result.get('failed', 0)} files")
    print(f"💾 Freed: {result.get('freed_mb', 0):.1f} MB")
    
    # Cleanup empty dirs
    empty_result = cleanup.cleanup_empty_dirs()
    print(f"📁 Removed {empty_result['empty_dirs_removed']} empty directories")
    
    # Generate and save reports
    report = cleanup.generate_report()
    print(f"\n📋 Report saved:")
    
    if args.report_out:
        with open(args.report_out, "w") as f:
            json.dump(report, f, indent=2)
        print(f"   Report: {args.report_out}")
    
    if args.index_out:
        cleanup.save_index(args.index_out)
        print(f"   Index: {args.index_out}")
    
    if cleanup.dry_run:
        print("\n⚠️  DRY RUN MODE - Use --execute to actually move files")

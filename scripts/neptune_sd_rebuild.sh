cat > /tmp/neptune_sd_rebuild.py <<'PYTHON'
#!/usr/bin/env python3
"""Safe macOS SD card rebuild with strict 8.3 GCO filenames."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone

def run(*args):
    return subprocess.run(args, check=True, text=True, capture_output=True).stdout

def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()

def inventory(root):
    result = {}
    for directory, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith('._') and d != '.Spotlight-V100' and d != '.Trashes' and d != '.fseventsd')
        for name in sorted(files):
            if name.startswith('._') or name == '.DS_Store':
                continue
            path = Path(directory) / name
            if path.is_symlink():
                raise RuntimeError(f'Symlink unsupported: {path}')
            if not path.is_file():
                raise RuntimeError(f'Non-regular file: {path}')
            rel = path.relative_to(root).as_posix()
            result[rel] = {'sha256': sha256(path), 'size': path.stat().st_size}
    return result

def disk_info(disk):
    return json.loads(run('diskutil', 'info', '-plist', disk).replace('\x00', '')) if False else plist_info(disk)

def plist_info(disk):
    import plistlib
    return plistlib.loads(subprocess.run(['diskutil', 'info', '-plist', disk], check=True, capture_output=True).stdout)

def normalize(stem):
    stem = re.sub(r'[^A-Z0-9]', '', stem.upper())
    return stem or 'PRINT'

def plan_names(items):
    """Flatten G-code files to card root; keep non-print files in backup only."""
    plan = {}
    used = set()
    for original in sorted(items, key=lambda s: (s.casefold(), s)):
        if Path(original).suffix.lower() not in ('.gcode', '.gco'):
            continue
        base = normalize(Path(original).stem)
        candidate = base[:8] + '.GCO'
        if candidate.casefold() in used:
            for i in range(1, 1000000):
                suffix = str(i)
                candidate = base[:8-len(suffix)] + suffix + '.GCO'
                if candidate.casefold() not in used:
                    break
            else:
                raise RuntimeError('Too many filename collisions')
        used.add(candidate.casefold())
        plan[original] = candidate
    return plan

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--disk', required=True, help='Whole external disk, e.g. /dev/disk4')
    parser.add_argument('--backup-dir', help='Existing or new local backup folder (default: mkdtemp)')
    args = parser.parse_args()
    disk = args.disk
    if not re.fullmatch(r'/dev/disk\d+', disk):
        parser.error('Specify a whole disk like /dev/disk4 (not a partition)')
    info = plist_info(disk)
    if info.get('Internal') is not False or info.get('WholeDisk') is not True:
        raise RuntimeError('Refusing to erase: target must be a whole external disk')
    partitions = json.loads('{}')  # reserved for future metadata
    import plistlib
    disk_listing = plistlib.loads(subprocess.run(['diskutil', 'list', '-plist', disk], check=True, capture_output=True).stdout)
    volumes = []
    for entry in disk_listing.get('AllDisksAndPartitions', []):
        if entry.get('DeviceIdentifier') == Path(disk).name:
            for p in entry.get('Partitions', []):
                if p.get('MountPoint'):
                    volumes.append(p['MountPoint'])
    if len(volumes) != 1:
        raise RuntimeError(f'Expected exactly one mounted partition, found: {volumes}')
    source = Path(volumes[0])
    if not source.is_dir():
        raise RuntimeError('Card not mounted')
    if args.backup_dir:
        backup = Path(args.backup_dir).expanduser().resolve()
        backup.mkdir(parents=True, exist_ok=False)
    else:
        backup = Path(tempfile.mkdtemp(prefix='neptune-sd-', dir=str(Path.home())))
    original = backup / 'original'
    print(f'Physical disk: {disk}\nVolume: {source}\nBackup: {backup}', flush=True)
    print('Copying ALL contents, including hidden metadata, into backup...', flush=True)
    shutil.copytree(source, original, symlinks=True, copy_function=shutil.copy2)
    print('Verifying original card against backup (SHA-256)...', flush=True)
    source_files = inventory(source)
    backup_files = inventory(original)
    if source_files != backup_files:
        raise RuntimeError(f'Backup mismatch! Nothing erased. Backup retained at {backup}')
    plan = plan_names(source_files)
    if not plan:
        raise RuntimeError(f'No G-code files found. Nothing erased. Backup: {backup}')
    manifest = {'disk': disk, 'created_utc': datetime.now(timezone.utc).isoformat(), 'original_files': backup_files,
                'print_filename_map': plan, 'note': 'G-code files are renamed and moved to card root; other user files are restored in their original locations, excluding macOS metadata.'}
    (backup / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print('\nPROPOSED PRINT FILENAMES:')
    for old, new in plan.items():
        print(f'  {old}  ->  {new}')
    print(f'\n{len(plan)} print files will be renamed; {len(source_files)-len(plan)} other files will also be restored.')
    print('Other user files are preserved; macOS metadata files are omitted from the printer card.')
    print('IMPORTANT: Backup is on the Mac; do not continue without enough free disk space.')
    expected = f'ERASE {Path(disk).name}'
    if input(f'\nTo erase {disk}, type exactly "{expected}": ').strip() != expected:
        print(f'Cancelled. Backup retained at {backup}')
        return
    # Recheck the device just before erasing.
    latest = plist_info(disk)
    if latest.get('Internal') is not False or latest.get('WholeDisk') is not True or latest.get('MediaName') != info.get('MediaName') or latest.get('TotalSize') != info.get('TotalSize'):
        raise RuntimeError(f'Disk identity changed. Refusing erase. Backup: {backup}')
    print('Formatting FAT32/MBR...', flush=True)
    subprocess.run(['diskutil', 'eraseDisk', 'FAT32', 'NEPTUNE', 'MBRFormat', disk], check=True)
    dest = Path('/Volumes/NEPTUNE')
    if not dest.is_dir():
        raise RuntimeError(f'Formatted volume not found. Backup: {backup}')
    expected_hashes = {}
    for old, record in backup_files.items():
        if old in plan:
            continue
        target = dest / old
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(original / old, target)
        expected_hashes[old] = record
    for old, new in plan.items():
        shutil.copy2(original / old, dest / new)
        expected_hashes[new] = backup_files[old]
    print('Verifying restored G-code files (SHA-256)...', flush=True)
    actual_hashes = inventory(dest)
    if actual_hashes != expected_hashes:
        raise RuntimeError(f'Restore verification FAILED; backup preserved: {backup}')
    subprocess.run(['sync'], check=True)
    subprocess.run(['diskutil', 'eject', disk], check=True)
    print(f'\nSUCCESS. {len(plan)} G-code files restored and verified.\nBackup retained at: {backup}\nManifest: {backup / "manifest.json"}')
    print('Test the printer BEFORE manually deleting the backup.')

if __name__ == '__main__':
    try:
        main()
    except (Exception, KeyboardInterrupt) as exc:
        print(f'\nSTOPPED: {exc}\nAny created backup has NOT been automatically deleted.', file=sys.stderr)
        sys.exit(1)
PYTHON

python3 /tmp/neptune_sd_rebuild.py --disk /dev/disk6
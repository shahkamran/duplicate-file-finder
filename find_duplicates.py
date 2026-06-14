#!/usr/bin/env python3
"""
Duplicate File Finder — Find identical files by content, even with different names.

Uses a three-phase approach for speed:
  1. Group files by size (unique sizes can't be duplicates)
  2. Compare partial hashes (first 4KB) to quickly eliminate non-matches
  3. Compare full SHA-256 hashes to confirm true duplicates

Usage:
    python3 find_duplicates.py /path/to/scan
    python3 find_duplicates.py /path/to/scan --min-size 1024
    python3 find_duplicates.py ~/  --exclude Downloads,Library
    python3 find_duplicates.py ~/Documents --max-size 100M

Author: Kamran Shah
License: MIT
"""

import argparse
import hashlib
import os
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed

__version__ = "1.0.0"

# Directories that are almost never useful to scan for duplicates
DEFAULT_SKIP_DIRS = {
    "node_modules",
    "__pycache__",
    ".venv",
    "venv",
    ".env",
    "env",
    ".tox",
    ".mypy_cache",
    ".pytest_cache",
    ".git",
    ".hg",
    ".svn",
    "Library",
    "Caches",
    "Cache",
    "CacheStorage",
    ".cache",
    ".npm",
    ".yarn",
    ".pnpm-store",
    ".cargo",
    ".rustup",
    ".gradle",
    ".m2",
    ".cocoapods",
    "Pods",
    "DerivedData",
    ".Trash",
    ".Spotlight-V100",
    ".fseventsd",
    "site-packages",
    "vendor",
    "bower_components",
    "dist",
    "build",
    ".next",
    ".nuxt",
    "out",
    "target",
    ".angular",
}

# File extensions to skip by default (dev/build artifacts)
DEFAULT_SKIP_EXTENSIONS = {
    ".js",
    ".ts",
    ".jsx",
    ".tsx",
    ".map",
    ".d.ts",
    ".json",
    ".lock",
    ".log",
    ".pyc",
    ".pyo",
    ".class",
    ".o",
    ".obj",
    ".so",
    ".dylib",
    ".dll",
    ".wasm",
    ".min.js",
    ".min.css",
    ".chunk.js",
    ".bundle.js",
}


def get_file_size(filepath):
    """Return file size in bytes, or -1 on error."""
    try:
        return os.path.getsize(filepath)
    except OSError:
        return -1


def hash_file(filepath, chunk_size=65536):
    """Return SHA-256 hash of a file's full contents."""
    hasher = hashlib.sha256()
    try:
        with open(filepath, "rb") as f:
            while True:
                chunk = f.read(chunk_size)
                if not chunk:
                    break
                hasher.update(chunk)
    except (OSError, PermissionError):
        return None
    return hasher.hexdigest()


def partial_hash(filepath, size=4096):
    """Hash only the first few KB for a quick pre-filter."""
    hasher = hashlib.sha256()
    try:
        with open(filepath, "rb") as f:
            chunk = f.read(size)
            if not chunk:
                return None
            hasher.update(chunk)
    except (OSError, PermissionError):
        return None
    return hasher.hexdigest()


def progress_bar(current, total, width=40, prefix=""):
    """Print a progress bar that updates in place."""
    if total == 0:
        return
    fraction = current / total
    filled = int(width * fraction)
    bar = "█" * filled + "░" * (width - filled)
    percent = fraction * 100
    print(f"\r  {prefix} [{bar}] {percent:5.1f}% ({current}/{total})", end="", flush=True)


def format_elapsed(seconds):
    """Format seconds into a readable duration string."""
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes = int(seconds // 60)
    secs = seconds % 60
    return f"{minutes}m {secs:.0f}s"


def human_size(num_bytes):
    """Format bytes as a human-readable string (e.g., '4.2 MB')."""
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(num_bytes) < 1024:
            return f"{num_bytes:.1f} {unit}"
        num_bytes /= 1024
    return f"{num_bytes:.1f} PB"


def shell_quote(path):
    """Quote a path for safe use in shell commands."""
    return "'" + path.replace("'", "'\\''") + "'"


def parse_size(size_str):
    """
    Parse a human-readable size string into bytes.

    Supports: B, K, KB, M, MB, G, GB, T, TB (case-insensitive).
    Examples: '100K', '10M', '1.5G', '1024'
    """
    size_str = size_str.strip().upper()
    multipliers = {
        "B": 1,
        "K": 1024,
        "KB": 1024,
        "M": 1024**2,
        "MB": 1024**2,
        "G": 1024**3,
        "GB": 1024**3,
        "T": 1024**4,
        "TB": 1024**4,
    }
    for suffix, mult in sorted(multipliers.items(), key=lambda x: -len(x[0])):
        if size_str.endswith(suffix):
            num = size_str[: -len(suffix)]
            try:
                return int(float(num) * mult)
            except ValueError:
                raise ValueError(f"Invalid size value: '{size_str}'")
    try:
        return int(size_str)
    except ValueError:
        raise ValueError(f"Invalid size format: '{size_str}'. Use e.g. 100K, 10M, 1G")


def find_duplicates(
    root_path,
    min_size=1,
    max_size=None,
    exclude_dirs=None,
    exclude_ext=None,
    include_hidden=False,
    no_skip_ext=False,
    jobs=4,
):
    """
    Find duplicate files under root_path.

    Strategy (fast even on large trees):
      1. Group files by size — unique sizes can't be duplicates.
      2. For size groups with multiple files, compare partial hashes (first 4KB).
      3. For files that still match, compare full SHA-256 hashes.

    Args:
        root_path: Directory to scan.
        min_size: Minimum file size in bytes to consider.
        max_size: Maximum file size in bytes (None for no limit).
        exclude_dirs: Additional directory names to skip.
        exclude_ext: Additional file extensions to skip.
        include_hidden: Whether to include hidden files/directories.
        no_skip_ext: If True, don't skip default file extensions.
        jobs: Number of threads for parallel hashing.

    Returns:
        Dict mapping SHA-256 hash to list of file paths (only groups with 2+ files).
    """
    skip_dirs = set(DEFAULT_SKIP_DIRS)
    if exclude_dirs:
        skip_dirs.update(exclude_dirs)

    skip_ext = set() if no_skip_ext else set(DEFAULT_SKIP_EXTENSIONS)
    if exclude_ext:
        skip_ext.update(ext if ext.startswith(".") else f".{ext}" for ext in exclude_ext)

    print(f"Scanning: {root_path}")
    print(f"Minimum file size: {human_size(min_size)}")
    if max_size:
        print(f"Maximum file size: {human_size(max_size)}")
    print(f"Skipping {len(skip_dirs)} directory names (use --no-skip to disable)")
    if skip_ext:
        print(f"Skipping {len(skip_ext)} file extensions (use --no-skip-ext to disable)")
    if include_hidden:
        print("Including hidden files/directories: yes")
    print()

    start_time = time.time()

    # ── Phase 1: Group by file size ──────────────────────────────────────
    print("Phase 1/3: Indexing files by size...")
    size_map = defaultdict(list)
    file_count = 0
    dir_count = 0
    skipped_dirs = 0
    skipped_ext_count = 0

    for dirpath, dirnames, filenames in os.walk(root_path):
        # Filter directories in-place to prevent os.walk from descending
        original_count = len(dirnames)
        if include_hidden:
            dirnames[:] = [d for d in dirnames if d not in skip_dirs]
        else:
            dirnames[:] = [d for d in dirnames if d not in skip_dirs and not d.startswith(".")]
        skipped_dirs += original_count - len(dirnames)

        dir_count += 1
        if dir_count % 100 == 0:
            print(f"\r  Scanned {dir_count} directories, {file_count} files so far...", end="", flush=True)

        for filename in filenames:
            if not include_hidden and filename.startswith("."):
                continue

            # Check file extension against skip list
            if skip_ext:
                lower_name = filename.lower()
                skip = any(lower_name.endswith(ext) for ext in skip_ext)
                if skip:
                    skipped_ext_count += 1
                    continue

            filepath = os.path.join(dirpath, filename)
            if os.path.islink(filepath):
                continue

            size = get_file_size(filepath)
            if size < min_size:
                continue
            if max_size and size > max_size:
                continue

            size_map[size].append(filepath)
            file_count += 1

    print(f"\r  Scanned {dir_count} directories, found {file_count} files.{' ' * 20}")
    print(f"  Skipped {skipped_dirs} directories, {skipped_ext_count} files by extension.")

    # Keep only sizes with more than one file
    candidates = {s: paths for s, paths in size_map.items() if len(paths) > 1}
    candidate_count = sum(len(p) for p in candidates.values())
    unique_count = file_count - candidate_count
    print(f"  Eliminated {unique_count} files with unique sizes.")
    print(f"  Remaining candidates: {candidate_count} files")

    elapsed = time.time() - start_time
    print(f"  ⏱  Phase 1 completed in {format_elapsed(elapsed)}\n")

    if candidate_count == 0:
        print("No potential duplicates found.")
        return {}

    # ── Phase 2: Partial hash filter (first 4KB) ────────────────────────
    phase2_start = time.time()
    print("Phase 2/3: Computing partial hashes (first 4KB)...")
    partial_map = defaultdict(list)
    processed = 0

    all_candidates = [(size, path) for size, paths in candidates.items() for path in paths]

    with ThreadPoolExecutor(max_workers=jobs) as executor:
        futures = {executor.submit(partial_hash, path): (size, path) for size, path in all_candidates}
        for future in as_completed(futures):
            size, path = futures[future]
            ph = future.result()
            if ph:
                partial_map[(size, ph)].append(path)
            processed += 1
            if processed % 200 == 0 or processed == candidate_count:
                progress_bar(processed, candidate_count, prefix="Partial hash")

    print()  # newline after progress bar

    # Keep only groups that still have multiple files
    partial_candidates = {k: v for k, v in partial_map.items() if len(v) > 1}
    partial_candidate_count = sum(len(v) for v in partial_candidates.values())
    eliminated = candidate_count - partial_candidate_count
    print(f"  Eliminated {eliminated} files with unique partial hashes.")
    print(f"  Remaining candidates: {partial_candidate_count} files")

    elapsed = time.time() - phase2_start
    print(f"  ⏱  Phase 2 completed in {format_elapsed(elapsed)}\n")

    if partial_candidate_count == 0:
        print("No duplicates confirmed.")
        return {}

    # ── Phase 3: Full SHA-256 hash ───────────────────────────────────────
    phase3_start = time.time()
    print("Phase 3/3: Computing full file hashes...")
    hash_map = defaultdict(list)
    processed = 0
    total_bytes_hashed = 0

    all_partial = [(key, path) for key, paths in partial_candidates.items() for path in paths]

    with ThreadPoolExecutor(max_workers=jobs) as executor:
        futures = {executor.submit(hash_file, path): (key, path) for key, path in all_partial}
        for future in as_completed(futures):
            key, path = futures[future]
            fh = future.result()
            if fh:
                hash_map[fh].append(path)
                total_bytes_hashed += get_file_size(path)
            processed += 1
            if processed % 50 == 0 or processed == partial_candidate_count:
                progress_bar(processed, partial_candidate_count, prefix="Full hash  ")

    print()  # newline after progress bar
    print(f"  Hashed {human_size(total_bytes_hashed)} of data.")

    elapsed = time.time() - phase3_start
    print(f"  ⏱  Phase 3 completed in {format_elapsed(elapsed)}\n")

    total_elapsed = time.time() - start_time
    print(f"Total scan time: {format_elapsed(total_elapsed)}\n")

    # Collect results — only groups with 2+ identical files
    duplicates = {h: paths for h, paths in hash_map.items() if len(paths) > 1}
    return duplicates


def print_results(duplicates, output_script=None):
    """Print duplicate groups to stdout and write a deletion helper script."""
    if not duplicates:
        print("No duplicate files found.")
        return

    total_wasted = 0
    group_num = 0
    script_lines = [
        "#!/bin/bash",
        "#",
        "# Duplicate file deletion script",
        "# Generated by find_duplicates.py",
        "#",
        "# HOW TO USE:",
        "#   1. Review the groups below.",
        "#   2. Uncomment the 'rm' lines for files you want to DELETE.",
        "#      Keep at least one file from each group!",
        "#   3. Run: bash delete_duplicates.sh",
        "#",
        "",
    ]

    for file_hash, paths in sorted(duplicates.items(), key=lambda x: -get_file_size(x[1][0])):
        group_num += 1
        size = get_file_size(paths[0])
        wasted = size * (len(paths) - 1)
        total_wasted += wasted

        print(f"── Duplicate group {group_num} ({human_size(size)} each, {len(paths)} copies) ──")
        script_lines.append(f"# ── Group {group_num}: {human_size(size)} each, {len(paths)} copies ──")

        for i, path in enumerate(sorted(paths)):
            print(f"  {path}")
            if i == 0:
                script_lines.append(f"# KEEP: {shell_quote(path)}")
            else:
                script_lines.append(f"# rm {shell_quote(path)}")

        print()
        script_lines.append("")

    print(f"{'═' * 60}")
    print(f"Summary: {group_num} groups of duplicates found.")
    print(f"Space that could be recovered: {human_size(total_wasted)}")

    # Write the deletion script
    script_path = output_script if output_script else "delete_duplicates.sh"

    with open(script_path, "w") as f:
        f.write("\n".join(script_lines) + "\n")

    abs_script_path = os.path.abspath(script_path)

    print(f"\n{'═' * 60}")
    print(f"✅ Deletion script written to: {abs_script_path}")
    print(f"{'═' * 60}")
    print()
    print("HOW TO USE:")
    print()
    print("  Option 1: Selectively delete (review first)")
    print(f"    1. Open the script:")
    print(f"         open {shell_quote(abs_script_path)}")
    print(f"    2. Uncomment 'rm' lines for files to delete (keep at least one per group)")
    print(f"    3. Run it:")
    print(f"         bash {shell_quote(abs_script_path)}")
    print()
    print("  Option 2: Delete ALL duplicates (keeps first file in each group)")
    print(f"    1. Uncomment all rm lines:")
    print(f"         sed -i '' 's/^# rm /rm /' {shell_quote(abs_script_path)}")
    print(f"    2. Preview what will be deleted:")
    print(f"         grep '^rm ' {shell_quote(abs_script_path)}")
    print(f"    3. Run it:")
    print(f"         bash {shell_quote(abs_script_path)}")
    print()


def main():
    parser = argparse.ArgumentParser(
        description="Find duplicate files by content (even with different names).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s ~/Documents                        Scan Documents folder
  %(prog)s ~/ --min-size 100K                 Skip files under 100KB
  %(prog)s ~/ --max-size 500M                 Skip files over 500MB
  %(prog)s ~/ --exclude Downloads,Music       Skip specific directories
  %(prog)s ~/ --no-skip                       Don't auto-skip node_modules etc.
  %(prog)s ~/ --no-skip-ext                   Don't auto-skip .js/.ts/.json etc.
  %(prog)s ~/ --include-hidden                Include hidden files/dirs
  %(prog)s /Volumes/USB -o ~/Desktop/dupes.sh Custom output script path
  %(prog)s ~/ --jobs 8                        Use 8 threads for hashing
        """,
    )
    parser.add_argument("path", help="Root directory to scan")
    parser.add_argument(
        "--min-size",
        type=str,
        default="1",
        help="Ignore files smaller than this (e.g., 100K, 10M, 1G). Default: 1 byte",
    )
    parser.add_argument(
        "--max-size",
        type=str,
        default=None,
        help="Ignore files larger than this (e.g., 500M, 2G). Default: no limit",
    )
    parser.add_argument(
        "--exclude",
        "-e",
        type=str,
        default=None,
        help="Comma-separated list of additional directory names to skip",
    )
    parser.add_argument(
        "--no-skip",
        action="store_true",
        help="Don't auto-skip common junk directories (node_modules, .git, etc.)",
    )
    parser.add_argument(
        "--no-skip-ext",
        action="store_true",
        help="Don't auto-skip dev file extensions (.js, .ts, .map, .json, etc.)",
    )
    parser.add_argument(
        "--exclude-ext",
        type=str,
        default=None,
        help="Comma-separated list of additional file extensions to skip (e.g., .xml,.csv)",
    )
    parser.add_argument(
        "--include-hidden",
        action="store_true",
        help="Include hidden files and directories (starting with '.')",
    )
    parser.add_argument(
        "--output",
        "-o",
        type=str,
        default=None,
        help="Path for the deletion script (default: delete_duplicates.sh in current dir)",
    )
    parser.add_argument(
        "--jobs",
        "-j",
        type=int,
        default=4,
        help="Number of parallel threads for hashing (default: 4)",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )
    args = parser.parse_args()

    root = os.path.abspath(args.path)
    if not os.path.isdir(root):
        print(f"Error: '{root}' is not a valid directory.", file=sys.stderr)
        sys.exit(1)

    try:
        min_size = parse_size(args.min_size)
        max_size = parse_size(args.max_size) if args.max_size else None
    except ValueError as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    exclude_dirs = None
    if args.exclude:
        exclude_dirs = [d.strip() for d in args.exclude.split(",")]

    exclude_ext = None
    if args.exclude_ext:
        exclude_ext = [e.strip() for e in args.exclude_ext.split(",")]

    if args.no_skip:
        DEFAULT_SKIP_DIRS.clear()

    duplicates = find_duplicates(
        root,
        min_size=min_size,
        max_size=max_size,
        exclude_dirs=exclude_dirs,
        exclude_ext=exclude_ext,
        include_hidden=args.include_hidden,
        no_skip_ext=args.no_skip_ext,
        jobs=args.jobs,
    )
    print_results(duplicates, output_script=args.output)


if __name__ == "__main__":
    main()

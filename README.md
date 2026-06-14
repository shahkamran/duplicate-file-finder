# Duplicate File Finder

A fast, content-based duplicate file finder for macOS and Linux. Identifies identical files even when they have different names, and generates a safe deletion script to help you reclaim disk space.

## Features

- **Content-based comparison** — finds duplicates by file content (SHA-256), not by name
- **Three-phase approach** for speed on large directory trees:
  1. Group by file size (unique sizes can't be duplicates)
  2. Partial hash comparison (first 4KB) to quickly eliminate non-matches
  3. Full SHA-256 hash to confirm true duplicates
- **Multi-threaded hashing** for fast performance on SSDs
- **Smart defaults** — automatically skips `node_modules`, `.git`, build artifacts, and other junk
- **Safe deletion workflow** — generates a commented-out bash script for review before deleting anything
- **Progress indicators** with time estimates for each phase
- **Flexible filtering** by size, extension, and directory name

## Installation

No installation needed. Just download the script:

```bash
curl -O https://raw.githubusercontent.com/kamranshah/duplicate-file-finder/main/find_duplicates.py
chmod +x find_duplicates.py
```

Or clone the repo:

```bash
git clone https://github.com/kamranshah/duplicate-file-finder.git
cd duplicate-file-finder
```

### Requirements

- Python 3.7+
- No external dependencies (uses only the standard library)

## Quick Start

```bash
# Scan your Documents folder
python3 find_duplicates.py ~/Documents

# Scan home directory, skip files under 100KB
python3 find_duplicates.py ~/ --min-size 100K

# Scan with 8 threads for faster hashing
python3 find_duplicates.py ~/ --min-size 1M --jobs 8
```

## Usage

```
python3 find_duplicates.py [OPTIONS] PATH
```

### Options

| Option | Description |
|--------|-------------|
| `PATH` | Root directory to scan (required) |
| `--min-size SIZE` | Ignore files smaller than SIZE (e.g., `100K`, `10M`, `1G`). Default: 1 byte |
| `--max-size SIZE` | Ignore files larger than SIZE (e.g., `500M`, `2G`). Default: no limit |
| `--exclude, -e DIRS` | Comma-separated directory names to skip |
| `--exclude-ext EXTS` | Comma-separated file extensions to skip (e.g., `.xml,.csv`) |
| `--no-skip` | Don't auto-skip common junk directories |
| `--no-skip-ext` | Don't auto-skip dev file extensions (`.js`, `.ts`, `.json`, etc.) |
| `--include-hidden` | Include hidden files and directories (starting with `.`) |
| `--output, -o PATH` | Custom path for the deletion script |
| `--jobs, -j N` | Number of parallel threads (default: 4) |
| `--version` | Show version number |

### Size Format

Sizes can be specified with suffixes: `B`, `K`/`KB`, `M`/`MB`, `G`/`GB`, `T`/`TB` (case-insensitive).

## Examples

```bash
# Basic scan
python3 find_duplicates.py ~/Documents

# Find large duplicate files (over 10MB)
python3 find_duplicates.py ~/ --min-size 10M

# Scan external drive, save script to Desktop
python3 find_duplicates.py /Volumes/MyDrive -o ~/Desktop/dupes.sh

# Include everything (no auto-skipping)
python3 find_duplicates.py ~/Projects --no-skip --no-skip-ext --include-hidden

# Skip specific directories
python3 find_duplicates.py ~/ --exclude Downloads,Music,Movies

# Limit max file size to avoid hashing huge files
python3 find_duplicates.py ~/ --min-size 100K --max-size 500M
```

## How It Works

### The Three-Phase Strategy

Comparing every file against every other file would be extremely slow. Instead, this tool uses progressive filtering:

```
Phase 1: Size grouping
├── 10,000 files scanned
├── 8,000 have unique sizes → eliminated immediately
└── 2,000 candidates remain

Phase 2: Partial hash (first 4KB)
├── 2,000 files partially hashed
├── 1,500 have unique partial hashes → eliminated
└── 500 candidates remain

Phase 3: Full SHA-256 hash
├── 500 files fully hashed
└── 150 confirmed duplicates in 60 groups
```

This means only a small fraction of files ever need to be fully read, making scans fast even on large directory trees.

### Default Skip Lists

To keep scans focused on user files, these directories are skipped by default:

- Package managers: `node_modules`, `vendor`, `site-packages`, `.cargo`, `.m2`
- Build outputs: `dist`, `build`, `target`, `out`, `.next`
- VCS: `.git`, `.hg`, `.svn`
- Caches: `Cache`, `Caches`, `.cache`, `DerivedData`
- System: `Library`, `.Trash`, `.Spotlight-V100`

And these file extensions are skipped:

- Source maps: `.map`
- Compiled: `.pyc`, `.class`, `.o`, `.so`, `.dll`
- Bundles: `.min.js`, `.min.css`, `.chunk.js`
- Config/lock: `.json`, `.lock`, `.log`

Use `--no-skip` and `--no-skip-ext` to disable these defaults.

## Output

The tool prints duplicate groups to the terminal and writes a `delete_duplicates.sh` script:

```bash
#!/bin/bash
# ── Group 1: 45.2 MB each, 3 copies ──
# KEEP: '/Users/you/Documents/photo.jpg'
# rm '/Users/you/Downloads/photo (1).jpg'
# rm '/Users/you/Desktop/photo_copy.jpg'
```

All `rm` lines are commented out by default. You choose what to delete by uncommenting lines, then run the script.

## Safety

- **Nothing is deleted automatically.** The tool only identifies duplicates and writes a script.
- **All deletions are commented out** in the generated script — you must explicitly uncomment them.
- **The first file in each group is marked KEEP** by default.
- **Review before running.** Always check the script before executing it.

## Performance Tips

- Use `--min-size 100K` or higher to skip tiny files (fastest improvement)
- Use `--jobs 8` on SSDs for better throughput
- Use `--max-size 1G` to skip very large files if you're only looking for medium-sized duplicates
- The default skip lists already exclude most irrelevant files

## Contributing

Contributions are welcome! Please open an issue or submit a pull request.

## License

MIT License — see [LICENSE](LICENSE) for details.

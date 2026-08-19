# permadel

`permadel` is a small, dependency-free command-line tool that tries to make
deleted files harder to recover: it overwrites a file's bytes on disk
(multiple passes, `fsync`-ed after each one) before unlinking it, rather
than just removing the directory entry the way `rm` does.

It is **not** a substitute for full-disk encryption, and it cannot make any
strong guarantee about modern storage. Read the [Limitations](#limitations)
section below before you rely on it for anything that matters.

## Install

Via [ownbox](https://github.com/BogdanStamenovic/ownbox):

```sh
ownbox install permadel
```

Manually, into a virtualenv, editable:

```sh
python -m venv .venv
.venv/bin/pip install -e .
```

This installs a `permadel` console script (requires Python >= 3.10, no
runtime dependencies).

## Usage

```
permadel [OPTIONS] PATH...
```

| Option | Description |
| --- | --- |
| `-n, --passes N` | number of overwrite passes (default: 3, must be >= 1) |
| `-r, --recursive` | allow deleting directories (required for any directory target) |
| `-f, --force` | ignore missing paths, skip the confirmation prompt |
| `--yes` | skip the confirmation prompt |
| `--dry-run` | report what would be destroyed; touches nothing |
| `-v, --verbose` | print per-pass progress and per-file results |
| `-q, --quiet` | suppress all non-error output |
| `--zero` | make the final pass an all-zero write instead of random |
| `--keep` | overwrite contents in place but do **not** unlink the file/folder |
| `--verify` | after deletion, confirm the path is actually gone and report it |
| `--version` | print the version and exit |

Directories are always refused unless `-r/--recursive` is given. Symlinks
are never followed: `permadel` unlinks the link itself and never touches
whatever it points at. A hard stop applies to "protected" paths — a
filesystem root, your home directory, or a mount point — these are refused
even with `--force`.

Without `--yes` (or `--force`), `permadel` prints the full list of targets
and the total byte count and asks you to type `yes` on stdin. If stdin
isn't a terminal and `--yes` wasn't given, it aborts rather than silently
proceeding (so it's safe-by-default in scripts and pipelines).

Exit codes: `0` everything succeeded, `1` one or more targets failed,
`2` usage error or the user aborted the confirmation prompt.

### Examples

Delete a single file with the default 3 passes, after confirming:

```sh
permadel ~/Downloads/old-tax-return.pdf
```

Recursively destroy a directory without prompting, verifying it's gone:

```sh
permadel -r --yes --verify ~/tmp/scratch-project
```

Wipe a file's contents with 7 passes and a final zero pass, but leave the
(now-empty) file in place — useful when something else still holds an open
handle or expects the path to exist:

```sh
permadel -n 7 --zero --keep secrets.env
```

Preview what a recursive delete would touch, without doing anything:

```sh
permadel -r --dry-run ~/tmp/scratch-project
```

Batch-clean a list of files from a script, ignoring ones that are already
gone:

```sh
permadel --force --yes --quiet file1.tmp file2.tmp file3.tmp
```

## Limitations

**Overwriting a file's bytes does not guarantee the old data is
unrecoverable.** Read this before you trust `permadel` with anything
sensitive:

- **SSDs and NVMe drives.** Wear-leveling and TRIM mean the physical flash
  blocks holding your data are usually *not* the ones that get rewritten
  when you "overwrite" a file logically — the drive's firmware silently
  remaps writes elsewhere and the old blocks may sit untouched until the
  device decides to reclaim them. Multi-pass overwriting was designed for
  old magnetic media and gives little to no benefit on flash storage.
- **Copy-on-write filesystems** (btrfs, ZFS, and similar). Writing to a
  file doesn't overwrite its old blocks in place; it writes new blocks and
  updates metadata to point at them. The original data can persist on disk
  indefinitely, especially if a snapshot references it.
- **Journaling filesystems.** Metadata (and sometimes data, depending on
  the journal mode) can be duplicated into the journal, leaving a copy
  outside the file's own extents.
- **Filesystems with snapshots.** Any snapshot taken before the wipe keeps
  its own copy of the old data, completely unaffected by anything
  `permadel` does to the live file.
- **RAID, network, and virtualized storage.** RAID controllers, NAS/SAN
  backends, cloud block storage, and virtual disk images all add layers of
  indirection, caching, and replication that a userspace overwrite cannot
  see through or account for.

In short: on modern storage, in-place overwrite is a best-effort measure,
not a guarantee. It's most meaningful on traditional spinning HDDs with a
plain, non-COW, non-journaled filesystem and no snapshots.

**If you actually need strong deletion guarantees:**

- Use **full-disk encryption** (LUKS, FileVault, BitLocker, etc.) from the
  start. Deleting the encryption key makes all ciphertext on the disk
  unrecoverable, regardless of wear-leveling, COW, journaling, or
  snapshots — this is the real answer for sensitive data.
- To sanitize an entire SSD/NVMe device, use `blkdiscard` or the drive's
  ATA/NVMe **secure-erase** command, not a file-level overwrite tool.

`permadel` is still useful as a "raise the bar" tool — it's strictly better
than a plain `rm` on plain filesystems and plain HDDs — but treat it as a
speed bump, not a guarantee.

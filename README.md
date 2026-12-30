# MementoMori

*Remember you will die.* Home Assistant installations die: SD cards wear out, databases get damaged,
reinstalls happen. **MementoMori keeps your long-term energy history alive** without restoring a whole
Home Assistant backup.

It copies the recorder's **long-term statistics** (the hourly data behind the Energy dashboard and every
statistics graph) to portable files, keeps them on more than one disk, checks them, and restores them into
a new or damaged Home Assistant, joining the old history to the new one without jumps.

> **Status: beta (0.1.0b1).** Copies and checks are read-only for your Home Assistant. Restoring writes
> statistics: it always shows a dry run first and takes a fresh copy before writing.

## What it does

- **Copies**: a full copy every 10 days and a small daily copy (everything since the last full) the other
  days, at the time you choose. If older hours change (a statistics fix, an import), it takes a full copy.
- **Keeps**: daily copies for 20 days, the 6 newest full copies (~60 days) and the first full copy of each
  of the last 4 months. The most complete copy is never deleted, so a fresh, nearly empty Home Assistant
  cannot rotate the good copies away. Folders MementoMori did not create are never touched.
- **Where**: always in `/config/mementomori` (so Home Assistant's own backups include them) and, if you add
  them, in other folders (a USB stick or network storage added in *Settings → System → Storage*) and in
  Home Assistant's **backup locations**: Google Drive, OneDrive, Dropbox, SFTP, WebDAV, Synology and every other
  official integration that stores Home Assistant backups. Set the location up with its own integration first;
  it then shows up in MementoMori's options.
- **Checks**: every copy has SHA-256 checksums, verified right after writing and every week everywhere (copies
  in backup locations are downloaded and checked). A damaged copy elsewhere is replaced from the intact local one.
- **Download**: a button prepares a one-hour link to download the newest copy as a zip.
- **Restores**: into an empty Home Assistant (everything as it was) or into one that already records again
  (older hours are added before HA's own first hour and HA's own counters are shifted so they continue).
  Rows Home Assistant recorded itself are never overwritten.
- **Warns**: copy failed, a folder is missing or full, damaged copies, or the history got smaller.

In backup locations each copy is one `.tar` named like *MementoMori 2026-12-30 03.30 full (energy history
only)*. It shows up in Home Assistant's backup list but holds no configuration: if you try to restore it
from there, Home Assistant refuses with an error (it may wrongly mention a password) and changes nothing.
Restore it with MementoMori's *Restore history* action instead, which downloads it when needed. Home
Assistant's own automatic clean-up never deletes these copies; MementoMori keeps them by its own rules.

Each copy is a folder with `statistics.jsonl.gz` (all data, re-importable), `csv.zip` (one CSV per series
for a spreadsheet), `SUMMARY.txt` and `manifest.json` (checksums).

## Install

**With HACS** (recommended):

1. HACS → ⋮ → *Custom repositories* → add `https://github.com/DioxCorp/MementoMori`, category *Integration*.
2. Open MementoMori in HACS and press *Download*. While only betas exist, open *Need a different version?* in
   the download dialog and choose the newest beta (`v0.2.0b…`). To be offered later betas as updates, enable the
   repository's *Pre-release* switch entity (HACS creates it disabled).
3. Restart Home Assistant, then *Settings → Devices & services → Add integration → MementoMori*.
   Choose the time of the daily copy, any extra folders and the backup locations to use:

   <img src="docs/images/setup.png" alt="MementoMori setup: daily copy time, extra folders and Home Assistant backup locations such as Google Drive" width="500">

**By hand**: copy `custom_components/mementomori` into `/config/custom_components/` and restart.

Requires Home Assistant 2026.12 or newer with the default recorder.

## Entities

| Entity | |
|---|---|
| Status | No copy yet / OK / Error / Copying / Checking / Restoring |
| Last copy | When, kind, rows, size, timings |
| Copies kept | Number and names of copies in the local folder |
| Free space (per folder) | Free space, copies and space used |
| Last check | Copies checked and problems found |
| Problem | On when something needs your attention |
| Copy now / Check copies now / Download last copy | Buttons |
| Performance report (beta) | Beta versions only, see below |

## Restoring after a reinstall

1. Install MementoMori in the new Home Assistant. Add the backup locations and folders that hold your copies
   (Google Drive, SFTP, USB stick, network storage), or keep a downloaded copy file at hand.
2. *Settings → Devices & services → MementoMori → Configure → Restore the history*. Choose a copy from the
   list, or upload a file you downloaded earlier (the `.zip` from MementoMori or the `.tar` from a backup
   location).
3. MementoMori reads and analyses the copy, and writes nothing yet. It shows how many series would be added,
   completed or left alone, and which entities in the copy no longer exist in this Home Assistant.
4. Tick *Yes, write this history* to restore. It takes a full copy first, imports, waits for the recorder and
   reads every series back. A notification shows the result.

*Configure → Download a copy* gives a one-hour link to any copy, including copies kept only in a backup
location. The action **MementoMori: Restore history** does the same from scripts.

A daily copy restores its full copy plus that day.

## Performance report (beta versions only)

Beta versions have a *Performance report* button. It builds a small anonymous report: MementoMori and
Home Assistant versions, simplified hardware (board or CPU, cores, memory, kind of disk), number of series
and rows, sizes, timings and error types. **Never** energy values, entity ids, names, paths, addresses or
location. You can read it before sending it, and nothing is sent unless you do it: the notification opens
an anonymous form (no account needed) with the report filled in.

## License

[MIT](LICENSE).

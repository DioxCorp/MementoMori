"""Pure-Python core of MementoMori (no Home Assistant imports).

- ``backup``: the portable copy format (full and daily differential), CSV export,
  writing a copy folder safely, reading it back and merging a full with a daily.
- ``schedule``: copy names, the catalog of a destination, which kind of copy to
  take today and which copies to delete.
- ``integrity``: SHA-256 manifest, verification and mirroring to other folders.
"""

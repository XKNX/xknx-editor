# Recover

**Recover** (`recover/`): reconstruct a project by scanning an individual-address range off the bus; opened from the menu or the Welcome screen.

The scan asks many addresses at a time whether somebody is there (`probe_overlapping`), as each silent one can take 6 s, and after each block of addresses reads those that answered one after the other.

`packages/editor-app/src/xknxeditor/app/plugins/recover/unanswered.py` tells which devices of the project did not answer the scan or could not be read (from `Probe.outcome`), `in_project.py` beside it whether those found are in the project open now, with the same application.

A number of module instances (tiles, messages) the device keeps no copy of is found by what it holds in the bytes of further instances (`_find_counts` in `packages/recover/src/xknxeditor/recover/parameters.py`). It is raised only when that explains all of these bytes; otherwise they count as differing and name the setting (`DifferingByte.beyond`), since a full download would clear them.

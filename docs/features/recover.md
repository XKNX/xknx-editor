# Recover

**Recover** (`recover/`): reconstruct a project by scanning an individual-address range off the bus; opened from the menu or the Welcome screen.

The scan asks many addresses at a time whether somebody is there (`probe_overlapping`), as each silent one can take 6 s, and after each block of addresses reads those that answered one after the other.

`packages/editor-app/src/xknxeditor/app/plugins/recover/unanswered.py` tells which devices of the project did not answer the scan or could not be read (from `Probe.outcome`), `in_project.py` beside it whether those found are in the project open now, with the same application.

An entry counts as added only while the project still has the device (`RecoverService.is_applied`): after an undo or a deletion it can be added again, but never by itself, as the user took it out. A new result of an added device, from Search Again or from reading it again, goes through `_replace_added`, so both keep what was changed by hand and a loaded KNX Secure key. A device that was in the project before is never replaced: nothing tells what the user set there.

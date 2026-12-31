# Recover

**Recover** (`recover/`): reconstruct a project by scanning an individual-address range off the bus.

The scan asks many addresses at a time whether somebody is there (`probe_overlapping`), as each silent one can take 6 s, and after each block of addresses reads those that answered one after the other. Nobody is asked while a device is read.

`packages/editor-app/src/xknxeditor/app/plugins/recover/unanswered.py` tells which devices of the project did not answer the scan or could not be read (from `Probe.outcome`), `in_project.py` beside it whether those found are in the project open now, with the same application.

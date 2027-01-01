---
name: fix-application-download
description: >-
  Compare an ETS group-monitor dump of a successful KNX application download
  with the image xknx-editor would write, and fix the download code until they
  match. Use when a device rejects what a download wrote (LoadCompleted or
  another load object enters ERROR), or the user supplies an ETS telegram log,
  group monitor export, or .log.xml of a working programming. Not for timeouts,
  lost connections, or a download refused before anything was written.
---

# Fix an application download

ETS is the reference. A failed editor download does not say which byte the device rejected. Get a group-monitor XML of ETS programming the same device successfully, then make the editor send the same bytes.

Do not change download code before that dump has been compared. Do not invent the missing bytes from the editor log alone.

## What to ask for

Ask for all of these before editing:

1. The ETS group-monitor dump of a **successful** full application programming of this device, saved as XML. The file is a `CommunicationLog` whose `Telegram` elements carry `RawData`. A screenshot or the editor log is not a substitute.
2. The saved project (`.xknx`) that was programmed. Unsaved parameter edits are invisible to the compare.
3. The device individual address (`1.1.4`).
4. The editor failure line, when they have it (`object 3 entered ERROR state` and the address). It says which load finished last; it does not say which byte was wrong.

The ETS run must use the same parameters, group links, and application as the project. If ETS was programmed from a different configuration, say so and stop. The dump holds one full download from its first telegram to the restart: the monitor starts before ETS does, and a second download of the device goes into another dump. A device programmed with KNX Data Secure cannot be compared, its telegrams are encrypted (the script says so).

## Compare

From the repository root:

```bash
uv run python packages/download/tools/compare_download_capture.py \
  --ets /path/to/ets-group-monitor.xml \
  --project /path/to/project.xknx \
  --device 1.1.4
```

The catalog default is the editor's `catalog.xknxcatalog`. Pass `--catalog` when it lives elsewhere, and `--password` when the project is protected.

The script runs the editor's own `download()` offline, against a device that answers from the dump (`packages/download/tools/capture_replay.py`), with the image, factory image, second application program, mask procedures and access key the GUI uses. No telegram is sent. The device answers as it answered ETS, in the same order: a load state, a busy flag or a value it did not take. What ETS wrote and what the editor writes go through the same simulated device, so relative segments (System B) are compared where the device placed them, and the fill of an allocation counts for both.

Exit 0 and `RESULT match` means that all of this is the same:

- every memory byte, with none that only one of the two writes, and none changed that ETS read and left (`diffs`, `uncovered`, `would overwrite`, `only the editor writes`, `or reads`), and the values a byte gets on the way (`written other values before`), such as the flag that stops and starts a BCU 1 application;
- the load events, property writes and restarts, in order (`the sequence differs`, `-` ETS, `+` editor);
- between which load events each write of a byte comes, and on which side of a write to a byte that gets several values (`written at another step`);
- the access level, which is not worse than the one ETS got.

Two things count as the same: the editor compares first and leaves out a byte that is right already where ETS writes it, and ETS leaves out what it read to be there where the editor writes it.

Anything else is a difference to fix. It does not tell why a device takes a while or drops telegrams: timing, telegram lengths, reads and the verify mode are not compared. Nor is the order of the other memory writes and of property writes between two load events.

- `RESULT incomplete` (exit 1): nothing differs, but telegrams from or to the device could not be decoded or are missing (their numbers skip some), so what they did is unknown. Record the download again. It also comes with differences when answers of the device do not belong to the request before them: then the dump lists requests behind their answers and has no sequence numbers to put them in order by. Within a connection the script does that itself.
- `the editor gets access level`: the saved project lacks the key ETS opened the device with.

- `the editor's download stopped`: the simulated device answered something the editor does not accept, or the dump holds no answer. Everything after that step is missing, so start there. A dump without `PID_TABLE_REFERENCE` answers (property `n/7`) does not tell where a relative segment is.
- `the editor asked the device what the dump does not tell`: an empty answer was given. Only of interest when something differs.
- Coupler filter tables, IP settings and what a manufacturer's plug-in configures are made by the GUI, not by this script: ETS writing them shows as differences. The script points out a product with a plug-in.

Read [reference.md](reference.md) only for a hint the script actually prints.

## Fix

Classify the mask before editing code. The device's mask version is on the application (`MaskVersion`, `MV-0705`). Its `features` and `resources` are in `packages/download/src/xknxeditor/download/mask_resources.json`. The module comment in `packages/download/src/xknxeditor/download/resources.py` says what each flavour changes in the download: address space is where the resource sits, flavour is which realisation it is, and `PropertyMappedLsms` chooses property transport even when a `LoadControl_M112` memory address is also published.

- Dispatch on the feature or flavour the mask already has (`PropertyMappedLsms`, `AssociationTable_M112`, `GroupObjectTable_Bcu11`, `LoadControl_M112`, `AddressTable_SystemB`).
- A flavour that is already implemented is a regression test for that flavour. Add the device under the existing test, and stop.
- A flavour the bundled table does not list is a change to `packages/download/tools/gen_mask_resources.py`, regenerated from `knx_master.xml`. A `HawkConfigurationData` with `LegacyVersion` set is the old view of the same mask (MV-07B0's second block). The generator keeps the block that has no legacy version.
- `LegacyPatchManufacturerIdInTaskSegment` is an application option. Product XML addresses of a `Pointer` resource are the maximum layout.
- Do not add a manufacturer test or a new set of mask ids. That is the branch the flavour table replaces.

Change only the mismatch the script reports.

- `group_object_communication` or `communication_bit`: the group-object overlay. See reference.md.
- `HINT task-segment application id`: `_task_segment` in `procedure.py`. See reference.md.
- `the sequence differs` with equal bytes: the load procedure, not the image. Look at how `merge.py` resolves the controls and `procedure.py` runs them.
- `uncovered` or `would overwrite`: a segment the editor writes differently from ETS. Follow the address back to the load-control record printed above it (which LSM, which absolute segment) and then to the code that fills that segment.
- `written other values before` or `written at another step`: the order of the load procedure's writes, not the image. Compare the sequence of the two around that address.
- `other`: do not guess a flag or manufacturer fix. Diff those addresses against the ETS sequence and the segment they sit in.

Lock the corrected byte with a test next to the existing download tests (`packages/download/tests/`). Re-run the script until it prints `RESULT match`. A unit test is not a substitute for that.

To compare the recording again after later changes, keep it as a local test case: `tools/download_cases/README.md`.

Restart the editor before a device retry (`uv run python -m editor_gui.main`). A process started earlier is still on the old library. Ask for a full download. A failed `LoadCompleted` can leave the device partially loaded; a later successful ETS programming is what restores it, so the retry has to be a full download too.

Do not commit unless the user asks.

## How a failure is shaped

`object N entered ERROR state (expected LOADED)` is the first load whose completion the device rejected. Earlier loads in that run succeeded. N is the load-procedure index (LSM), not a group-object number. The script's load-control list is the ETS sequence for those same indexes: `UNLOAD`, `LOAD`, `ABS_DATA` / `ABS_TASK` / `DATA_RELATIVE`, `COMPLETE`.

When the only image diffs are flag bytes, the parameter encoder is already right. The device checksums the segment it was given; a missing trailing CRC field is not the bug.

Address and association tables that ETS only reads are already correct on the device. A diff there matters when the editor would write a different byte (`would overwrite`).

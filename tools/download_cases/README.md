# Download test cases

Check that the editor's download still writes what ETS wrote. A test case is one device: the
ETS recording of its download and what the project sets for it. No bus is needed, and nothing is
sent. The comparison is that of `packages/download/tools/compare_download_capture.py`.

Cases stay on your computer, in the folder `download-cases` beside the editor's catalog
(`--cases` for another one). Do not add them to this repository, except for a very specific
extract that covers something no other test does.

## Record

1. Use a **test project with made-up names and addresses** and without KNX Secure or a BCU key.
2. Start the group monitor of ETS, then download the whole application (Download All) once.
3. Stop the monitor after the device has restarted, and save the recording as XML.
4. Open the project in the editor and save it as `.xknx`, without changing anything. The
   product has to be in the editor's catalog.

One recording holds one download of the device. KNX IP devices, couplers and products configured
by a plug-in are of little use here: the comparison does not cover their extra data.

## Create a case

```sh
uv run python tools/download_cases/download_cases.py create \
  --ets recording.xml --project project.xknx --device 1.1.4
```

The case is a folder with two text files, `ets.xml` and `device.json`.

- **Kept:** the telegrams from and to the device, its parameter values, group object flags and
  group addresses, and which application program it needs. The product data itself is not copied.
- **Removed:** other bus traffic, names, descriptions, times, and the serial number of the device
  (it is replaced by zeros; the comparison does not need it).
- **Refused:** keys in the project or in the telegrams of the device, its IP settings, an
  incomplete recording, a serial number in memory, and names of the project (from four characters)
  in what ETS wrote. `--keep-names` allows the names, for a case you keep to yourself.

The finished case has to compare exactly like the whole recording, otherwise it is not created. One
that differs from ETS is created and says so.

**Before you pass a case on:** the individual addresses and the group addresses stay in it. They
are part of the memory ETS writes, and checksums cover them, so they cannot be replaced. The
parameter values stay too, also a PIN or a password among them, which the tool cannot recognize. It
lists the values with letters for you to check.

## Compare

```sh
uv run python tools/download_cases/download_cases.py compare
```

This prints one line per case and the totals: `match`, `differs`, `failed` (the case cannot be read
or the download crashed) or `skipped` (the catalog lacks the product data; the line names the
application and its version). `--details` adds the full report of what differs. The exit code is 1
when a case differs or failed.

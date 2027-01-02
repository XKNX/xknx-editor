---
name: implement-manufacturer-tool
description: >-
  Rebuild or extend a manufacturer's configuration app or plug-in (DCA) for a
  KNX device in xknx-editor. Use when adding such a tool, a device tab or a
  plug-in provider, or when supporting another application version or brand of
  a device the editor already has a tool for.
---

# Implement a manufacturer's tool

A manufacturer's tool sets up what the parameters of a device do not cover. Its data sits in real projects and devices, so a wrong guess can cost the user a configuration.

## Rules

- **Write it yourself.** No code, files, texts, pictures or product data of the manufacturer go into the repository. Test with small devices you make up. Real files stay on your computer, their tests are skipped without them.
- **Independent of the user interface.** Rules, state, questions and texts are in `xknxeditor.app`. A window only draws them and hands back what the user did, so the tool works in every user interface, also in MCP.
- **Say what you know and how.** Tell apart what a file or recording shows, what you concluded, and what is open. Write only what is known; show the rest read only and say so.
- **Keep what you do not understand.** Unknown fields and versions survive reading, changing and copying. Data that cannot be read completely is refused and stays as it is.
- **No bus access unless asked.** Then check the application in the device before the first write, and never send an action twice that must not happen twice (search, reset, assigning addresses).

## 1. See what exists

- "Features" in `AGENTS.md` and the file in `docs/features/` it names.
- Issue 1693 on GitHub lists the tools done, open and taken.
- Often the device is another brand of one the editor knows. Compare the application's number, version and parameters first: a new profile may be all it needs. Do not assume that another version is built the same.

## 2. Find out where the configuration is

This decides how the tool is built.

| Where | Example |
|---|---|
| Only in the application's parameters | `griesser` |
| In data the app stores in the project | `beg_dali` |
| In both, which have to agree | `griesser_jax` |
| In a configuration of its own that decides on the group objects | a provider in `plugin_providers/`, such as `gira_lkext.py` |
| Only in the device, changed over the bus | `abb_ibus` |
| In a file of the app beside the project | `packages/gira-x1` |

The best evidence are projects saved with the manufacturer's app that differ in one setting. Ask for them early.

## 3. Decide how much to support

Showing, changing, programming and recovering are separate steps. Showing alone is useful and safe. State what the editor covers in `manufacturer_tool.py`, which also tells the user when the manufacturer's app is still needed.

## 4. Build it

1. The format and the rules of the device, without a project: `packages/vendor` or `packages/dali`.
2. The operations: a mixin in `service_mixins/`. Each change is one undo step. Setting what is set already changes nothing.
3. What a user interface shows: `view.py`, and `session.py` for the state between clicks, such as the selection and open questions, in a folder of the tool beside `griesser` and `abb_ibus`. Use the blocks in `tab_blocks.py`. Say what something means, not how it looks. Look for values with a special meaning: a number for "not set", or two settings kept in one value.
4. The window in `editor_gui/plugins/project/ui/`: drawing only, without importing `xknxeditor.vendor` or `xknxeditor.dali`. `BlockDrawer` in `tab_blocks.py` there draws the blocks.
5. The MCP tools, with the same operations. A missing or unknown argument is refused. Removing something has to be said explicitly.

If the blocks do not fit, such as for a tree or a grid of tiles, add a block that other tools can use too, and mention it in the pull request.

## 5. Go through what happens to the data

These were forgotten most often:

- **Copies:** what belongs to one device (address, id, lamps found) must not get into a copy (`plugin_copy.py`). What a copy does not get is told. A device that has a configuration of its own keeps what was found on its line when another one is pasted onto it.
- **Application update** (`kept_data.py`): the data stays. A version you do not know is no reason to drop it: keep it and show it read only. Only what breaks the device in the new version goes.
- **Data that is lost,** here or with Replace Device, is named to the user.
- **Another device is selected** while a dialog is open or an action runs: the answer must not go to the new one.
- **Project data:** empty, older, damaged and of an unknown version. Export and import again.

Add an entry with a small device to `DATA` in `test_manufacturer_data.py`. It checks copies, updates and unknown fields by the same rules for every tool.

## 6. Finish

- Run the tests of the tool, `test_manufacturer_data.py`, `test_import_layers.py` and `test_translations.py`.
- A line in "Features", and a file in `docs/features/` only for what the code does not show.
- In the pull request: what the evidence is, what was tried on a real device, and what was not.

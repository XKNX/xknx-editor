# Griesser JAX Actuators

**Griesser JAX actuators** (applications 7001/7003/7006/7009; tab "Griesser JAX" of the device editor, `project/ui/griesser_jax.py`, read in `packages/editor-app/src/xknxeditor/app/plugins/project/service_mixins/griesser_jax.py`, model in `xknxeditor.vendor.griesser.jax`): read only, the configuration of Griesser's JAX app from the binary data `device_config_data` (status, device settings, each channel's function stack highest priority first with settings, inputs and outputs, a click on a group object number shows it), whether the parameters hold it (MD5 of the configuration in the sector parameters against the stored hash, only in the app's mode `FormatType` 1), the active group objects of the `GO<nnnn>` parameters and the firmware modules of `PID_CapabilitiesRequested`.

- `griesser_jax` is cached by revision, the panel makes its texts once per summary.
- The normal download programs it, `manufacturer_tool` coverage partial.
- Labels in the gettext domain `griesser_jax`.
- MCP `project_griesser_jax` (read).

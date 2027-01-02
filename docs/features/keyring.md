# Keyring

**Keyring** (`keyring/`, "KNX Secure" menu → own window): import a `.knxkeys` (password), browse decrypted backbone/interfaces/GA-keys/devices, and **export/convert** it under a new keyring password.

Uses this project's own verified `xknxeditor.datasecure` crypto (decrypt/verify + re-encrypt/re-sign), not xknx's read-only loader.

Feeds `device_security(ia)` (tool key) into secure programming, and the secrets of tunnels and routing (`ip_secrets`, `backbone_key`) into the connection. A loaded keyring is runtime-only (never persisted into the project).

**Export Keyring from Project…** writes the open project's own keys (backbone, tool keys, tunnels, group keys) as a `.knxkeys` (`ProjectService.export_keyring`, MCP `project_export_keyring`); shown when the project needs a password. Devices without product data are in it with their Tool Key; their tunnels, and devices without an individual address, are left out and named in a toast (MCP: `without_tunnels`, `without_address`).

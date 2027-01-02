# Health

**Health** (`health/`, RightSpace): actionable checks (missing/duplicate IA, missing catalog apps, unlinked com-objects, GAs without DPT, no/multiple senders) via `HealthService` (cached by project generation and revision).

Every `Finding` has a `check` id (`CHECKS`), the list is grouped by it (large groups start closed).

Checks can be hidden per project (`health.json`, by project GUID).

Export… writes CSV.

Group objects of another size than the data type of their group address are found by `type_sizes.find_size_mismatches`, also right after an edit or import of the type (`ProjectService.noticing_size_mismatches`, one message per edit through `take_notices`, `size_mismatches` over MCP).

A GA has a value source also via Home Assistant, Group Monitor writes from outside the project (`MonitorService.group_writers`) or the editor-only flag `written_by_another_program` on the GA or a group range above it.

MCP `project_health*`, `project_set_group_*_written_by_another_program`.

A line or segment whose devices need more than its power supplies give (`bus_load.BusCurrents`) leads to the Topology (`ProjectService.show_segment`).

Keyring-derived checks not yet included.

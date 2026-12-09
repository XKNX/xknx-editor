# Building project data for Home Assistant

On a cache miss the model can load product programs, evaluate device trees and
module arguments, and assemble the data that Home Assistant consumes. The editor
queues that work so the status bar and the rest of the interface can keep rendering.

## Thread ownership

| Stage | Owner | State |
| --- | --- | --- |
| Capture | Render thread | Under the shared project/catalog I/O guard (`io_guarded`), capture the working SQLite path, project password, completed device-calculation IDs, catalog factory, project generation and revision, catalog generation and ordered product languages, and destination format. The guard is nonblocking. |
| Build | One worker per HA link service | Copy committed pages with SQLite online backup. Open the copy and a separate catalog session on this thread. Build with private devices, application wrappers and evaluators. Load programs, build digests and export inputs, assemble the model, and adapt its format here. |
| Publish | Render thread | Reacquire the guard without blocking. Check all captured generations, the revision and the format. Transfer refreshed derived export-cache rows and enqueue the model. The link serializes the payload off the render thread. |

An evaluator holds mutable parameter, module and visibility state. The same
evaluator can be used repeatedly by GUI panels, so handing a live device to the
worker would permit simultaneous mutation. The private project and catalog
sessions give the worker its own evaluators. The worker shares the existing
digest and parse caches, which retain their own synchronization and cache keys.
It uses the active working database, including the local mirror where one exists.

An edit invalidates the captured revision and leaves the request queued for the
same project. Closing the project signals cancellation and drops its request.
Copying and device processing check cancellation between units of work. A parser
call already in progress may finish before the worker exits. The result is
discarded even if the worker completes before observing cancellation. A project
open or import holding the I/O guard delays capture and publication.

MCP calls touching the live services use `run_locked`, which dispatches through
the main-thread executor under the same guard. The project-model read tool now
captures and validates on that executor and builds on its MCP worker. The
existing HA status tool reports `building`, `sending`, and `failed` with its
usual error field. The manual send tool waits through both active states.

## Status and timing

The HA menu, status bar and status tooltip show the translated
“Preparing project data for Home Assistant…” indicator, using the existing
warning color for active work. Native and browser UI use the same render path.
The worker wakes the browser frame loop when the result is ready.

Headless edited-tree fixture, two devices, three fresh projects for each path.
Each run removed the parse cache and cleared the process digest cache after
reopening the fixture. The baseline uses the HA service and builder from
`af42e1b9`, including its digest preparation worker and synchronous assembly.
Both paths poll every 5 ms. Times are wall-clock milliseconds, from the first
poll to a fake link accepting the payload. The longest call measures time
inside the send or poll call. Other test jobs were running on the two-core host.
Network time, renderer scheduling, and the 26-device project were outside this run.

| Path | Longest calling-thread time, three runs | Total time to enqueue, three runs |
| --- | --- | --- |
| Baseline | 788.3 / 515.8 / 461.9 | 4986.2 / 2781.3 / 2592.6 |
| Worker | 99.9 / 49.6 / 73.1 | 4328.6 / 3330.0 / 3395.0 |

The worker uses temporary disk space for one SQLite copy and memory for its
private devices and catalog session. Under contention, SQLite may repeat pages
in the online backup, and the Python runtime and OS can still delay frame
scheduling. Cancellation remains cooperative.

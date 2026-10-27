# CorelDRAW workspace and process playback

Run the existing shared server, then open `http://127.0.0.1:18765/studio`.
The UI uses the official MCP TypeScript SDK against the same `/mcp` endpoint.
No extra model/provider, agent loop, remote web service or background cleaner is
installed. Native content remains in CorelDRAW's CDR document.

Choose an already open document or adopt an existing live session. Check its
name, bound page and confirmed revision. Pause stops subsequent batches; the
current command group finishes. Resume rereads native content before accepting
new writes. Undo/redo is limited to this session's verified command groups and
refuses to undo an intervening human edit.

The three modes are quick completion, progressive objects and saved-order
stroke presentation. `set_display_mode` selects future capture: objects/strokes
save native SVG and PNG snapshots after a verified batch. `record_process` on
`apply_operations` explicitly overrides capture for that request. If capture
fails, the native edit can still be committed; its warning says not to resubmit
the edit. A later `render_preview(include_vector=true, request_id=...)` can attach
a matching snapshot after its fingerprint is checked.

Only committed, hash-verified snapshots enter replay. Existing PNG-only records
are shown as batch states; missing path/order data is not invented. Vector replay
uses actual command/object order and native exported geometry. Fill-only shapes
and text appear at object completion. The motion is explicitly a presentation
animation, never evidence of the original author's hand motion. The end state
uses the exact native PNG. Play, pause and seek make no model calls or native
changes. The offline HTML carries its own assets and blocks network connections.
Saved recordings remain selectable after restarting the server; a native document
must always be rebound explicitly before editing.

Save the source explicitly before creating a checkpoint. CorelDRAW 2019's
`SaveAsCopy` retargets its source, so this implementation verifies saved native
bytes by reopening a copy. It retains an immutable copy by content hash and
stores a checkpoint ID. New checkpoints are selected automatically. Restore
checks bytes and native content, opens a new working copy and binds a new
session. It keeps the original window and unsaved human edits. Retry using the
same request ID only after inspecting its durable receipt; unknown outcomes must
be reconciled first. Checkpoints from an earlier process can be used after an
explicit reattach to the same source path.

For “only edit the selection,” select objects in CorelDRAW and ask the agent to
call `inspect_objects(use_selection=true)`. It returns stable IDs and container
paths from that bound document. Empty selection stays empty. `region_mm` scopes
inspection to page-relative millimetre bounds; it returns objects whose bounding
boxes intersect that region. These are read scopes: the subsequent typed patch
must still name explicit objects and allowed changes.

Browser assets are bundled locally: MCP SDK 1.32.2 (MIT), Vivus 0.4.6 (MIT) and
DOMPurify 3.4.17 (Apache-2.0 choice of its dual license). esbuild 0.28.2 is used
only to build. Exact transitive versions/integrities and licenses are included
under `server/ui/`. DOMPurify 3.4.16 was rejected by the dependency audit and
replaced with the upstream security patch. SVG is sanitized and runs inside an
opaque-origin iframe with network disabled and nonce-restricted scripts. Native
layer/paint order is retained; path tracing uses overlay copies.

To rebuild browser assets, run `node scripts/build_ui.mjs`, install the prepared
`work/ui-build` lock with `npm ci --prefix work/ui-build --ignore-scripts`, then
run `node scripts/build_ui.mjs --build`. Node/npm is unnecessary for normal use.

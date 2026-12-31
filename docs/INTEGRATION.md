# Connecting AI apps

Install the tool first, see the [README](../README.md#install), then run `coreldraw-live-mcp` once in a Command Prompt. It prints the line for Claude Code and Codex and the JSON for other apps.

## Where the JSON goes

| App | Place |
| --- | --- |
| Claude Desktop | Settings → Developer → Edit Config |
| Cursor | `%USERPROFILE%\.cursor\mcp.json` |
| Windsurf | `%USERPROFILE%\.codeium\windsurf\mcp_config.json` |
| Gemini CLI | `%USERPROFILE%\.gemini\settings.json` |
| VS Code | `Ctrl+Shift+P` → **MCP: Add Server** → **Command (stdio)**, then the path of the `.exe` |

If the file already lists other servers, add only the `coreldraw` entry. Restart the app afterwards.

## Several apps or chats at the same time

Only one chat can control a CorelDRAW window at a time. A second one gets the message that another app already controls it. To let several share it, start one service in a Command Prompt and leave the window open:

```bat
coreldraw-live-mcp --transport streamable-http --port 18765
```

Then connect every app to its address instead of the `.exe`:

```bat
claude mcp add --scope user --transport http coreldraw http://127.0.0.1:18765/mcp
codex mcp add coreldraw --url http://127.0.0.1:18765/mcp
```

The service only answers on your own computer. It has no password, so use it on a computer you trust. Start it again after a restart.

Working from the source folder, `Run.cmd install`, `Run.cmd start` and `Run.cmd config` do the same with a hidden process. [integrations/codex.toml](../integrations/codex.toml) and [integrations/dsh.patch.yml](../integrations/dsh.patch.yml) are the entries for Codex and DSH. These commands never change the settings of your AI app.

## Settings

| Environment variable | Meaning |
| --- | --- |
| `COREL_MCP_HOME` | Folder for the program and its records. Default: `%LOCALAPPDATA%\coreldraw-live-mcp` |
| `COREL_OUTPUT_ROOT` | Only allow saving and exporting inside this folder. Default: no limit |
| `COREL_ATTACH_POLICY` | `attach_or_launch` lets the tool start CorelDRAW. Default: it only connects to an open one |
| `COREL_CORELDRAW_APP_NAME` | Use a certain version, for example `CorelDRAW.Application.21` for 2019 |

## Edit a complex document

1. For a CDR that is not open, use `open_existing_document` with its exact
   absolute path; it reuses an already-open document without discarding unsaved
   edits. For an open CDR use `list_open_documents` and `attach_open_document`.
   Opening does not save or modify the source file. To keep a source untouched,
   save the opened document to a new path before making edits.
2. `inspect_objects` with `text_query` or stable `shape_ids`; use the returned
   revision. Detailed curve nodes are optional. Ordinary inspection gives a
   signature of all native curve elements, including control points/flags.
3. Submit a small typed `apply_operations` batch with a stable `request_id`.
   Full document preservation checks still run. `response_scope=changed`
   reduces the response sent to the model; it does not reduce verification.
4. On `OUTCOME_UNKNOWN`, query `get_operation_status`. Keep the same request ID
   and reconcile its receipt; do not resend using a new ID.
5. Use `view_document` with optional `region_mm={x,y,width,height}` for an inline
   native PNG. Region coordinates use top-left millimetres, independent of
   native document units. The tool refuses a full-page substitute if ROI export
   fails. Preview has an unchanged-state check.
6. Save explicitly; then checkpoint/export as needed. Rebind after restart or
   reopen. StaticIDs are not permanent business IDs across reconstruction.

### Bitmap references and existing layers

Use `corel_capabilities(include_operation_schema=true)` to read the current typed
operation schema. In `apply_operations`, `bitmap.import` takes an absolute local
PNG/JPEG/BMP/TIFF path, page-relative `bounds`, an optional `name`, `layer` and
`source_sha256`. The file is hashed before and after import; a supplied hash must
match. `bitmap.trace` targets an existing top-level bitmap in a separate batch,
keeps the original, and returns the generated IDs, curve count and node count.
For example:

```json
{"op":"bitmap.trace","shape_id":"123","trace_type":"line_art","detail_percent":50,"name":"traced"}
```

Tracing produces native vector shapes, not recognized text or a geological
interpretation. Inspect the output against the source. `shape.move_to_layer`
targets a top-level object or a whole group and an existing editable layer; it
does not extract nested objects. Moving layers can change visual stacking even
when the objects' geometry is unchanged. Preview before saving.

`shape.boolean` takes two top-level vector objects, `source_id`, `target_id` and
`mode` (`union`, `intersect`, or `subtract`) in its own batch. It keeps both
inputs and creates one native result; `subtract` removes the source's overlap
from the target. Inspect the result before deciding whether to remove inputs.

DSH's installed Node PTC runtime has a 120,000 ms default program deadline,
separate from the MCP client's tool timeout. In `run_code`, set `timeoutMs` to
400,000 for this complex-map workload (the installed maximum is 600,000).
Use one expensive Corel call per program. This is a native per-call parameter;
it does not require a global runtime patch. `inspect_objects` uses `text_query`,
not `text_contains`. The installed DSH tools layer forwards successful native
image blocks into deferred model context automatically; keep those blocks
intact rather than printing base64 as text. A canceled program
can invalidate its MCP transport session; reconcile any durable request before
reconnecting. The shared service's journal is authoritative for native writes.

PTC program results must be lossless JSON. A preview returns content blocks and
may omit `structuredContent`; returning `{structuredContent: undefined}` fails
that outer program even though the native image has arrived. Return parsed text
metadata plus a boolean, or use `null` for a missing field:

```javascript
const result = await tools.mcp__coreldraw_local__view_document({
  session_id, width_px: 1000, region_mm: {x, y, width, height}
});
return {
  metadata: JSON.parse(result.content.find(block => block.type === 'text').text),
  hasImage: result.content.some(block => block.type === 'image')
};
```

The installed DSH MCP client may prepare a JPEG attachment from the PNG for its
model. Keep both the native PNG hash and the host attachment identity in evidence;
the converted attachment is not the original PNG byte stream.

## SVG import fidelity

`core/svg_import.py` resolves language switches using the W3C SVG first-matching
child rule, preserving the raw original and existing geometry/IDs/styles.
Unsupported feature/extension conditions require explicit resolution.

For the public complex map case, keep the native imported physical dimensions
and fit the page to the figure. Geometry-only resizing in Corel 2019 can leave
stroke widths unchanged; `Outline.ScaleWithShape` also faulted on that host.
The accepted path avoids those setters and does not resize the imported content.
After a fresh SVG import, save the native CDR, close and reopen that task copy,
then establish the editing baseline. On the public map, the first native reopen
adjusted bounds on 13 original Arial number labels by 0.0027 mm (and their 13
parent groups). An independently imported, completely unedited control reproduced
the same 52 field differences. This is a host import/serialization effect; no
geometry tolerances were relaxed to hide it. Both saved/reopened documents must
pass the same full preservation and native checkpoint comparison. Keep the raw
SVG and the initial failure evidence.
Corel 2019 can also export those editor-only linespacing/role placeholders as
malformed `COREL_TOKEN` pseudo-elements. SVG export validates the complete XML,
removes only that confirmed Sodipodi pattern, then validates again. Unknown
malformed content fails explicitly. No paths, text or rendering styles are
rewritten; the original native failure is retained in the acceptance evidence.
CDR is the editable master. SVG/PDF are exchange/display outputs, not a promise
of all native relationships surviving a roundtrip.

## Stop and recover

Close the Command Prompt window of a service you started yourself. From the source folder:

```powershell
.\Run.cmd stop --check
.\Run.cmd stop
```

The stop entry checks process identity and refuses shutdown while any journal
request is queued, running or has an unknown outcome. It leaves CorelDRAW open.
An interrupted write must be reconciled against native readback/checkpoints
before its receipt is closed. A restart requires a fresh document binding.

To remove the integration, remove only the block between the two
`coreldraw-local managed endpoint` markers from each host config, or compare the
saved originals with the current files. Preserve later unrelated user changes;
do not blindly overwrite the whole current config with an older backup.

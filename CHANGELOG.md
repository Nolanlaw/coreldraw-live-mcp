# Changelog

## 0.6.0 (2026-12-31)

**English**

- Installs with one command, without a source checkout or edited paths. Running `coreldraw-live-mcp` prints how to connect Claude, Codex and other apps.
- CDR files, PDFs and pictures can be saved to any folder you name. Checkpoints and the edit history survive an update.
- An optional component reads text in pictures.
- Errors name the argument that is wrong and how to correct it.
- The code is split into smaller modules, with more tests.
- New READMEs in Chinese and English with pictures and troubleshooting.

**中文**

- 一条命令就能安装，不用下载源码或修改配置路径。运行 `coreldraw-live-mcp` 会直接给出接入 Claude、Codex 等软件的命令。
- CDR、PDF 和图片可以保存到你指定的任何文件夹。更新以后，存档点和操作记录都还在。
- 可以加装组件来读取图片里的文字。
- 参数填错时会说明是哪一项、该怎么改。
- 内部代码按功能拆分成小模块，补充了测试。
- 重写中英文说明，配上效果图和常见问题。

## 0.5.0+local2019 — native tooling expansion (2026-11-04)

- Add editable native page duplication, deletion and reordering, including
  verification of local layers and rollback after a failed postflight check.
- Expand native tables with cell formatting, margins, fill, alignment and
  row/column distribution; protect neighboring content and reject overflow.
- Support paragraph bullets and drop caps with native undo/redo checks.
- Generate editable rose diagrams, stratigraphic columns, REE patterns, spider
  diagrams and stereonets from explicit data, with input metadata and references.
- Include bounded creation/editing and verification for additional shapes,
  text flows, styles, symbols, fills, effects and print preflight operations.
- Retain the COM style-reader fallback; the optional host-bound CPG accelerator
  is not part of the portable source package.

- Add native arc/pie creation with full ellipse-frame readback and v21 clockwise
  sweep normalization. Expose local node movement and cusp/smooth/symmetric types;
  verify unselected subpaths, other nodes and nonadjacent control handles.
- Add bounded native contour creation, parameter readback and generated child
  geometry. Traverse contour groups and use direct native reads when their CQL
  uniform-colour query is unavailable. Unknown effect details remain unmodeled.
- Extend the existing transactional MCP contract with multistop fountains,
  uniform transparency/blends, native polygons, duplicate/flip/skew/order/align,
  PowerClip add/extract, ungroup and layer flags. Add dash/cap/join/arrow options.
- Add explicit character ranges and native format-run readback. Verify final
  character state after all setters; reject unavailable font faces and preserve
  neighboring characters and mixed formatting.
- Protect native primitive display curves and resolved text paints. Preserve
  the original bound page after append; activate a newly bound page before
  fingerprinting. Scope native selection-dependent alignment to its target.
- Add clean-only, revision-checked closure of the exact bound document.
- Preserve all 57 readable/writable native PDF settings without logging private
  values; restore the v21 legacy zero version via native Reset and full readback.
- Use bound-document PDF export, verify native settings and restore coupled
  compatibility options. Validate real 3 mm PDF boxes, Unicode/font embedding
  and the CMYK output intent independently; do not imply certified preflight.
- Run real Codex CLI and isolated native DSH model clients through save/reopen
  and inline previews.
- Reuse complete transaction snapshots for bounded inspection, validation and
  fingerprints; share one request-local shape index and verify native undo/redo
  with two complete reads. Failed postflight validation restores the owned group.
- Allow a configurable 900-second native budget, up to 1800 seconds, and generate
  1830-second client configurations. Keep unknown writes journaled and never replay
  them automatically; do not equate a timeout with a cancelled native operation.

## 0.4.2+local2019 — native text, layer and bitmap workflow (2026-10-28)

- Refresh native text ranges after length-changing edits, and read back captured
  character formatting including font position, shifts and strikethrough.
- Open an existing CDR by absolute path without desktop automation; reuse an
  already-open copy and preserve any unsaved edits.
- Add transactional moving of existing top-level shapes and groups between
  editable layers, including destination and protected-object checks.
- Import local bitmap references with SHA-256 verification and invoke the
  documented native bitmap trace while retaining the source. Generated curve
  objects are accounted for in transaction preservation and undo/redo checks.
- Native trace is geometric vectorization; it does not infer editable text or
  domain semantics from a raster image.
- Add two-shape native union/intersection/subtraction to verified transactions;
  preserve both inputs. Correct the legacy profile's ShapeRange method error.

## 0.4.1+local2019 — portable Windows source distribution (2026-10-27)

- Add project-relative Install/Start/Stop/Doctor/Config/Workspace/Demo command
  entries backed by Python's standard library; retain the tested dependency lock.
- Validate Python 3.12 x64 and the project-local venv. Installation uses public
  PyPI, supports a prepared wheelhouse and never writes a global client profile.
- Wait for HTTP readiness, reuse an owned running service, reject unrelated
  listeners and verify process creation time, root and command before stopping.
  Keep the SQLite unfinished-request guard and the Corel documents open.
- Add English/Chinese quick starts, an original schematic preview, contribution,
  troubleshooting, security and publishing instructions plus Windows GitHub CI.
- Export only reviewed public source/assets and bundled third-party licenses.
  Generate a per-file manifest and SHA-256 sidecar without overwriting a delivery.
- Verify fresh public-PyPI installation in a relocated Unicode/space/quote path,
  source tests and native HTTP create/read/image/save/checkpoint/replay behavior.
  Original complex-figure and actual host results are reused where interfaces
  are unchanged; no new Codex/DSH model run or public upload is implied.

## 0.4.0+local2019 — native workspace and three presentation modes (2026-10-27)

- Extend the shared MCP with a local workspace using the official TypeScript SDK;
  native writes still enter the existing document-bound STA queue.
- Add immediate progress/session metadata, quick/object/stroke display modes,
  native SVG+PNG batch capture and persistent recording selection after restart.
- Reuse Vivus for stroke tracing and DOMPurify 3.4.17 plus native CSSOM for isolated
  SVG presentation. Reject remote resources and active content; ship licenses/lock.
- Keep only confirmed batches on an immutable sequence, unaffected by preview updates.
- Register content-addressed native checkpoints. Restore a selected checkpoint as
  a new verified working copy, retaining original unsaved human work; deduplicate requests.
- Reread native content before resuming after handoff. Expose native selection and
  page-relative region scopes without expanding empty selection.
- Verify real workspace buttons, native preservation, timed playback, keyboard/mobile,
  hostile SVG isolation and offline replay. Historical failures remain evidence.
- Keep the existing public complex-figure and actual Codex/DSH acceptance; no change
  to their original input, current CDR or host model/provider/permission defaults.

## 0.3.1+local2019 — shared clients and complex-figure acceptance (2026-10-27)

- Reuse FastMCP HTTP and both hosts' native MCP clients with one STA writer.
- Add scoped object/text inspection and native region PNG previews with unchanged-state checks.
- Batch constant metadata queries through Corel CQL and hash every native curve element;
  retain control points, node types and flags rather than sampling coastlines.
- Return changed objects by default after a batch while still verifying the whole document.
- Resolve SVG language switches according to W3C SVG rules before native import.
- Strictly validate SVG exports and remove only Corel 2019's confirmed malformed
  Sodipodi linespacing/role metadata tokens; never recover arbitrary broken XML.
- Save/reopen fresh SVG imports before establishing the native editing baseline;
  independent untouched controls distinguish importer serialization from edits.
- Retain imported physical dimensions to avoid geometry-only stroke scaling and a
  Corel 2019 Outline.ScaleWithShape setter fault found during complex-map testing.
- Add accurate MCP read-only annotations, shared hidden launch/stop entries and
  a stop guard for unfinished native requests.
- Add minimal host configuration fragments with compare-before-replace/readback
  and original config recovery. Models, providers and credentials are retained.
- Keep source distribution separate from the public map's CC BY-SA 2.5 license.
- Host-run results, public-figure checks and remaining version/feature boundaries
  are recorded in RELEASE_VALIDATION.md and the local acceptance evidence.

## 0.3.0+local2019 — CorelDRAW 2019 source preview (2026-10-27)

Local-fork changes based on CubicDev1/corel-mcp commit
235affbfc76c1fb24bae152f52628d888eb42845. Original copyright and NOTICE are retained.

- Load installed native constants, preserve API units/origins, and bind documents/pages explicitly.
- Add typed curves/connectors, surgical text edits and explicit missing-glyph font ranges.
- Verify patch intent/preservation, command-group rollback and scoped undo/redo.
- Persist stable request receipts; query timeouts without blind duplicate writes.
- Verify saved clean native checkpoints by hashes and native reopen on Corel 2019.
- Build offline replay from committed previews; add bound inline MCP image content.
- Fix preview/export helpers that changed the caller's document unit, exposed by the inch regression.
- Replace directory-wide distribution with a reviewed source allowlist and per-file archive manifest.
- Bind legacy layout getter closures explicitly; full configured F/B lint checks pass.
- Add a non-overwriting, relocated project MCP configuration generator.
- Retain explicit limits: real business complex figures, broader host/client versions, region previews,
  automated layout/generation, print certification and stable-release gates remain open.

Inline image delivery follows the Apache-2.0 approach in Anhfurev/coreldraw-mcp's
server/tools/vision.py, integrated into this fork's bound, verified read path.

## 0.2.2 — Release hygiene and export timeout

### Fixed

- Ensured HTTP/HTTPS startup logs render URLs without literal braces.
- Applied a 300-second timeout to every direct export, preview, and batch-export COM call.
- Removed machine-specific `.mcp.json` and stale v0.1.0 context documents.
- Removed assistant/harness scaffolding from the distributable project tree.
- Added an explicit release builder with deny-list validation.
- Expanded Ruff F/B checks to the complete `server` and `tests` trees.
- Completed English tool-facing strings in `text.py` and `export.py`.

## 0.2.1 — Runtime hardening

### Fixed

- Fixed all seven single-file export closures that raised `UnboundLocalError`.
- Preview/export no longer changes selection, layer visibility, or printable state.
- Zero open documents is reported as a healthy connected state.
- Added lazy CorelDRAW attachment after server startup.
- Added external document fingerprints and active-page shape indexing.
- Disabled blind retries for mutations and added longer export timeouts.
- Added overwrite protection and optional `COREL_OUTPUT_ROOT` enforcement.
- Added FastMCP decorator-based tool registration, CI, and export/session regression tests.
- Split optional agent, data-merge, and HTTPS dependencies.

## 0.2.0 — Live Edit Core

### Added

- Compact live-edit MCP tool profile.
- Explicit document sessions and revision checks.
- Recursive document inspection with stable CorelDRAW shape IDs.
- Atomic `apply_operations` transaction engine.
- Separate attach, create, save, Save As, preview, export, undo, redo, and detach tools.
- Structured error metadata and platform-independent unit tests.
- Phased implementation and release-gate documentation.

### Fixed

- Double top-left/CorelDRAW Y conversion during reference reconstruction.
- Nested STA tool calls that could block for the COM timeout.
- Automatic launch of another CorelDRAW instance during live-edit attachment.
- Implicit Save As to `output/saved_document.cdr` in the new live API.
- Large default tool catalog used by the bundled agent.

### Compatibility

- Set `COREL_TOOL_PROFILE=legacy` to expose the 0.1.x tools during migration.
- The production default is `COREL_TOOL_PROFILE=compact`.
- The default attach policy is `COREL_ATTACH_POLICY=existing_only`.

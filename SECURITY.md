# Security and responsible use

This bridge grants the local MCP client access to native CorelDRAW document
operations. Run it only for clients and local projects you trust. The default
service binds to 127.0.0.1; public Internet hosting is outside this release's scope.
Keep document/page bindings, typed operations and normal client approvals enabled.

Install and configuration commands do not edit client credentials or providers.
Configuration examples contain only the named loopback MCP entry. Logs and generated
outputs may contain filenames or document text; keep them private and redact reports.

The process stop entry verifies project, native command and process creation time.
It refuses recorded queued/running/unknown writes. Stop only after the clients are
idle; do not close CorelDRAW during an operation. Unknown outcomes must be reconciled
against receipts and native content before retrying a write.

SVG playback uses DOMPurify, a restricted native CSS parser, an opaque-origin iframe
and CSP. It is presentation only. Keep dependencies current; a clean audit is a
point-in-time result, not a guarantee for arbitrary future files or versions.

Use private vulnerability reporting if the future GitHub repository enables it.
Otherwise ask the maintainer for a private channel without posting the exploit or
private files. No security contact address is invented by this distribution.

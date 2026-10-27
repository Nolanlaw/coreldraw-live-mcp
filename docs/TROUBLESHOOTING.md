# Troubleshooting

Run Doctor.cmd first. The diagnostic is read-only and does not launch CorelDRAW.

| Symptom | Action |
| --- | --- |
| Python is missing or wrong architecture | Install Python 3.12 x64 from python.org; rerun Install.cmd. The CMD entry also accepts an existing project venv. |
| Install cannot reach PyPI | Check normal network/proxy access. Do not disable TLS. An administrator can prepare wheels and use Run.cmd install --wheelhouse PATH; nothing is installed globally. |
| Corel ProgID is not registered | Open the installed CorelDRAW once. This release tests CorelDRAW.Application.21; a different --progid requires separate compatibility checks. |
| Port is already in use | An unrelated service is not adopted or stopped. Inspect your running instances. Advanced users may choose --port 18766 and use the same port in client configuration. One Corel instance still permits only one writer. |
| Start is slow or a process exists without Ready | Read logs/shared-stderr.log. Startup can take several seconds. Start refuses to duplicate its existing process. |
| Client does not show coreldraw_local | Merge the printed configuration into that client's actual active profile, then reload MCP or reopen an idle client session. Existing provider/model settings remain in place. |
| Corel document is not found | Open that CDR in CorelDRAW and explicitly bind it by exact path/name. Rebind after reopening a document or restarting the service. |
| Revision conflict after manual editing | Inspect the current native document before planning the next patch. Resume rereads state after a pause. |
| OUTCOME_UNKNOWN or a timeout | Query the same request ID. Do not resend the edit under a new ID. Stop refuses unfinished recorded writes. |
| Checkpoint requires save | Save the current mother explicitly. Corel 2019's SaveAsCopy association is unsafe; this version uses verified saved native bytes. |
| Missing glyphs | Use a font with the required characters and an explicit fallback when necessary. Fonts are not redistributed. |
| DSH large-document call cancels at 120 seconds | Use the native per-program timeoutMs:400000 and one expensive Corel call per program. The object search argument is text_query. |
| Computer was restarted | Run Start.cmd. No auto-start task is installed. |

The supported workflow is in README.zh-CN.md and INTEGRATION.md. Configuration
samples and this source distribution do not include a model or API subscription.

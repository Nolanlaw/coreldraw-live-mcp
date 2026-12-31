# Troubleshooting

| Problem | What to do |
| --- | --- |
| “Could not attach to existing CorelDRAW” | Open CorelDRAW and a document, then ask again. The tool does not start CorelDRAW by itself. |
| Another app already controls this CorelDRAW | Close the other chat, or share one service as described in [INTEGRATION.md](INTEGRATION.md#several-apps-or-chats-at-the-same-time). |
| The document is not found | Open the CDR file in CorelDRAW and name it exactly. Do the same after closing and reopening it. |
| “Revision conflict” after you changed something by hand | This protects your changes. Ask the AI to look at the document again and continue. |
| A step timed out, or its outcome is unknown | Let the AI check that step before repeating it. CorelDRAW may have finished it. |
| A checkpoint asks you to save first | Save the document once. Checkpoints are made from the saved file. |
| Missing characters | Choose a font that contains them. CorelDRAW 2019 cannot save some rare characters. |
| Another version of CorelDRAW | Only CorelDRAW 2019 (64-bit) has been tested. If the wrong one is found, set `COREL_CORELDRAW_APP_NAME`, see [INTEGRATION.md](INTEGRATION.md#settings). |
| The port is in use (shared service) | Start it with another number, for example `--port 18766`, and use the same number in your AI apps. |
| DSH stops a long call after 120 seconds | Set `timeoutMs: 400000` for that call and do one expensive step per program. |

## Reading text in pictures

`analyze_reference_image` finds colours and areas without any extra component. To let it read text as well, install the tool with its picture components (about 200 MB more):

```bat
uv tool install --python 3.12 "coreldraw-live-mcp[reconstruction] @ https://github.com/Nolanlaw/coreldraw-live-mcp/archive/refs/heads/main.zip"
```

The recognition models are included, nothing else is downloaded, and pictures stay on your computer. Ask the AI to use the engine `rapidocr-v6`.

## Working from the source folder

Run `Doctor.cmd` first. It only reads and does not start CorelDRAW.

| Problem | What to do |
| --- | --- |
| Python is missing or has the wrong architecture | Install 64-bit Python 3.12 and run `Install.cmd` again. |
| Install cannot reach PyPI | Check the network or proxy. An administrator can prepare the files and use `Run.cmd install --wheelhouse PATH`. |
| The service is slow to start, or never gets ready | Read `logs/shared-stderr.log`. Starting takes a few seconds. |
| The computer was restarted | Run `Start.cmd` again. Nothing starts by itself. |

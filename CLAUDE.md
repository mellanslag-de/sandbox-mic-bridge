# sandbox-mic-bridge

Host microphone for Claude Code `/voice` in Docker Sandboxes (`sbx`) on macOS. `README.md` is the user documentation and the source of truth for commands.

## Files

- `mic-server.py`: host server on `127.0.0.1:47130`, starts SoX `rec` per connection. Creates the token file on first start.
- `kit/sbx-mic.yaml`: `sbx` kit (schema v3, mixin). One install step writes the `arecord` stand-in (its source is embedded here), its config and Claude Code's voice settings. Plus the network rule for `localhost:47130`.
- `sbxc`: optional wrapper. It must stay a thin layer over the server and the kit: nothing may work only through `sbxc`.

Python standard library, SoX and `sbx` only. No build step.

## Facts the code depends on

Claude Code (2.1.335) without a sound card records through `arecord`:

- `arecord --version` must exit 0
- probe: `arecord -f S16_LE -r 16000 -c 1 -t raw /dev/null`. A failed probe disables voice for the whole Claude Code process, so the stand-in answers it without network and exits 0.
- recording: `arecord -f S16_LE -r 16000 -c 1 -t raw -q -`, raw PCM on stdout until SIGTERM
- voice mode needs `voiceEnabled: true` and `voice: {enabled: true, mode: "hold"}` in `~/.claude/settings.json`

Check these first when voice breaks after a Claude Code update.

`sbx` (0.55):

- The sandbox reaches host port `47130` as `host.docker.internal:47130`. Policy rules name it `localhost:47130`.
- `sbx kit add` ignores `files:` entries. Keep the kit to `install` steps.
- The kit name comes from the directory name, so the kit argument is the unqualified `micToken`.
- `integrates: ["claude"]` runs the install step after the Claude kit has written `~/.claude/settings.json`.
- `sbx kit pack` / `push` reject schema v3 kits.
- Under a `deny-all` policy the kit's rule is enough. Transcription goes to `api.anthropic.com`, which the Claude kit allows.

macOS gives a recorder in an app without microphone access silence (samples -1..1), not an error. The server logs `silence only` then.

## Rules

- Bind to `127.0.0.1` only.
- No secret in the repository. The token lives in `~/.config/sbx-mic/kit-args` (`SBX_MIC_HOME` overrides the directory). Only `load_token` in `mic-server.py` creates it.
- The microphone is open only while a client is connected. Keep `--max-seconds`, `--max-clients` and the send timeout.
- The stand-in's source must contain `sbx-mic`. `sbxc` uses it to detect a set-up sandbox.
- Never create a sandbox with this repository as its workspace: code in it could change scripts that run on the host.
- English for code, messages and docs.
- The README states only tested behavior. Test a claim instead of writing "untested" or "should work".

## Testing

No test suite. Verify end to end, from an empty scratch directory:

```bash
sbx kit validate <repo>/kit --kit-arg micToken=00000000000000000000000000000000
python3 <repo>/mic-server.py                                                     # terminal 1
sbx run claude --kit <repo>/kit --kit-args-file ~/.config/sbx-mic/kit-args       # terminal 2
sbx exec <sandbox> sh -c 'timeout 2 "$HOME/.local/bin/arecord" -f S16_LE -r 16000 -c 1 -t raw -q - | wc -c'   # > 0
```

- Every recording shows `MIC ON` / `MIC OFF` with byte count in the server output.
- Driving Claude Code from a script needs a pty with a window size. A held key is a space about every 30 ms.
- `sbx kit add` asks for approval and fails under `--no-input`. Leave that prompt to the user.
- Network policies are global for all local sandboxes. Ask before changing them for a test, and restore them.
- Remove test sandboxes and their kit images afterwards (`sbx rm -f`, `sbx template ls`, `sbx template rm --force`).

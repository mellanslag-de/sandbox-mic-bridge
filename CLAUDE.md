# sandbox-mic-bridge

Voice input for coding agents inside sandboxes without an audio device. A host server streams the microphone over loopback TCP, a stand-in for the recorder command inside the sandbox fetches the stream.

Supported today: Claude Code `/voice` in Docker Sandboxes (`sbx`) on a macOS host. `README.md` is the user documentation and the source of truth for commands.

## Files

- `mic-server.py` — host server. Listens on `127.0.0.1:47130`, starts SoX `rec` per connection. Creates the token file on first start.
- `kit/sbx-mic.yaml` — `sbx` kit (schema v3, `kind: mixin`). One install step that writes the `arecord` stand-in, its config and Claude Code's voice settings into the sandbox, plus the network rule for `localhost:47130`. The stand-in's source is embedded in this file.
- `sbxc` — optional comfort wrapper (Python). Creates the sandbox with the kit, offers `sbx kit add` for sandboxes without it, starts and stops the server, runs the session.

The public interface is `mic-server.py` plus the kit, used with plain `sbx` commands. `sbxc` must stay a thin layer over those two. Do not add behavior that only works through `sbxc`.

The README leads with `sbxc` as the quick start and documents the plain `sbx` commands right after it. Keep both paths working and documented.

No build step, no dependencies beyond the Python standard library, SoX and `sbx`.

## Naming

The repository name is generic on purpose. `sbx-mic` is the name of the Docker Sandboxes integration: the kit, the state directory `~/.config/sbx-mic`, the marker string in the stand-in. Support for another sandbox or host platform goes next to the existing parts, the server protocol stays shared.

## Facts the code depends on

Claude Code (2.1.335) on Linux without a sound card (`/proc/asound/cards` missing or empty) records through `arecord`:

- `arecord --version` must exit 0
- probe: `arecord -f S16_LE -r 16000 -c 1 -t raw /dev/null`. A failed probe is remembered for the whole Claude Code process. The stand-in therefore answers the probe without touching the network and always exits 0.
- recording: `arecord -f S16_LE -r 16000 -c 1 -t raw -q -`, raw PCM on stdout until SIGTERM
- voice mode is on when `~/.claude/settings.json` has `voiceEnabled: true` and `voice: {enabled: true, mode: "hold"}`. Without it, holding space types spaces.

A Claude Code update can change any of this. Check these calls first when voice stops working after an update.

`sbx` (0.55):

- The sandbox reaches host loopback ports through `host.docker.internal:<port>`. Policy rules name them as `localhost:<port>`.
- `--kit` is accepted only when a sandbox is created. `sbx kit add` adds a kit later, rebuilds the container and asks to approve new network rules.
- `sbx kit add` does not apply `files:` entries of a kit. Keep the kit to `install` steps.
- The kit name comes from the directory name (`kit`). The kit argument is therefore the unqualified `micToken`.
- `integrates: ["claude"]` makes our install step run after the Claude kit has written `~/.claude/settings.json`.
- Kits from Git URLs are blocked by default (`kit.allowedSources`). Users clone the repository and point `--kit` at `kit/`.
- A sandbox auto-stops 30 s after its last session disconnects.

## Rules

- The server binds to `127.0.0.1` only. Never `0.0.0.0`.
- No secret in the repository. The token lives in `~/.config/sbx-mic/kit-args` (mode 600, line `micToken=<32+ hex>`), override the directory with `SBX_MIC_HOME`. `mic-server.py`'s `load_token` is the only code that creates it.
- The microphone is open only while a client is connected. Keep the limits: `--max-seconds`, `--max-clients`, send timeout for stalled clients.
- The stand-in in the kit must keep the string `sbx-mic` in its source. `sbxc` uses it to detect a sandbox that is already set up.
- Never start a sandbox with this repository as its workspace. Code in the sandbox could change scripts that run on the host.
- Comments, messages and documentation are in English.

## Testing

There is no test suite. Verify changes end to end:

```bash
sbx kit validate kit --kit-arg micToken=00000000000000000000000000000000
python3 mic-server.py                                   # terminal 1
sbx run claude --kit "$PWD/kit" --kit-args-file ~/.config/sbx-mic/kit-args   # terminal 2, from an empty scratch directory
```

- Each recording shows up in the server output as `MIC ON` and `MIC OFF` with duration and byte count.
- Without a sandbox session: `sbx exec <sandbox> sh -c 'timeout 2 "$HOME/.local/bin/arecord" -f S16_LE -r 16000 -c 1 -t raw -q - | wc -c'` must print a non-zero byte count while the server runs.
- Driving Claude Code from a script needs a pseudo-terminal with a window size set. Without one, holding space does not start a recording. A held key is a repeated space about every 30 ms.
- Use throwaway sandboxes in empty directories. Remove them afterwards (`sbx rm -f <sandbox>`), along with their kit images (`sbx template ls`, `sbx template rm --force`).
- Say what was tested and what was only read or researched. The README's "Limits" section lists what is untested.

## Not done yet

- Windows and Linux hosts. The README invites pull requests for both, see its "Contributing" section.
- Publishing the kit to Docker Hub (`sbx kit push`)
- A test under a network policy stricter than `allow-all`

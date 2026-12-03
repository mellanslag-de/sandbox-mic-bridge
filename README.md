# sandbox-mic-bridge

Voice input for coding agents that run in a sandbox without an audio device.

> [!IMPORTANT]
> Runs on macOS hosts only for now, with Claude Code in Docker Sandboxes (`sbx`). Windows and Linux hosts are not supported yet. [Pull requests are welcome](#contributing).

A small server on the host opens the microphone on demand and streams raw audio over a local TCP connection. Inside the sandbox, a stand-in for the recorder command fetches that stream and hands it to the agent.

| Part | Supported | Tested with |
|---|---|---|
| Agent | Claude Code `/voice` | 2.1.335 |
| Sandbox | [Docker Sandboxes](https://docs.docker.com/ai/sandboxes/) (`sbx`) | 0.55.0 |
| Host | macOS | macOS 26, Apple Silicon |

A Docker Sandbox is a Linux microVM without a sound card, and audio passthrough is not on Docker's roadmap ([sbx-releases #66](https://github.com/docker/sbx-releases/issues/66)).

## Requirements

- Python 3.8 or newer (the system `python3` is enough)
- [SoX](https://sourceforge.net/projects/sox/): `brew install sox`
- `sbx`, signed in with `sbx login`
- Claude Code in the sandbox signed in with a Claude subscription. `/voice` does not work with an API key.

## Quick start

```bash
git clone https://github.com/mellanslag-de/sandbox-mic-bridge.git ~/src/sandbox-mic-bridge
echo 'alias sbxc="$HOME/src/sandbox-mic-bridge/sbxc"' >> ~/.zshrc
```

In a new terminal, from your project directory:

```bash
sbxc
```

Hold space, speak, release. On the first recording macOS asks for microphone access for the app the server runs in (terminal or IDE).

`sbxc` replaces `sbx run claude`. It creates the sandbox with the kit (or offers `sbx kit add` for an existing one), starts the mic server if needed and stops it after the last `sbxc` session.

```bash
sbxc ~/projects/foo       # another directory, must be the first argument
sbxc . -m 8g              # options for `sbx create` when the sandbox is new
sbxc --name foo           # use or create the sandbox foo
sbxc -- --continue        # arguments for Claude Code
```

## Without `sbxc`

Terminal 1:

```bash
python3 ~/src/sandbox-mic-bridge/mic-server.py
```

The first start creates the token file `~/.config/sbx-mic/kit-args`. The server has to run while you dictate.

Terminal 2, from your project directory:

```bash
sbx run claude --kit ~/src/sandbox-mic-bridge/kit --kit-args-file ~/.config/sbx-mic/kit-args
```

`--kit` only works when the sandbox is created. For an existing sandbox:

```bash
sbx kit add <sandbox> ~/src/sandbox-mic-bridge/kit --kit-args-file ~/.config/sbx-mic/kit-args
```

This rebuilds the container. The workspace, the home directory and the Claude login stay. `sbx` asks you to approve access to `localhost:47130`.

## How it works

Without a sound card, Claude Code records with `arecord -f S16_LE -r 16000 -c 1 -t raw -q -` and reads the audio from its standard output.

```
host                                          sandbox
microphone -> rec (SoX) -> mic-server.py  <-  arecord stand-in -> Claude Code /voice
                           127.0.0.1:47130    host.docker.internal:47130
```

The server records from the macOS default input device (System Settings → Sound → Input). Every recording starts a new `rec`, so a change applies to the next recording.

The kit (`kit/sbx-mic.yaml`) installs into the sandbox:

- `~/.local/bin/arecord`, the stand-in
- `~/.config/sbx-mic/conf` with the server address and the token
- voice mode on in `~/.claude/settings.json`
- a network rule for `localhost:47130`

It works under the `sbx` network policy `deny-all`: the kit allows the mic port, the Claude kit allows the transcription.

Protocol: the client sends `PING <token>` (answer `OK`, microphone stays off) or `MIC <token>` (answer: raw PCM until the client disconnects).

The token lives in `~/.config/sbx-mic/kit-args`, not in the repository. Set `SBX_MIC_HOME` to use another directory.

## Security

- **Every process in a sandbox with the kit can open the microphone** while the server runs, the agent included. Run the server only while you dictate. macOS shows the orange dot while the microphone is open.
- Other local processes of your user can read the token and record through the server without their own microphone permission.
- A recording ends after 300 s (`--max-seconds`). At most two run in parallel (`--max-clients`).
- The audio goes to Anthropic for transcription, as usual for `/voice`.
- Do not use this repository as a sandbox workspace. Code in the sandbox could change the scripts that run on the host.

To rotate the token, stop the server, delete `~/.config/sbx-mic/kit-args` and start the server again. Then, for every existing sandbox:

```bash
sbx exec <sandbox> sh -c 'sed -i "s/^TOKEN=.*/TOKEN=$1/" ~/.config/sbx-mic/conf' _ "$(cut -d= -f2 ~/.config/sbx-mic/kit-args)"
```

## Troubleshooting

Check the server output first (with `sbxc`: `~/.config/sbx-mic/server.log`).

| Symptom | Cause |
|---|---|
| Space only types spaces | Voice mode is off: `/voice` |
| No `MIC ON` in the server output | Server not running, or the sandbox has no kit: `sbx policy check network -v --sandbox <sandbox> localhost:47130` |
| `REJECT … bad token` | The sandbox has an old token, see token rotation above |
| `silence only` | The app the server runs in has no microphone access: System Settings → Privacy & Security → Microphone, then restart the server |
| "Voice connection failed" | The sandbox cannot reach `api.anthropic.com`: `sbx policy log <sandbox>` |
| `cannot listen on 127.0.0.1:47130` or `port 47130 is in use` | Another server is running, maybe with an old token: `lsof -nP -iTCP:47130 -sTCP:LISTEN` |

Claude Code hides the stand-in's errors. To see them:

```bash
sbx exec <sandbox> sh -c 'timeout 2 "$HOME/.local/bin/arecord" -f S16_LE -r 16000 -c 1 -t raw -q - | wc -c'
```

## Limits

- Kits are experimental in `sbx` 0.55. The kit is used from the local directory, `sbx kit push` does not accept its format yet.
- Audio starts about 0.2 s after the key press.

## Contributing

Pull requests for Windows and Linux hosts are welcome. The sandbox side is the same everywhere, because the sandbox is always a Linux VM. A port changes `mic-server.py`:

- The recorder writes raw PCM (S16_LE, 16 kHz, mono) to stdout. Windows SoX has no `rec`, and the read loop uses `select()` on a pipe.
- Keep the rules: listen on `127.0.0.1` only, open the microphone only while a client is connected, keep `--max-seconds` and `--max-clients`.
- `sbxc` uses `fcntl` and `ps`. It is optional, a port can come later.

Test from an empty directory, never with this repository as the workspace:

```bash
sbx kit validate <repo>/kit --kit-arg micToken=00000000000000000000000000000000
python3 <repo>/mic-server.py                                                     # terminal 1
sbx run claude --kit <repo>/kit --kit-args-file ~/.config/sbx-mic/kit-args       # terminal 2
sbx exec <sandbox> sh -c 'timeout 2 "$HOME/.local/bin/arecord" -f S16_LE -r 16000 -c 1 -t raw -q - | wc -c'   # > 0
```

Then dictate with `/voice` and check that the text arrives. Also find out what the recorder delivers when the microphone permission is denied, so the server can report it (macOS delivers silence).

In the pull request, name the system, the versions of Claude Code and `sbx`, and the result of each step.

## Update

```bash
git -C ~/src/sandbox-mic-bridge pull
```

Then restart the server: Ctrl+C and start it again, or end all `sbxc` sessions.

Existing sandboxes keep the stand-in from the time the kit was installed. Only a new sandbox gets the current version.

## Uninstall

Stop the server, then:

```bash
sbx exec <sandbox> rm -r /home/agent/.local/bin/arecord /home/agent/.config/sbx-mic
rm -r ~/.config/sbx-mic ~/src/sandbox-mic-bridge
```

Remove the alias from `~/.zshrc`. `/voice` turns voice mode off. The network rule goes away only with the sandbox (`sbx rm`). Images `sbx` built for the kit stay: `sbx template ls`, `sbx template rm --force <image>`.

## License

[MIT](LICENSE)

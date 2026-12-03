# sandbox-mic-bridge

Voice input for coding agents that run in a sandbox without an audio device.

> [!IMPORTANT]
> Runs on macOS hosts only for now, with Claude Code in Docker Sandboxes (`sbx`). Windows and Linux hosts are not supported yet. [Pull requests are welcome](#contributing).

A small server on the host opens the microphone on demand and streams raw audio over a local TCP connection. Inside the sandbox, a stand-in for the recorder command fetches that stream and hands it to the agent.

| Part | Supported today | Notes |
|---|---|---|
| Agent | Claude Code (`/voice`, hold space to talk) | tested with 2.1.335 |
| Sandbox | [Docker Sandboxes](https://docs.docker.com/ai/sandboxes/) (`sbx`) | tested with v0.55.0 |
| Host | macOS | tested on macOS 26, Apple Silicon. Windows and Linux hosts are untested, [pull requests welcome](#contributing) |

Why this exists: a Docker Sandbox is a Linux microVM without a sound card, and audio passthrough is not on Docker's roadmap ([sbx-releases #66](https://github.com/docker/sbx-releases/issues/66)).

## Requirements

- macOS host with Python 3
- [SoX](https://sourceforge.net/projects/sox/) on the host: `brew install sox`
- Docker Sandboxes (`sbx`), signed in with `sbx login`
- A Claude subscription that Claude Code in the sandbox is logged in with. `/voice` does not work with an API key.

## Quick start

```bash
git clone https://github.com/mellanslag-de/sandbox-mic-bridge.git ~/src/sandbox-mic-bridge
echo 'alias sbxc="$HOME/src/sandbox-mic-bridge/sbxc"' >> ~/.zshrc
```

Open a new terminal, go to your project directory and run:

```bash
sbxc
```

In Claude Code, hold space, speak, release. The dictation language is set in `/config`. On the first dictation macOS asks for microphone access for the terminal app.

`sbxc` is a convenience wrapper that replaces `sbx run claude`. Each call does four things:

1. Creates the sandbox with the kit if the directory has none
2. Offers `sbx kit add` for a sandbox without the kit
3. Starts the mic server unless it is running (log in `~/.config/sbx-mic/server.log`)
4. Starts the session and stops the server when the last `sbxc` session ends

```bash
sbxc                      # sandbox for the current directory
sbxc ~/projects/foo       # sandbox for another directory
sbxc . -m 8g              # options for `sbx create` when the sandbox is new
sbxc --name foo           # use that sandbox, or create it under this name
sbxc -- --continue        # arguments for Claude Code
sbxc --no-attach          # create only, start no session
```

Instead of the alias, a symlink works too: `ln -s ~/src/sandbox-mic-bridge/sbxc ~/.local/bin/sbxc`.

## Without `sbxc`: plain `sbx` commands

`sbxc` is optional. It only automates the following steps, which use the same server and the same kit.

Terminal 1, start the mic server:

```bash
python3 ~/src/sandbox-mic-bridge/mic-server.py
```

The first start creates a token in `~/.config/sbx-mic/kit-args`. Ctrl+C stops the server.

Terminal 2, create the sandbox from your project directory:

```bash
sbx run claude --kit ~/src/sandbox-mic-bridge/kit --kit-args-file ~/.config/sbx-mic/kit-args
```

`--kit` is only accepted when the sandbox is created. Later sessions start with plain `sbx run claude`. The server has to be running while you dictate.

### Add the kit to an existing sandbox

```bash
sbx kit add <sandbox> ~/src/sandbox-mic-bridge/kit --kit-args-file ~/.config/sbx-mic/kit-args
```

`sbx kit add` rebuilds the container. Installed packages and files outside the workspace are lost, the workspace and the Claude login stay. `sbx` asks whether the sandbox may reach `localhost:47130`.

## What the kit sets up

`kit/sbx-mic.yaml` runs once when the sandbox is created:

- `~/.local/bin/arecord`: stand-in for `arecord` that fetches audio from the server on the host
- `~/.config/sbx-mic/conf`: server address and token
- `~/.claude/settings.json`: voice mode on, the same keys `/voice` writes
- Network rule: the sandbox may reach `localhost:47130` on the host

The kit contains no secret. The token is passed in at creation time through `--kit-args-file`.

## How it works

Claude Code finds no sound card in the sandbox and falls back to calling `arecord`. It reads raw audio from the command's standard output (16 kHz, mono, 16 bit).

```
host                                          sandbox
microphone -> rec (SoX) -> mic-server.py  <-  arecord stand-in -> Claude Code /voice
                           127.0.0.1:47130    host.docker.internal:47130
```

| File | Runs on | Job |
|---|---|---|
| `mic-server.py` | host | listens on `127.0.0.1:47130`, starts SoX `rec` per connection and sends the audio |
| `kit/sbx-mic.yaml` | sandbox, at creation | installs the `arecord` stand-in that connects to `host.docker.internal:47130` |
| `sbxc` | host | convenience wrapper around the two parts above |

The microphone is open only while a recording is running. macOS shows the orange dot in the menu bar during that time.

Protocol: the client sends one line, then the server speaks.

| Client sends | Server answers |
|---|---|
| `PING <token>` | `OK`, then closes. The microphone stays off. |
| `MIC <token>` | raw PCM (S16_LE, 16 kHz, mono) until the client disconnects |

State lives outside the repository in `~/.config/sbx-mic/` (override with `SBX_MIC_HOME`):

- `kit-args`: the token as a line `micToken=<hex>`, shared secret between server and sandboxes
- `server.log`, `server.pid`, `sessions/`, `lock`: only with `sbxc`

## Security

- **Every process in a sandbox with the kit can open the microphone** while the server is running, including the agent itself. The token is readable inside the sandbox. Run the server only while you dictate. `sbxc` stops it with the last session.
- A recording ends after 300 s (`--max-seconds`), but a client can reconnect. At most two recordings run in parallel (`--max-clients`).
- The server listens on loopback only. Other local processes of the same user can read the token and record through the server without their own microphone permission.
- The kit allows the sandbox exactly one extra destination: `localhost:47130`.
- The audio goes to Anthropic for transcription, as usual for `/voice`.
- Do not mount this directory as a workspace in a sandbox. Code in the sandbox could then change the scripts that run on the host.

Rotate the token:

```bash
rm ~/.config/sbx-mic/kit-args      # then restart the server, it creates a new token
sbx exec <sandbox> sh -c 'sed -i "s/^TOKEN=.*/TOKEN=$1/" ~/.config/sbx-mic/conf' _ "$(cut -d= -f2 ~/.config/sbx-mic/kit-args)"
```

Repeat the second line for every existing sandbox. New sandboxes get the new token through `--kit-args-file`.

## Limits

- Host: only macOS is tested. The server needs SoX `rec` and `select()` on pipes. A Windows host needs a different recorder call and a different read loop. A Linux host should work with SoX installed. Both are untested.
- Kits are marked experimental in `sbx` 0.55. Format and commands may change.
- The kit has to be a local directory. By default `sbx` accepts local kits and kits from Docker Hub, but no Git URLs. Publishing the kit to Docker Hub with `sbx kit push` is untested.
- Tested under the network policy `allow-all`. Under a stricter policy the kit's own rule should be enough, which is untested.
- A Claude Code update can change the recorder call. Today it is `arecord -f S16_LE -r 16000 -c 1 -t raw -q -`.
- About 0.2 s pass between the key press and the first audio.

## Contributing

Pull requests for Windows and Linux host support are very welcome.

The sandbox side stays the same on every host, because the sandbox is always a Linux VM. The work is in `mic-server.py`:

- Linux: probably little more than a test with SoX installed and a note on how the microphone permission behaves there
- Windows: a different recorder call (SoX has no `rec` there, `sox -t waveaudio default` is the likely replacement) and a read loop that does not rely on `select()` on pipes
- `sbxc` uses `fcntl` and `ps`. It is optional, a port can come later.

Please say in the pull request what you tested and on which system. Support for other sandboxes or agents is welcome too.

## Troubleshooting

| Symptom | Cause |
|---|---|
| Space only types spaces | Voice mode is off: type `/voice`. The kit turns it on at creation. |
| "listening…" shows up, but no text | Look at the server output (with `sbxc`: `~/.config/sbx-mic/server.log`). No `MIC ON`: the server is not running. `REJECT … bad token`: the sandbox has an old token, see "Rotate the token". `rec exited … without audio`: the terminal has no microphone permission. |
| `/voice needs a Claude subscription` | Run `/login` in the sandbox with the Claude subscription. |
| `cannot listen on 127.0.0.1:47130` | The server is already running, or another process holds the port: `lsof -nP -iTCP:47130 -sTCP:LISTEN`. |
| `--kit can only be used when creating a new sandbox` | The sandbox exists: `sbx run claude` without `--kit`, or `sbx kit add`. |

## Uninstall

```bash
sbx exec <sandbox> rm -r /home/agent/.local/bin/arecord /home/agent/.config/sbx-mic
rm -r ~/.config/sbx-mic ~/src/sandbox-mic-bridge
brew uninstall sox
```

Remove the alias line from `~/.zshrc`. `/voice` turns voice mode off again in a sandbox. The kit's network rule disappears with the sandbox (`sbx rm <sandbox>`).

## License

[MIT](LICENSE)

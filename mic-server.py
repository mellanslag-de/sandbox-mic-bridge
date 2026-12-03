#!/usr/bin/env python3
"""sbx-mic host server: streams the host microphone as raw PCM to a Docker Sandbox on demand.

Listens on 127.0.0.1 only. The microphone is opened per connection (SoX `rec`)
and closed when the client disconnects, stalls or exceeds --max-seconds, so
macOS shows the orange mic indicator only while a sandbox is recording.

Protocol (one line from the client, then the server speaks):
  PING <token>\n  -> "OK\n", close           (health check, mic stays off)
  MIC <token>\n   -> raw PCM S16_LE 16 kHz mono until the client disconnects

Start it before dictating: mic-server.py (Ctrl+C stops it). `sbxc` does that for you.
The token is created on first start in ~/.config/sbx-mic/kit-args, the file you pass to
`sbx run claude --kit <repo>/kit --kit-args-file ~/.config/sbx-mic/kit-args`.
"""
import argparse
from array import array
import hmac
import os
import secrets
import select
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time

STATE_DIR = os.path.expanduser(os.environ.get("SBX_MIC_HOME") or "~/.config/sbx-mic")
REC_ARGS = ["-q", "--buffer", "1024", "-t", "raw", "-r", "16000",
            "-e", "signed", "-b", "16", "-c", "1", "-"]
TOKEN_KEY = "micToken"  # name of the kit argument, see kit/sbx-mic.yaml
SEND_TIMEOUT = 5  # seconds a client may stall before the mic is closed
SILENCE_PEAK = 1  # macOS gives a recorder without microphone access samples of -1..1 only


def log(msg):
    print(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}", flush=True)


def load_token(path):
    """Read the shared token from the kit-args file, creating it on first use (mode 0600).

    The file is what `sbx ... --kit-args-file` expects: one line `micToken=<hex>`.
    """
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        pass
    else:
        with os.fdopen(fd, "w") as fh:
            fh.write(f"{TOKEN_KEY}={secrets.token_hex(16)}\n")
    token = ""
    with open(path) as fh:
        for line in fh:
            key, sep, val = line.strip().partition("=")
            if sep and key == TOKEN_KEY:
                token = val
    if len(token) < 32:
        sys.exit(f"no {TOKEN_KEY}=<32+ hex characters> line in {path}; delete the file to get a new token")
    return token


def read_line(conn, limit=256, timeout=3.0):
    conn.settimeout(timeout)
    buf = b""
    while b"\n" not in buf and len(buf) < limit:
        chunk = conn.recv(limit - len(buf))
        if not chunk:
            break
        buf += chunk
    return buf.split(b"\n", 1)[0].decode("ascii", "replace").strip()


def stream_mic(conn, peer, rec, max_seconds):
    started = time.time()
    proc = subprocess.Popen([rec] + REC_ARGS, stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0)
    log(f"MIC ON  {peer}")
    sent, peak, odd, reason = 0, 0, b"", "client closed"
    try:
        conn.settimeout(SEND_TIMEOUT)
        out = proc.stdout.fileno()
        while True:
            if time.time() - started >= max_seconds:
                reason = f"limit of {max_seconds}s reached"
                break
            readable, _, _ = select.select([out, conn], [], [], 1.0)
            if conn in readable:  # EOF or unexpected data from the client
                break
            if out in readable:
                data = os.read(out, 4096)
                if not data:
                    reason = "recorder ended"
                    break
                conn.sendall(data)
                sent += len(data)
                if peak <= SILENCE_PEAK:  # stop measuring once there is a signal
                    data = odd + data
                    even = len(data) // 2 * 2
                    odd = data[even:]
                    samples = array("h", data[:even])
                    if samples:
                        peak = max(peak, max(samples), -min(samples))
    except OSError as exc:  # includes a stalled client (send timeout)
        reason = type(exc).__name__
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
        hint = ""
        if sent == 0 and reason == "recorder ended":
            hint = f", rec exited with {proc.returncode} without audio"
        elif sent and peak <= SILENCE_PEAK:
            hint = ", silence only: does the app that started this server have microphone access?"
        log(f"MIC OFF {peer} {time.time() - started:.1f}s {sent} bytes ({reason}{hint})")


def handle(conn, addr, token, rec, max_seconds, slots):
    peer = f"{addr[0]}:{addr[1]}"
    try:
        line = read_line(conn)
        if not line:  # bare port check, nothing to log
            return
        cmd, _, given = line.partition(" ")
        if not hmac.compare_digest(given.encode(), token.encode()):
            log(f"REJECT  {peer} bad token")
            return
        if cmd == "PING":
            conn.sendall(b"OK\n")
        elif cmd != "MIC":
            log(f"REJECT  {peer} unknown command {cmd!r}")
        elif not slots.acquire(blocking=False):
            log(f"REJECT  {peer} too many parallel recordings")
        else:
            try:
                stream_mic(conn, peer, rec, max_seconds)
            finally:
                slots.release()
    except OSError as exc:
        log(f"ERROR   {peer} {type(exc).__name__}")
    finally:
        try:
            conn.close()
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser(description="Stream the microphone to Docker Sandboxes (see sbxc).")
    ap.add_argument("--port", type=int, default=47130)
    ap.add_argument("--args-file", default=os.path.join(STATE_DIR, "kit-args"),
                    help="kit-args file holding the token (default ~/.config/sbx-mic/kit-args)")
    ap.add_argument("--max-seconds", type=int, default=300,
                    help="longest single recording (default 300)")
    ap.add_argument("--max-clients", type=int, default=2,
                    help="parallel recordings allowed (default 2)")
    args = ap.parse_args()

    rec = shutil.which("rec")
    if not rec:
        sys.exit("rec (SoX) not found: brew install sox")
    token = load_token(args.args_file)
    slots = threading.BoundedSemaphore(args.max_clients)

    def stop(_signum, _frame):
        log("stopped")
        os._exit(0)  # recorder children see EPIPE on their next write and exit

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        srv.bind(("127.0.0.1", args.port))  # loopback only, never 0.0.0.0
    except OSError as exc:
        sys.exit(f"cannot listen on 127.0.0.1:{args.port}: {exc}")
    srv.listen(8)
    log(f"listening on 127.0.0.1:{args.port}, recorder {rec}, token from {args.args_file}")
    while True:
        conn, addr = srv.accept()
        conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        threading.Thread(target=handle, args=(conn, addr, token, rec, args.max_seconds, slots),
                         daemon=True).start()


if __name__ == "__main__":
    main()

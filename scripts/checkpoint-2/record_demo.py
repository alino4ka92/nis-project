"""Record real command output and timing as an asciicast v2 and plain transcript."""

import argparse
import json
from pathlib import Path
import shlex
import subprocess
import sys
import time


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("Provide a command after --")
    transcript = args.output.with_suffix(".txt")
    if args.output.exists() or transcript.exists():
        parser.error("Choose new recording and transcript paths")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with args.output.open("x") as cast, transcript.open("x") as plain:
        cast.write(json.dumps({"version": 2, "width": 140, "height": 40,
                               "timestamp": int(time.time()), "title": "KT-2: Q01 on A/C",
                               "env": {"TERM": "xterm-256color", "SHELL": "/bin/bash"}}) + "\n")

        def emit(text):
            cast.write(json.dumps([round(time.monotonic() - started, 6), "o", text.replace("\n", "\r\n")]) + "\n")
            cast.flush()
            plain.write(text)
            plain.flush()
            print(text, end="", flush=True)

        emit("$ " + shlex.join(command) + "\n")
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, bufsize=1)
        for line in process.stdout:
            emit(line)
        code = process.wait()
        emit(f"[exit code: {code}]\n")
    raise SystemExit(code)


if __name__ == "__main__":
    main()

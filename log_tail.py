#!/usr/bin/env python3
"""log-tail: Smart tail for structured and plain logs with filtering and color."""

import argparse
import json
import os
import re
import select
import sys
import time
from pathlib import Path

# ANSI color codes
RESET = "\033[0m"
BOLD = "\033[1m"
RED = "\033[31m"
YELLOW = "\033[33m"
GREEN = "\033[32m"
CYAN = "\033[36m"
MAGENTA = "\033[35m"
DIM = "\033[2m"
WHITE = "\033[37m"
BRIGHT_RED = "\033[91m"
BRIGHT_YELLOW = "\033[93m"
BRIGHT_GREEN = "\033[92m"
BRIGHT_CYAN = "\033[96m"

LEVEL_ORDER = ["TRACE", "DEBUG", "INFO", "NOTICE", "WARN", "WARNING", "ERROR", "FATAL", "CRITICAL"]
LEVEL_NORMALIZE = {
    "TRACE": "TRACE",
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "NOTICE": "NOTICE",
    "WARN": "WARN",
    "WARNING": "WARN",
    "ERROR": "ERROR",
    "ERR": "ERROR",
    "FATAL": "FATAL",
    "CRIT": "CRITICAL",
    "CRITICAL": "CRITICAL",
}
LEVEL_CANONICAL = {
    "TRACE": "TRACE",
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "NOTICE": "NOTICE",
    "WARN": "WARN",
    "ERROR": "ERROR",
    "FATAL": "FATAL",
    "CRITICAL": "CRITICAL",
}
LEVEL_RANK = {
    "TRACE": 0,
    "DEBUG": 1,
    "INFO": 2,
    "NOTICE": 3,
    "WARN": 4,
    "ERROR": 5,
    "FATAL": 6,
    "CRITICAL": 7,
}
LEVEL_COLORS = {
    "TRACE": DIM + WHITE,
    "DEBUG": CYAN,
    "INFO": BRIGHT_GREEN,
    "NOTICE": BRIGHT_CYAN,
    "WARN": BRIGHT_YELLOW,
    "ERROR": BRIGHT_RED,
    "FATAL": BOLD + RED,
    "CRITICAL": BOLD + RED,
}

# Patterns to detect level in plain-text log lines
PLAIN_LEVEL_RE = re.compile(
    r"\b(TRACE|DEBUG|INFO|NOTICE|WARN(?:ING)?|ERROR|ERR|FATAL|CRIT(?:ICAL)?)\b",
    re.IGNORECASE,
)

# Common JSON field names for level, message, and timestamp
JSON_LEVEL_KEYS = ["level", "lvl", "severity", "log_level", "loglevel"]
JSON_MSG_KEYS = ["msg", "message", "text", "body", "log"]
JSON_TS_KEYS = ["time", "timestamp", "ts", "@timestamp", "datetime", "date"]


def supports_color(stream):
    """Return True if the stream supports ANSI color output."""
    if not hasattr(stream, "fileno"):
        return False
    try:
        return os.isatty(stream.fileno())
    except Exception:
        return False


def normalize_level(raw):
    """Normalize a raw level string to a canonical key."""
    return LEVEL_NORMALIZE.get(raw.upper(), raw.upper())


def level_rank(level):
    """Return numeric rank for a level string (normalized)."""
    return LEVEL_RANK.get(normalize_level(level), 2)


def colorize_level(level, use_color):
    """Return a colored level tag string."""
    normalized = normalize_level(level)
    if not use_color:
        return f"[{normalized:<8}]"
    color = LEVEL_COLORS.get(normalized, "")
    return f"{color}[{normalized:<8}]{RESET}"


def try_parse_json(line):
    """Try to parse a line as JSON. Return dict or None."""
    stripped = line.strip()
    if not stripped or stripped[0] != "{":
        return None
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        return None


def extract_json_fields(obj):
    """Extract level, message, and timestamp from a JSON log object."""
    level = None
    for key in JSON_LEVEL_KEYS:
        if key in obj:
            level = str(obj[key])
            break

    msg = None
    for key in JSON_MSG_KEYS:
        if key in obj:
            msg = str(obj[key])
            break

    ts = None
    for key in JSON_TS_KEYS:
        if key in obj:
            ts = str(obj[key])
            break

    return level, msg, ts


def format_json_line(line, use_color, min_rank, grep_pat):
    """Format a JSON log line for display. Return None to suppress."""
    obj = try_parse_json(line)
    if obj is None:
        return None

    level, msg, ts = extract_json_fields(obj)

    # Level filter
    if level is not None:
        rank = level_rank(level)
        if rank < min_rank:
            return None

    # Grep filter
    if grep_pat and not grep_pat.search(line):
        return None

    # Build output
    parts = []
    if ts:
        if use_color:
            parts.append(f"{DIM}{ts}{RESET}")
        else:
            parts.append(ts)

    if level:
        parts.append(colorize_level(level, use_color))

    if msg:
        parts.append(msg)
    else:
        # No recognized message field — show all non-meta fields compactly
        skip_keys = set(JSON_LEVEL_KEYS + JSON_MSG_KEYS + JSON_TS_KEYS)
        extras = {k: v for k, v in obj.items() if k not in skip_keys}
        if extras:
            parts.append(json.dumps(extras, separators=(",", ":")))

    # Show extra fields beyond level/msg/ts
    skip_keys = set(JSON_LEVEL_KEYS + JSON_MSG_KEYS + JSON_TS_KEYS)
    extras = {k: v for k, v in obj.items() if k not in skip_keys}
    if extras and msg:
        if use_color:
            parts.append(f"{DIM}{json.dumps(extras, separators=(',', ':'))}{RESET}")
        else:
            parts.append(json.dumps(extras, separators=(",", ":")))

    return " ".join(parts) if parts else line.rstrip()


def detect_plain_level(line):
    """Detect log level from a plain-text line. Return normalized level or None."""
    m = PLAIN_LEVEL_RE.search(line)
    if m:
        return normalize_level(m.group(1))
    return None


def format_plain_line(line, use_color, min_rank, grep_pat):
    """Format a plain-text log line. Return None to suppress."""
    level = detect_plain_level(line)
    rank = level_rank(level) if level else 2  # default INFO rank for unknown

    if rank < min_rank:
        return None

    if grep_pat and not grep_pat.search(line):
        return None

    stripped = line.rstrip()
    if not use_color or level is None:
        return stripped

    color = LEVEL_COLORS.get(level, "")
    if not color:
        return stripped

    # Only colorize the level keyword in the line; leave rest unchanged
    def replace_level(m):
        return f"{color}{m.group(0)}{RESET}"

    colored = PLAIN_LEVEL_RE.sub(replace_level, stripped, count=1)
    return colored


def process_line(line, use_color, min_rank, grep_pat):
    """Detect line type and format. Return formatted string or None to suppress."""
    # Try JSON first
    obj = try_parse_json(line)
    if obj is not None:
        return format_json_line(line, use_color, min_rank, grep_pat)
    return format_plain_line(line, use_color, min_rank, grep_pat)


def tail_file(path, n=10):
    """Read the last n lines of a file efficiently."""
    try:
        with open(path, "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            if size == 0:
                return []
            # Read blocks from end until we have n+1 newlines
            block_size = 4096
            lines = []
            pos = size
            while pos > 0 and len(lines) <= n:
                read_size = min(block_size, pos)
                pos -= read_size
                f.seek(pos)
                block = f.read(read_size)
                lines = block.split(b"\n") + lines
            # Last n non-empty lines
            result = []
            for raw in lines:
                decoded = raw.decode("utf-8", errors="replace")
                if decoded:
                    result.append(decoded)
            return result[-n:] if len(result) > n else result
    except OSError:
        return []


def follow_file(path, use_color, min_rank, grep_pat, quiet_empty=False):
    """Follow a file like tail -f, printing formatted lines."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            f.seek(0, 2)  # seek to end
            while True:
                # Use select with timeout for responsiveness
                ready = select.select([f], [], [], 0.2)[0]
                if ready:
                    line = f.readline()
                    if line:
                        out = process_line(line, use_color, min_rank, grep_pat)
                        if out is not None:
                            print(out, flush=True)
                else:
                    # No data — check if file still exists (rotation)
                    if not path.exists():
                        # File removed; wait briefly and try to reopen
                        time.sleep(0.5)
                        return True  # signal caller to reopen
    except KeyboardInterrupt:
        return False
    except OSError:
        return False
    return False


def follow_stdin(use_color, min_rank, grep_pat):
    """Follow stdin, formatting lines as they arrive."""
    try:
        for line in sys.stdin:
            out = process_line(line, use_color, min_rank, grep_pat)
            if out is not None:
                print(out, flush=True)
    except KeyboardInterrupt:
        pass
    except BrokenPipeError:
        pass


def main():
    parser = argparse.ArgumentParser(
        prog="log-tail",
        description="Smart tail for structured and plain logs with filtering and color.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  log-tail app.log                    Follow app.log (last 10 lines, then live)
  log-tail --level ERROR app.log      Only show ERROR and above
  log-tail --grep "timeout" app.log   Only show lines matching "timeout"
  log-tail --lines 50 app.log         Show last 50 lines then follow
  log-tail --no-follow app.log        Print last 10 lines and exit
  cat app.log | log-tail -            Read from stdin
  log-tail --no-color app.log | tee   Pipe-safe output
""",
    )
    parser.add_argument(
        "file",
        nargs="?",
        default="-",
        help="Log file to follow. Use - for stdin.",
    )
    parser.add_argument(
        "--level",
        metavar="LEVEL",
        default=None,
        help="Minimum log level to show (TRACE/DEBUG/INFO/WARN/ERROR/FATAL/CRITICAL).",
    )
    parser.add_argument(
        "--grep",
        metavar="PATTERN",
        default=None,
        help="Only show lines matching this regex pattern.",
    )
    parser.add_argument(
        "--lines",
        "-n",
        type=int,
        default=10,
        metavar="N",
        help="Number of lines to show from end before following (default: 10).",
    )
    parser.add_argument(
        "--no-follow",
        "-F",
        action="store_true",
        help="Print tail lines and exit; do not follow.",
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Disable color output.",
    )

    args = parser.parse_args()

    # Color: auto-detect unless overridden
    use_color = not args.no_color and supports_color(sys.stdout)

    # Min rank
    min_rank = 0
    if args.level:
        key = normalize_level(args.level)
        if key not in LEVEL_RANK:
            print(
                f"log-tail: unknown level '{args.level}'. "
                f"Use one of: TRACE, DEBUG, INFO, WARN, ERROR, FATAL, CRITICAL",
                file=sys.stderr,
            )
            sys.exit(2)
        min_rank = LEVEL_RANK[key]

    # Grep pattern
    grep_pat = None
    if args.grep:
        try:
            grep_pat = re.compile(args.grep)
        except re.error as e:
            print(f"log-tail: invalid grep pattern: {e}", file=sys.stderr)
            sys.exit(2)

    # Stdin mode
    if args.file == "-":
        follow_stdin(use_color, min_rank, grep_pat)
        return

    path = Path(args.file)
    if not path.exists():
        print(f"log-tail: {args.file}: No such file or directory", file=sys.stderr)
        sys.exit(1)
    if not path.is_file():
        print(f"log-tail: {args.file}: Not a regular file", file=sys.stderr)
        sys.exit(1)

    # Show tail lines
    tail_lines = tail_file(path, args.lines)
    for line in tail_lines:
        out = process_line(line, use_color, min_rank, grep_pat)
        if out is not None:
            print(out, flush=True)

    if args.no_follow:
        return

    # Follow mode — reopen on rotation
    while True:
        should_reopen = follow_file(path, use_color, min_rank, grep_pat)
        if not should_reopen:
            break
        # File was rotated; try to reopen
        time.sleep(0.5)
        if not path.exists():
            break


if __name__ == "__main__":
    main()

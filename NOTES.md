# log-tail — Build Notes

## 2026-07-01 — Initial build

**What it does:** `log-tail app.log` follows a log file like `tail -f` but understands structure. Auto-detects NDJSON and plain-text, colorizes by level, filters with `--level` and `--grep`.

**Design decisions:**

- JSON detection: check if stripped line starts with `{` before `json.loads`. Cheap and avoids the JSON parser on every plain-text line. Lines that are JSON arrays or scalars are treated as plain text.
- Plain-text level: regex scan for `TRACE|DEBUG|INFO|NOTICE|WARN(?:ING)?|ERROR|ERR|FATAL|CRIT(?:ICAL)?` word boundary. Case-insensitive. First match wins. Lines with no match get INFO rank (pass TRACE/DEBUG/INFO filters, blocked by WARN+).
- Extra JSON fields: shown compactly with `json.dumps(separators=(',', ':'))` after the message. Keeps it readable without drowning the message.
- Color: auto-detected via `os.isatty`. Always off when piped. `--no-color` forces off. ANSI only in the level tag for plain text (leaves the rest of the line unmodified). Full color for JSON output.
- Follow mode: `select` with 0.2s timeout. Reopens on file rotation (checks `path.exists()`). Brief gap window on rotation is documented as a limitation.
- Level aliases: `WARNING`→`WARN`, `ERR`→`ERROR`, `CRIT`→`CRITICAL` — matched at normalize time so `--level WARNING` and `--level WARN` behave identically.

**What works:**
- 57 tests passing
- JSON and plain text both handled, mixed files work
- `--level` filter with full hierarchy (TRACE through CRITICAL)
- `--grep` regex filter
- `--no-follow` mode for batch use
- `--no-color` + auto-TTY detection
- stdin mode (`log-tail -` or piped)
- `tail_file` reads last N lines efficiently from large files (block-read from end)
- File rotation reopen in follow mode

**What doesn't work / limitations:**
- Multi-line JSON (one object per line only)
- Level detection in plain text can misfire if the message contains a level keyword not as the actual level
- Windows not supported (uses `select` on file descriptor)
- No `--since` / time-based filtering (out of scope)
- No rate limiting / dedup for high-volume logs

**Tests:** 57 passing (0 skipped, 0 failures)

**Status:** Ready to ship. Queue on gh auth wall like the others.

# log-tail

Smart tail for structured and plain logs with filtering and color.

`log-tail app.log` follows a log file in real time — like `tail -f` — but understands log structure. It auto-detects JSON (NDJSON) and plain-text logs, colorizes by level, and lets you filter without grepping manually.

## Install

```bash
bash install.sh
```

Requires Python 3.6+. No external dependencies.

## Usage

```
log-tail [OPTIONS] [FILE]

FILE: path to a log file, or - for stdin (default: -)
```

### Options

| Option | Description |
|--------|-------------|
| `--level LEVEL` | Minimum level to show: TRACE, DEBUG, INFO, WARN, ERROR, FATAL, CRITICAL |
| `--grep PATTERN` | Only show lines matching this regex |
| `--lines N`, `-n N` | Lines from end before following (default: 10) |
| `--no-follow`, `-F` | Print tail and exit; don't follow |
| `--no-color` | Disable ANSI color (auto-disabled when not a TTY) |

## Examples

```bash
# Follow a log file, last 10 lines then live
log-tail app.log

# Only show errors and above
log-tail --level ERROR app.log

# Only lines matching a pattern
log-tail --grep "timeout" app.log

# Show last 50 lines and exit
log-tail --no-follow --lines 50 app.log

# Pipe-safe (auto-detects non-TTY, disables color)
log-tail app.log | grep something

# From stdin
journalctl -f | log-tail -

# Force no color for logging
log-tail --no-color app.log >> summary.txt
```

## Log Format Detection

**JSON (NDJSON):** Lines starting with `{` are parsed as JSON. Recognized field names:

- Level: `level`, `lvl`, `severity`, `log_level`, `loglevel`
- Message: `msg`, `message`, `text`, `body`, `log`
- Timestamp: `time`, `timestamp`, `ts`, `@timestamp`, `datetime`, `date`

Extra fields are shown compactly after the message.

**Plain text:** Level keywords (`ERROR`, `WARN`, `INFO`, `DEBUG`, `TRACE`, `FATAL`, `CRITICAL`) are detected anywhere in the line (case-insensitive). Lines with no detectable level are treated as INFO rank.

## Level Hierarchy

```
TRACE < DEBUG < INFO < NOTICE < WARN < ERROR < FATAL < CRITICAL
```

`--level WARN` shows WARN, ERROR, FATAL, and CRITICAL; suppresses TRACE, DEBUG, INFO, NOTICE.

Aliases recognized: `WARNING` → WARN, `ERR` → ERROR, `CRIT` → CRITICAL.

## Limitations

- Linux/macOS only (uses `select` for follow mode).
- JSON detection requires lines to start with `{` — no multi-line JSON.
- `--follow` mode reopens on file rotation but has a brief gap window.
- Plain-text level detection matches the first level keyword found; may misfire on log lines that contain level words in message content.

## License

MIT

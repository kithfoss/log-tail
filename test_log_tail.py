"""Tests for log-tail."""

import json
import re
import sys
import unittest
from unittest.mock import patch
from io import StringIO
from pathlib import Path
import tempfile
import os

# Allow import from same directory
sys.path.insert(0, str(Path(__file__).parent))
from log_tail import (
    try_parse_json,
    extract_json_fields,
    format_json_line,
    format_plain_line,
    detect_plain_level,
    normalize_level,
    level_rank,
    colorize_level,
    process_line,
    tail_file,
    LEVEL_RANK,
)


class TestNormalize(unittest.TestCase):
    def test_basic(self):
        self.assertEqual(normalize_level("INFO"), "INFO")
        self.assertEqual(normalize_level("info"), "INFO")
        self.assertEqual(normalize_level("WARNING"), "WARN")
        self.assertEqual(normalize_level("WARN"), "WARN")
        self.assertEqual(normalize_level("ERR"), "ERROR")
        self.assertEqual(normalize_level("CRIT"), "CRITICAL")
        self.assertEqual(normalize_level("CRITICAL"), "CRITICAL")
        self.assertEqual(normalize_level("FATAL"), "FATAL")
        self.assertEqual(normalize_level("DEBUG"), "DEBUG")
        self.assertEqual(normalize_level("TRACE"), "TRACE")

    def test_case_insensitive(self):
        self.assertEqual(normalize_level("error"), "ERROR")
        self.assertEqual(normalize_level("Error"), "ERROR")
        self.assertEqual(normalize_level("wArN"), "WARN")

    def test_unknown_passthrough(self):
        result = normalize_level("BOGUS")
        self.assertEqual(result, "BOGUS")


class TestLevelRank(unittest.TestCase):
    def test_ordering(self):
        self.assertLess(level_rank("TRACE"), level_rank("DEBUG"))
        self.assertLess(level_rank("DEBUG"), level_rank("INFO"))
        self.assertLess(level_rank("INFO"), level_rank("WARN"))
        self.assertLess(level_rank("WARN"), level_rank("ERROR"))
        self.assertLess(level_rank("ERROR"), level_rank("FATAL"))
        self.assertLess(level_rank("FATAL"), level_rank("CRITICAL"))

    def test_warn_equals_warning(self):
        self.assertEqual(level_rank("WARN"), level_rank("WARNING"))

    def test_err_equals_error(self):
        self.assertEqual(level_rank("ERR"), level_rank("ERROR"))

    def test_default_unknown(self):
        self.assertEqual(level_rank("BOGUS"), 2)  # falls back to INFO rank


class TestTryParseJson(unittest.TestCase):
    def test_valid_json_object(self):
        obj = try_parse_json('{"level": "INFO", "msg": "hello"}')
        self.assertIsNotNone(obj)
        self.assertEqual(obj["level"], "INFO")

    def test_invalid_json(self):
        self.assertIsNone(try_parse_json("this is plain text"))

    def test_json_array_not_object(self):
        self.assertIsNone(try_parse_json("[1, 2, 3]"))

    def test_empty_line(self):
        self.assertIsNone(try_parse_json(""))
        self.assertIsNone(try_parse_json("   "))

    def test_nested(self):
        obj = try_parse_json('{"level":"ERROR","data":{"key":"val"}}')
        self.assertIsNotNone(obj)
        self.assertEqual(obj["data"]["key"], "val")


class TestExtractJsonFields(unittest.TestCase):
    def test_standard_fields(self):
        obj = {"level": "INFO", "msg": "hello", "time": "2026-07-01T12:00:00Z"}
        level, msg, ts = extract_json_fields(obj)
        self.assertEqual(level, "INFO")
        self.assertEqual(msg, "hello")
        self.assertEqual(ts, "2026-07-01T12:00:00Z")

    def test_alternate_keys(self):
        obj = {"severity": "ERROR", "message": "oops", "timestamp": "12:00"}
        level, msg, ts = extract_json_fields(obj)
        self.assertEqual(level, "ERROR")
        self.assertEqual(msg, "oops")
        self.assertEqual(ts, "12:00")

    def test_missing_fields(self):
        obj = {"foo": "bar"}
        level, msg, ts = extract_json_fields(obj)
        self.assertIsNone(level)
        self.assertIsNone(msg)
        self.assertIsNone(ts)

    def test_lvl_key(self):
        obj = {"lvl": "WARN", "text": "something"}
        level, msg, ts = extract_json_fields(obj)
        self.assertEqual(level, "WARN")
        self.assertEqual(msg, "something")

    def test_ts_key(self):
        obj = {"msg": "hello", "ts": 1234567890}
        _, _, ts = extract_json_fields(obj)
        self.assertEqual(ts, "1234567890")


class TestFormatJsonLine(unittest.TestCase):
    def _fmt(self, line, use_color=False, min_rank=0, grep=None):
        pat = re.compile(grep) if grep else None
        return format_json_line(line, use_color, min_rank, pat)

    def test_basic_output(self):
        line = '{"level":"INFO","msg":"started","time":"12:00"}'
        result = self._fmt(line)
        self.assertIsNotNone(result)
        self.assertIn("started", result)
        self.assertIn("INFO", result)
        self.assertIn("12:00", result)

    def test_level_filter_suppresses(self):
        line = '{"level":"DEBUG","msg":"verbose"}'
        result = self._fmt(line, min_rank=LEVEL_RANK["ERROR"])
        self.assertIsNone(result)

    def test_level_filter_passes(self):
        line = '{"level":"ERROR","msg":"boom"}'
        result = self._fmt(line, min_rank=LEVEL_RANK["ERROR"])
        self.assertIsNotNone(result)
        self.assertIn("boom", result)

    def test_grep_filter_suppresses(self):
        line = '{"level":"INFO","msg":"hello world"}'
        result = self._fmt(line, grep="timeout")
        self.assertIsNone(result)

    def test_grep_filter_passes(self):
        line = '{"level":"INFO","msg":"connection timeout"}'
        result = self._fmt(line, grep="timeout")
        self.assertIsNotNone(result)

    def test_not_json_returns_none(self):
        result = self._fmt("plain text line")
        self.assertIsNone(result)

    def test_extra_fields_shown(self):
        line = '{"level":"INFO","msg":"test","host":"server1"}'
        result = self._fmt(line)
        self.assertIn("host", result)
        self.assertIn("server1", result)

    def test_no_msg_field_shows_extras(self):
        line = '{"level":"ERROR","code":500,"url":"/api"}'
        result = self._fmt(line)
        self.assertIsNotNone(result)
        # Should show the extra fields since no msg
        self.assertIn("ERROR", result)

    def test_no_color_no_ansi(self):
        line = '{"level":"ERROR","msg":"boom"}'
        result = self._fmt(line, use_color=False)
        self.assertNotIn("\033[", result)

    def test_warn_level_filter(self):
        line_debug = '{"level":"DEBUG","msg":"verbose"}'
        line_warn = '{"level":"WARN","msg":"watch out"}'
        line_error = '{"level":"ERROR","msg":"boom"}'
        min_rank = LEVEL_RANK["WARN"]
        self.assertIsNone(self._fmt(line_debug, min_rank=min_rank))
        self.assertIsNotNone(self._fmt(line_warn, min_rank=min_rank))
        self.assertIsNotNone(self._fmt(line_error, min_rank=min_rank))


class TestDetectPlainLevel(unittest.TestCase):
    def test_basic_levels(self):
        self.assertEqual(detect_plain_level("2026-07-01 ERROR: disk full"), "ERROR")
        self.assertEqual(detect_plain_level("[INFO] server started"), "INFO")
        self.assertEqual(detect_plain_level("WARN: slow query"), "WARN")
        self.assertEqual(detect_plain_level("DEBUG mode enabled"), "DEBUG")
        self.assertEqual(detect_plain_level("WARNING: deprecated"), "WARN")
        self.assertEqual(detect_plain_level("FATAL: cannot continue"), "FATAL")

    def test_case_insensitive(self):
        self.assertEqual(detect_plain_level("error: something bad"), "ERROR")
        self.assertEqual(detect_plain_level("Info: server up"), "INFO")

    def test_no_level_returns_none(self):
        self.assertIsNone(detect_plain_level("just a plain line with no level"))
        self.assertIsNone(detect_plain_level("2026-07-01 server started"))

    def test_err_detected(self):
        # ERR on its own word boundary
        self.assertEqual(detect_plain_level("ERR: connection refused"), "ERROR")


class TestFormatPlainLine(unittest.TestCase):
    def _fmt(self, line, use_color=False, min_rank=0, grep=None):
        pat = re.compile(grep) if grep else None
        return format_plain_line(line, use_color, min_rank, pat)

    def test_returns_stripped_line(self):
        result = self._fmt("INFO: server started\n")
        self.assertEqual(result, "INFO: server started")

    def test_level_filter_suppresses(self):
        result = self._fmt("DEBUG: verbose message", min_rank=LEVEL_RANK["ERROR"])
        self.assertIsNone(result)

    def test_level_filter_passes(self):
        result = self._fmt("ERROR: something bad", min_rank=LEVEL_RANK["ERROR"])
        self.assertIsNotNone(result)
        self.assertIn("ERROR", result)

    def test_grep_suppresses(self):
        result = self._fmt("INFO: server started", grep="timeout")
        self.assertIsNone(result)

    def test_grep_passes(self):
        result = self._fmt("ERROR: connection timeout", grep="timeout")
        self.assertIsNotNone(result)

    def test_unknown_level_passes_at_info_rank(self):
        # Lines with no detectable level get INFO rank — should pass INFO filter
        result = self._fmt("just a line", min_rank=LEVEL_RANK["INFO"])
        self.assertIsNotNone(result)

    def test_unknown_level_filtered_above_info(self):
        # Lines with no level get INFO rank — filtered out at WARN+
        result = self._fmt("just a line", min_rank=LEVEL_RANK["WARN"])
        self.assertIsNone(result)

    def test_no_color_no_ansi(self):
        result = self._fmt("ERROR: boom", use_color=False)
        self.assertNotIn("\033[", result)


class TestProcessLine(unittest.TestCase):
    def _proc(self, line, use_color=False, min_rank=0, grep=None):
        pat = re.compile(grep) if grep else None
        return process_line(line, use_color, min_rank, pat)

    def test_json_line_handled(self):
        line = '{"level":"INFO","msg":"hello"}'
        result = self._proc(line)
        self.assertIsNotNone(result)
        self.assertIn("hello", result)

    def test_plain_line_handled(self):
        line = "ERROR: something failed"
        result = self._proc(line)
        self.assertIsNotNone(result)
        self.assertIn("ERROR", result)

    def test_json_preferred_over_plain(self):
        # A valid JSON object shouldn't be processed as plain text
        line = '{"level":"DEBUG","msg":"step"}'
        result = self._proc(line)
        # Should show msg content
        self.assertIn("step", result)

    def test_level_filter_json(self):
        line = '{"level":"DEBUG","msg":"verbose"}'
        result = self._proc(line, min_rank=LEVEL_RANK["WARN"])
        self.assertIsNone(result)

    def test_level_filter_plain(self):
        result = self._proc("DEBUG verbose stuff", min_rank=LEVEL_RANK["WARN"])
        self.assertIsNone(result)

    def test_grep_filter(self):
        result = self._proc('{"level":"INFO","msg":"hello"}', grep="world")
        self.assertIsNone(result)


class TestTailFile(unittest.TestCase):
    def setUp(self):
        self.tmpfile = tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".log")

    def tearDown(self):
        os.unlink(self.tmpfile.name)

    def _write_lines(self, lines):
        with open(self.tmpfile.name, "w") as f:
            for line in lines:
                f.write(line + "\n")

    def test_returns_last_n_lines(self):
        lines = [f"line {i}" for i in range(20)]
        self._write_lines(lines)
        result = tail_file(Path(self.tmpfile.name), 5)
        self.assertEqual(len(result), 5)
        self.assertEqual(result[-1], "line 19")
        self.assertEqual(result[0], "line 15")

    def test_fewer_than_n_lines(self):
        lines = ["a", "b", "c"]
        self._write_lines(lines)
        result = tail_file(Path(self.tmpfile.name), 10)
        self.assertEqual(len(result), 3)

    def test_empty_file(self):
        self.tmpfile.write("")
        self.tmpfile.flush()
        result = tail_file(Path(self.tmpfile.name), 10)
        self.assertEqual(result, [])

    def test_single_line(self):
        self._write_lines(["only line"])
        result = tail_file(Path(self.tmpfile.name), 5)
        self.assertIn("only line", result)

    def test_large_file(self):
        lines = [f"entry {i}: " + "x" * 100 for i in range(500)]
        self._write_lines(lines)
        result = tail_file(Path(self.tmpfile.name), 20)
        self.assertEqual(len(result), 20)
        self.assertIn("entry 499", result[-1])

    def test_exactly_n_lines(self):
        lines = [f"line {i}" for i in range(10)]
        self._write_lines(lines)
        result = tail_file(Path(self.tmpfile.name), 10)
        self.assertEqual(len(result), 10)


class TestColorizeLevel(unittest.TestCase):
    def test_no_color(self):
        result = colorize_level("ERROR", False)
        self.assertNotIn("\033[", result)
        self.assertIn("ERROR", result)

    def test_with_color(self):
        result = colorize_level("ERROR", True)
        self.assertIn("\033[", result)
        self.assertIn("ERROR", result)

    def test_level_padded(self):
        result = colorize_level("INFO", False)
        # Should be [INFO    ] — padded to 8 chars
        self.assertIn("[INFO", result)


class TestEndToEnd(unittest.TestCase):
    """Integration-style tests using actual file content."""

    def setUp(self):
        self.tmpfile = tempfile.NamedTemporaryFile(mode="w", delete=False, suffix=".log")

    def tearDown(self):
        os.unlink(self.tmpfile.name)

    def _write(self, content):
        with open(self.tmpfile.name, "w") as f:
            f.write(content)

    def test_mixed_json_and_plain(self):
        content = (
            '{"level":"INFO","msg":"server up"}\n'
            "ERROR: disk full\n"
            '{"level":"DEBUG","msg":"verbose"}\n'
            "plain line\n"
        )
        self._write(content)
        path = Path(self.tmpfile.name)
        from log_tail import tail_file, process_line
        lines = tail_file(path, 10)
        results = [process_line(l, False, 0, None) for l in lines]
        results = [r for r in results if r is not None]
        self.assertTrue(any("server up" in r for r in results))
        self.assertTrue(any("disk full" in r for r in results))
        self.assertTrue(any("verbose" in r for r in results))

    def test_level_filter_end_to_end(self):
        content = (
            '{"level":"DEBUG","msg":"debug msg"}\n'
            '{"level":"INFO","msg":"info msg"}\n'
            '{"level":"ERROR","msg":"error msg"}\n'
        )
        self._write(content)
        path = Path(self.tmpfile.name)
        from log_tail import tail_file, process_line, LEVEL_RANK
        lines = tail_file(path, 10)
        min_rank = LEVEL_RANK["ERROR"]
        results = [process_line(l, False, min_rank, None) for l in lines]
        results = [r for r in results if r is not None]
        self.assertEqual(len(results), 1)
        self.assertIn("error msg", results[0])

    def test_grep_filter_end_to_end(self):
        import re as _re
        content = (
            "INFO: connection established\n"
            "ERROR: connection timeout\n"
            "INFO: request complete\n"
        )
        self._write(content)
        path = Path(self.tmpfile.name)
        from log_tail import tail_file, process_line
        lines = tail_file(path, 10)
        grep_pat = _re.compile("timeout")
        results = [process_line(l, False, 0, grep_pat) for l in lines]
        results = [r for r in results if r is not None]
        self.assertEqual(len(results), 1)
        self.assertIn("timeout", results[0])


if __name__ == "__main__":
    unittest.main()

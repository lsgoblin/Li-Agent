"""Pi-style bounded UTF-8 output tail with lazy raw-log persistence.

Synchronous state machine; async callers serialize calls through run_disk.
Metadata uses snake_case equivalents of Pi's TruncationResult fields.
"""
import codecs
from pathlib import Path
from tempfile import NamedTemporaryFile

MAX_LINES = 2000
MAX_BYTES = 50 * 1024


def utf8_tail(text, limit):
    data = text.encode("utf-8")
    start = max(0, len(data) - limit)
    while start < len(data) and data[start] & 0xC0 == 0x80:
        start += 1
    return data[start:].decode("utf-8")


def truncate_tail(content, max_lines=MAX_LINES, max_bytes=MAX_BYTES):
    lines = content.split("\n") if content else []
    if content.endswith("\n"):
        lines.pop()
    total_bytes = len(content.encode("utf-8"))
    truncated = len(lines) > max_lines or total_bytes > max_bytes
    selected, size, partial, by = [], 0, False, None
    if truncated:
        by = "lines"
        for line in reversed(lines):
            if len(selected) >= max_lines:
                break
            n = len(line.encode("utf-8")) + bool(selected)
            if size + n > max_bytes:
                by = "bytes"
                if not selected:
                    selected.append(utf8_tail(line, max_bytes))
                    partial = True
                break
            selected.append(line)
            size += n
        if len(selected) >= max_lines:
            by = "lines"
        output = "\n".join(reversed(selected))
    else:
        output = content
    return dict(content=output, truncated=truncated, truncated_by=by,
                total_lines=len(lines), total_bytes=total_bytes,
                output_lines=len(selected) if truncated else len(lines),
                output_bytes=len(output.encode("utf-8")), last_line_partial=partial,
                first_line_exceeds_limit=False, max_lines=max_lines, max_bytes=max_bytes)


class OutputAccumulator:
    def __init__(self, max_lines=MAX_LINES, max_bytes=MAX_BYTES, *, encoding="utf-8", log_dir=None):
        self.log_dir = log_dir
        if type(max_lines) is not int or type(max_bytes) is not int or max_lines < 1 or max_bytes < 1:
            raise ValueError("Output limits must be positive")
        self.max_lines, self.max_bytes = max_lines, max_bytes
        self.decoder = codecs.getincrementaldecoder(encoding)(errors="replace")
        # Strip a decoded BOM once. utf-8-sig silently loses incomplete BOMs
        # at EOF; a normal decoder correctly emits a replacement character.
        self._consume_bom = encoding == "utf-8"
        self.raw_chunks, self.tail = [], ""
        self.raw_bytes = self.decoded_bytes = self.completed_lines = self.total_lines = 0
        self.last_line_bytes = 0
        self.boundary, self.finished = True, False
        self.file = None
        self.full_output_path = None
        self.closed = False
        self.failed = False

    def _decoded(self, text):
        if text and self._consume_bom:
            self._consume_bom = False
            text = text.removeprefix("\ufeff")
        if not text:
            return
        n = len(text.encode("utf-8"))
        self.decoded_bytes += n
        self.tail += text
        if len(self.tail.encode("utf-8")) > self.max_bytes * 4:
            data = self.tail.encode("utf-8")
            start = len(data) - self.max_bytes * 2
            while start < len(data) and data[start] & 0xC0 == 0x80:
                start += 1
            self.boundary = data[start-1] == 10
            self.tail = data[start:].decode("utf-8")
        if "\n" in text:
            self.completed_lines += text.count("\n")
            last = text.rsplit("\n", 1)[1]
            self.last_line_bytes = len(last.encode("utf-8"))
            open_line = bool(last)
        else:
            self.last_line_bytes += n
            open_line = True
        self.total_lines = self.completed_lines + open_line

    def _needs_file(self):
        return self.raw_bytes > self.max_bytes or self.decoded_bytes > self.max_bytes or self.total_lines > self.max_lines

    def _persist(self):
        if self.full_output_path is not None:
            return
        if self.closed:
            raise ValueError("Cannot persist closed output")
        try:
            self.file = NamedTemporaryFile(dir=self.log_dir, prefix="li-agent-bash-", suffix=".log", delete=False)
            path = str(Path(self.file.name).resolve())
            for data in self.raw_chunks:
                self._write(data)
        except OSError as exc:
            self._log_failure(exc)
        self.full_output_path = path
        self.raw_chunks.clear()

    def _log_failure(self, error):
        self.failed = True
        self.full_output_path = None
        try:
            self.close()
        except OSError as cleanup:
            raise OSError(f"完整日志写入失败：{error}；关闭失败：{cleanup}") from error
        raise OSError(f"完整日志持久化失败：{error}") from error

    def _write(self, data):
        view = memoryview(data)
        while view:
            written = self.file.write(view)
            if written is None or written <= 0:
                raise OSError("日志写入未取得进展")
            view = view[written:]

    def append(self, data):
        if self.finished or self.closed or self.failed:
            raise ValueError("Cannot append to finished output")
        self.raw_bytes += len(data)
        self._decoded(self.decoder.decode(data, final=False))
        if self.file is not None or self._needs_file():
            try:
                self._persist()
                self._write(data)
            except OSError as exc:
                if self.failed:
                    raise
                self._log_failure(exc)
        elif data:
            self.raw_chunks.append(data)

    def finish(self):
        if self.failed or (self.closed and not self.finished):
            raise ValueError("Cannot finish closed or failed output")
        if not self.finished:
            self.finished = True
            self._decoded(self.decoder.decode(b"", final=True))
            if self._needs_file():
                self._persist()

    def snapshot(self, *, persist_if_truncated=True):
        if self.failed:
            raise OSError("完整日志此前持久化失败，不能发布成功快照")
        content = self.tail
        if not self.boundary and "\n" in content:
            content = content.split("\n", 1)[1]
        truncation = truncate_tail(content, self.max_lines, self.max_bytes)
        truncated = self.total_lines > self.max_lines or self.decoded_bytes > self.max_bytes
        truncation.update(truncated=truncated, total_lines=self.total_lines, total_bytes=self.decoded_bytes)
        if truncated and truncation["truncated_by"] is None:
            truncation["truncated_by"] = "bytes" if self.decoded_bytes > self.max_bytes else "lines"
        if truncated and persist_if_truncated:
            self._persist()
        if self.file is not None:
            try:
                self.file.flush()
            except OSError as exc:
                self._log_failure(exc)
        return dict(content=truncation["content"], truncation=truncation, full_output_path=self.full_output_path)

    def close(self):
        self.closed = True
        file, self.file = self.file, None
        if file is not None:
            try:
                try:
                    file.flush()
                finally:
                    file.close()
            except OSError:
                self.failed = True
                self.full_output_path = None
                raise

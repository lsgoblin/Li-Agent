"""Parse untrusted PDF outside the runtime with a deadline enforced by the parent."""

import sys
from io import BytesIO


def main():
    if sys.platform.startswith("linux"):
        import resource
        resource.setrlimit(resource.RLIMIT_AS, (512 << 20, 512 << 20))
    from pypdf import PdfReader

    document = PdfReader(BytesIO(sys.stdin.buffer.read()))
    if document.is_encrypted or len(document.pages) > 100:
        sys.exit(1)
    remaining = 256_000
    for page in document.pages:
        block = (page.extract_text() + "\n").encode("utf-8")[:remaining]
        sys.stdout.buffer.write(block)
        remaining -= len(block)
        if not remaining:
            break


if __name__ == "__main__":
    main()

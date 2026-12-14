"""Low-level, byte-preserving helpers for PDF content streams.

The only automatic rewrite performed here is the removal of a *complete*
marked-content section whose property list explicitly says
``/Subtype /Watermark``.  Every byte outside those sections is kept as-is.
This is intentionally much narrower than flattening or re-printing a PDF.
"""
from __future__ import annotations

import re
from typing import List, Tuple


_WHITESPACE = b"\x00\t\n\x0c\r "
_DELIMITERS = b"()<>[]{}/%"
_NAME_END = set(_WHITESPACE + _DELIMITERS)
_WATERMARK_SUBTYPE = re.compile(rb"/Subtype\s*/Watermark(?![A-Za-z0-9_])")


def _skip_ws_comments(data: bytes, i: int) -> int:
    n = len(data)
    while i < n:
        c = data[i]
        if c in _WHITESPACE:
            i += 1
        elif c == 0x25:  # % comment
            j = data.find(b"\n", i)
            i = n if j < 0 else j + 1
        else:
            break
    return i


def _skip_name(data: bytes, i: int) -> int:
    """i points at '/'."""
    i += 1
    n = len(data)
    while i < n and data[i] not in _NAME_END:
        i += 1
    return i


def _skip_literal_string(data: bytes, i: int) -> int:
    """i points at '('; handles nested parentheses and backslash escapes."""
    n = len(data)
    depth = 0
    while i < n:
        c = data[i]
        if c == 0x5C:  # backslash
            i += 2
            continue
        if c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    raise ValueError("unterminated PDF literal string")


def _skip_hex_string(data: bytes, i: int) -> int:
    """i points at a single '<' that starts a hex string."""
    j = data.find(b">", i + 1)
    if j < 0:
        raise ValueError("unterminated PDF hex string")
    return j + 1


def _skip_dict(data: bytes, i: int) -> int:
    """i points at '<<'. Handles nested dictionaries, strings and comments."""
    n = len(data)
    depth = 0
    while i < n:
        if data.startswith(b"<<", i):
            depth += 1
            i += 2
        elif data.startswith(b">>", i):
            depth -= 1
            i += 2
            if depth == 0:
                return i
        elif data[i] == 0x28:
            i = _skip_literal_string(data, i)
        elif data[i] == 0x3C:
            i = _skip_hex_string(data, i)
        elif data[i] == 0x25:
            j = data.find(b"\n", i)
            i = n if j < 0 else j + 1
        else:
            i += 1
    raise ValueError("unterminated PDF dictionary")


def _skip_other_object(data: bytes, i: int) -> int:
    """Skip a token/object used as a marked-content property operand."""
    c = data[i]
    if c == 0x28:
        return _skip_literal_string(data, i)
    if c == 0x3C:
        if data.startswith(b"<<", i):
            return _skip_dict(data, i)
        return _skip_hex_string(data, i)
    if c == 0x2F:
        return _skip_name(data, i)
    if c == 0x5B:  # array: operands may be rare for property lists
        depth = 0
        n = len(data)
        while i < n:
            c = data[i]
            if c == 0x5B:
                depth += 1
                i += 1
            elif c == 0x5D:
                depth -= 1
                i += 1
                if depth == 0:
                    return i
            elif c == 0x28:
                i = _skip_literal_string(data, i)
            elif c == 0x3C:
                if data.startswith(b"<<", i):
                    i = _skip_dict(data, i)
                else:
                    i = _skip_hex_string(data, i)
            elif c == 0x2F:
                i = _skip_name(data, i)
            else:
                i += 1
        raise ValueError("unterminated PDF array")
    j = i
    n = len(data)
    while j < n and data[j] not in _NAME_END:
        j += 1
    if j == i:
        raise ValueError("cannot parse marked-content operand")
    return j


def _is_alpha_word(c: int) -> bool:
    return 65 <= c <= 90 or 97 <= c <= 122


def _find_marked_end(data: bytes, i: int) -> int:
    """Starting just after a BDC operator, return index just after its EMC.

    Strings, hex strings, dictionaries, names and comments are skipped so the
    words BDC/BMC/EMC embedded in them are never counted as operators.
    Nested marked-content sections are supported.
    """
    n = len(data)
    depth = 1
    while i < n:
        c = data[i]
        if c in _WHITESPACE:
            i += 1
            continue
        if c == 0x25:
            j = data.find(b"\n", i)
            i = n if j < 0 else j + 1
            continue
        if c == 0x28:
            i = _skip_literal_string(data, i)
            continue
        if c == 0x3C:
            i = _skip_dict(data, i) if data.startswith(b"<<", i) else _skip_hex_string(data, i)
            continue
        if c == 0x2F:
            i = _skip_name(data, i)
            continue
        if _is_alpha_word(c):
            j = i + 1
            while j < n and (_is_alpha_word(data[j]) or 48 <= data[j] <= 57 or data[j] in b"*'"):
                j += 1
            word = data[i:j]
            if word in (b"BDC", b"BMC"):
                depth += 1
            elif word == b"EMC":
                depth -= 1
                if depth == 0:
                    return j
            i = j
            continue
        i += 1
    raise ValueError("unbalanced marked-content section")


def strip_watermark_artifacts(data: bytes) -> Tuple[bytes, int]:
    """Remove complete ``/Artifact ... /Subtype /Watermark ... BDC`` sections.

    Returns ``(new_bytes, removed_block_count)``.  If no explicit watermark
    section is present the exact original bytes are returned.  If a matching
    section is malformed, ``ValueError`` is raised: callers must leave the
    stream untouched and turn the page into a question instead of guessing.
    """
    n = len(data)
    search_from = 0
    cuts: List[Tuple[int, int]] = []
    while True:
        hit = data.find(b"/Artifact", search_from)
        if hit < 0:
            break
        # Ensure an exact PDF name token, not a prefix of another name.
        before_ok = hit == 0 or data[hit - 1] in _NAME_END
        after_name = hit + len(b"/Artifact")
        if not before_ok or (after_name < n and data[after_name] not in _NAME_END):
            search_from = after_name
            continue
        i = _skip_ws_comments(data, after_name)
        if i >= n or (data[i] != 0x2F and not data.startswith(b"<<", i) and data[i] != 0x5B):
            search_from = after_name
            continue
        try:
            prop_end = _skip_other_object(data, i)
        except ValueError:
            search_from = after_name
            continue
        header = data[i:prop_end]
        j = _skip_ws_comments(data, prop_end)
        if not data.startswith(b"BDC", j) or (j + 3 < n and data[j + 3] not in _NAME_END):
            search_from = after_name
            continue
        if not _WATERMARK_SUBTYPE.search(header):
            search_from = j + 3
            continue
        end = _find_marked_end(data, j + 3)
        cut_end = end
        # Drop the separator whitespace belonging to the vanished section.
        while cut_end < n and data[cut_end] in _WHITESPACE:
            cut_end += 1
        cuts.append((hit, cut_end))
        search_from = cut_end
    if not cuts:
        return data, 0
    out = bytearray()
    last = 0
    for a, b in cuts:
        out.extend(data[last:a])
        last = b
    out.extend(data[last:])
    return bytes(out), len(cuts)


def count_watermark_artifacts(data: bytes) -> int:
    """Count complete watermark-tagged sections without retaining new bytes."""
    _, count = strip_watermark_artifacts(data)
    return count


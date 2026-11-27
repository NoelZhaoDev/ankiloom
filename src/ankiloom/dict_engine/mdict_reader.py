"""Pure-Python streaming MDict v1.2 / v2.0 (.mdx / .mdd) binary reader.

Streams blocks sequentially from disk (low peak RAM even on multi-GB .mdd files),
supports uncompressed (type 0) and zlib-compressed (type 2) blocks plus Ripemd128
fast-decryption of v2.0 encrypted key-block headers, with zero C-extension build
dependencies on Python 3.13+.
"""

from __future__ import annotations

import re
import struct
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

_ATTR_RE = re.compile(r'(\w+)="([^"]*)"')


# ---------------------------------------------------------------------------
# Pure-Python RIPEMD-128 (for MDict v2.0 encrypted key block index decryption)
# ---------------------------------------------------------------------------

def _rol32(x: int, n: int) -> int:
    return ((x << n) | (x >> (32 - n))) & 0xFFFFFFFF


def _ripemd128(data: bytes) -> bytes:
    msg = bytearray(data)
    orig_len_bits = len(msg) * 8
    msg.append(0x80)
    while (len(msg) % 64) != 56:
        msg.append(0)
    msg.extend(struct.pack("<Q", orig_len_bits))

    h0, h1, h2, h3 = 0x67452301, 0xEFCDAB89, 0x98BADCFE, 0x10325476

    rl = [
        0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15,
        7, 4, 13, 1, 10, 6, 15, 3, 12, 0, 9, 5, 2, 14, 11, 8,
        3, 10, 14, 4, 9, 15, 8, 1, 2, 7, 0, 6, 13, 11, 5, 12,
        1, 9, 11, 10, 0, 8, 12, 4, 13, 3, 7, 15, 14, 5, 6, 2,
    ]
    rr = [
        5, 14, 7, 0, 9, 2, 11, 4, 13, 6, 15, 8, 1, 10, 3, 12,
        6, 11, 3, 7, 0, 13, 5, 10, 14, 15, 8, 12, 4, 9, 1, 2,
        15, 5, 1, 3, 7, 14, 6, 9, 11, 8, 12, 2, 10, 0, 4, 13,
        8, 6, 4, 1, 3, 11, 15, 0, 5, 12, 2, 13, 9, 7, 10, 14,
    ]
    sl = [
        11, 14, 15, 12, 5, 8, 7, 9, 11, 13, 14, 15, 6, 7, 9, 8,
        7, 6, 8, 13, 11, 9, 7, 15, 7, 12, 15, 9, 11, 7, 13, 12,
        11, 13, 6, 7, 14, 9, 13, 15, 14, 8, 13, 6, 5, 12, 7, 5,
        11, 12, 14, 15, 14, 15, 9, 8, 9, 14, 5, 6, 8, 6, 5, 12,
    ]
    sr = [
        8, 9, 9, 11, 13, 15, 15, 5, 7, 7, 8, 11, 14, 14, 12, 6,
        9, 13, 15, 7, 12, 8, 9, 11, 7, 7, 12, 7, 6, 15, 13, 11,
        9, 7, 15, 11, 8, 6, 6, 14, 12, 13, 5, 14, 13, 13, 7, 5,
        15, 5, 8, 11, 14, 14, 6, 14, 6, 9, 12, 9, 12, 5, 15, 8,
    ]

    for i in range(0, len(msg), 64):
        x = struct.unpack("<16I", msg[i : i + 64])
        al, bl, cl, dl = h0, h1, h2, h3
        ar, br, cr, dr = h0, h1, h2, h3

        for j in range(64):
            if j < 16:
                fl = bl ^ cl ^ dl
                kl = 0x00000000
                fr = (br & dr) | (cr & (~dr & 0xFFFFFFFF))
                kr = 0x50A28BE6
            elif j < 32:
                fl = (bl & cl) | ((~bl & 0xFFFFFFFF) & dl)
                kl = 0x5A827999
                fr = (br | (~cr & 0xFFFFFFFF)) ^ dr
                kr = 0x5C4DD124
            elif j < 48:
                fl = (bl | (~cl & 0xFFFFFFFF)) ^ dl
                kl = 0x6ED9EBA1
                fr = (br & cr) | ((~br & 0xFFFFFFFF) & dr)
                kr = 0x6D703EF3
            else:
                fl = (bl & dl) | (cl & (~dl & 0xFFFFFFFF))
                kl = 0x8F1BBCDC
                fr = br ^ cr ^ dr
                kr = 0x00000000

            t = _rol32((al + fl + x[rl[j]] + kl) & 0xFFFFFFFF, sl[j])
            al, dl, cl, bl = dl, cl, bl, t

            t = _rol32((ar + fr + x[rr[j]] + kr) & 0xFFFFFFFF, sr[j])
            ar, dr, cr, br = dr, cr, br, t

        t = (h1 + cl + dr) & 0xFFFFFFFF
        h1 = (h2 + dl + ar) & 0xFFFFFFFF
        h2 = (h3 + al + br) & 0xFFFFFFFF
        h3 = (h0 + bl + cr) & 0xFFFFFFFF
        h0 = t

    return struct.pack("<4I", h0, h1, h2, h3)


def _fast_decrypt(data: bytes, key: bytes) -> bytes:
    b = bytearray(data)
    previous = 0x36
    key_len = len(key)
    for i in range(len(b)):
        t = ((b[i] >> 4) | (b[i] << 4)) & 0xFF
        t = t ^ previous ^ (i & 0xFF) ^ key[i % key_len]
        previous = b[i]
        b[i] = t
    return bytes(b)


def _mdx_decrypt(comp_block: bytes) -> bytes:
    key = _ripemd128(comp_block[4:8] + b"\x95\x36\x00\x00")
    return comp_block[:8] + _fast_decrypt(comp_block[8:], key)


def _decompress_block(block: bytes) -> bytes:
    block_type = block[:4]
    adler32_expected = struct.unpack(">I", block[4:8])[0]
    payload = block[8:]

    if block_type == b"\x00\x00\x00\x00":
        raw = payload
    elif block_type == b"\x02\x00\x00\x00":
        raw = zlib.decompress(payload)
    elif block_type == b"\x01\x00\x00\x00":
        try:
            import lzo  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "This legacy MDict file uses LZO compression; please install python-lzo or convert to zlib."
            ) from exc
        raw = lzo.decompress(payload)
    else:
        raise ValueError(f"Unsupported MDict compression type: {block_type!r}")

    if (zlib.adler32(raw) & 0xFFFFFFFF) != adler32_expected:
        raise ValueError("MDict block Adler-32 checksum mismatch")
    return raw


def _read_exact(fh: BinaryIO, n: int, path: Path) -> bytes:
    chunk = fh.read(n)
    if len(chunk) != n:
        raise ValueError(f"Unexpected EOF in MDict file {path}")
    return chunk


@dataclass(frozen=True)
class MDictHeader:
    version: float
    encoding: str
    encrypted: int
    title: str
    description: str
    raw_attrs: dict[str, str]


@dataclass(frozen=True)
class MDictProbeInfo:
    path: str
    is_mdd: bool
    size_bytes: int
    version: float
    encoding: str
    encrypted: int
    title: str
    num_entries: int
    compression: str
    supported: bool
    note: str
    sample_keys: list[str]
    extension_counts: dict[str, int]


class _BaseMDictReader:
    def __init__(self, path: str | Path, *, is_mdd: bool = False) -> None:
        self.path = Path(path)
        self.is_mdd = is_mdd
        if not self.path.exists():
            raise FileNotFoundError(f"MDict file not found: {self.path}")

        with self.path.open("rb") as fh:
            self.header = self._read_header(fh)
            self._key_section_offset = fh.tell()

        self._version = self.header.version
        self._number_format = ">Q" if self._version >= 2.0 else ">I"
        self._number_width = 8 if self._version >= 2.0 else 4
        self._encoding = "utf-16-le" if is_mdd else self._normalize_encoding(self.header.encoding)
        self._char_width = 2 if self._encoding.startswith("utf-16") else 1

    @staticmethod
    def _normalize_encoding(enc: str) -> str:
        low = enc.strip().lower()
        if low in ("", "utf-8", "utf8"):
            return "utf-8"
        if low in ("utf-16", "utf16", "utf-16-le", "utf-16le"):
            return "utf-16-le"
        if low in ("gbk", "gb2312", "gb18030"):
            return "gb18030"
        return low

    def _read_header(self, fh: BinaryIO) -> MDictHeader:
        header_size = struct.unpack(">I", _read_exact(fh, 4, self.path))[0]
        header_bytes = _read_exact(fh, header_size, self.path)
        checksum = struct.unpack("<I", _read_exact(fh, 4, self.path))[0]
        if (zlib.adler32(header_bytes) & 0xFFFFFFFF) != checksum:
            raise ValueError(f"MDict header checksum mismatch in {self.path}")

        header_text = header_bytes.decode("utf-16-le").rstrip("\x00")
        attrs = dict(_ATTR_RE.findall(header_text))
        version = float(attrs.get("GeneratedByEngineVersion", "2.0"))
        encrypted_raw = attrs.get("Encrypted", "0")
        if encrypted_raw in ("", "No"):
            encrypted = 0
        elif encrypted_raw == "Yes":
            encrypted = 1
        else:
            encrypted = int(encrypted_raw)

        return MDictHeader(
            version=version,
            encoding=attrs.get("Encoding", "UTF-8"),
            encrypted=encrypted,
            title=attrs.get("Title", self.path.stem),
            description=attrs.get("Description", ""),
            raw_attrs=attrs,
        )

    def _read_key_list(self, fh: BinaryIO) -> list[tuple[int, str]]:
        if self._version >= 2.0:
            header_bytes = _read_exact(fh, 40, self.path)
            checksum = struct.unpack(">I", _read_exact(fh, 4, self.path))[0]
            if (zlib.adler32(header_bytes) & 0xFFFFFFFF) != checksum:
                raise ValueError("MDict key header checksum mismatch")
            num_blocks, num_entries, _decomp_len, key_info_len, key_blocks_len = struct.unpack(
                ">5Q", header_bytes
            )
        else:
            header_bytes = _read_exact(fh, 16, self.path)
            num_blocks, num_entries, key_info_len, key_blocks_len = struct.unpack(
                ">4I", header_bytes
            )

        key_info_raw = _read_exact(fh, key_info_len, self.path)
        if self._version >= 2.0:
            if self.header.encrypted & 2:
                key_info_raw = _mdx_decrypt(key_info_raw)
            key_info = _decompress_block(key_info_raw)
        else:
            key_info = key_info_raw

        block_infos: list[tuple[int, int]] = []
        i = 0
        text_term = 1 if self._version >= 2.0 else 0
        size_fmt = ">H" if self._version >= 2.0 else ">B"
        size_w = 2 if self._version >= 2.0 else 1

        for _ in range(num_blocks):
            i += self._number_width
            first_size = struct.unpack(size_fmt, key_info[i : i + size_w])[0]
            i += size_w + (first_size + text_term) * self._char_width
            last_size = struct.unpack(size_fmt, key_info[i : i + size_w])[0]
            i += size_w + (last_size + text_term) * self._char_width
            comp_size = struct.unpack(self._number_format, key_info[i : i + self._number_width])[0]
            i += self._number_width
            decomp_size = struct.unpack(
                self._number_format, key_info[i : i + self._number_width]
            )[0]
            i += self._number_width
            block_infos.append((comp_size, decomp_size))

        key_list: list[tuple[int, str]] = []
        read_total = 0
        for comp_size, _decomp_size in block_infos:
            comp_chunk = _read_exact(fh, comp_size, self.path)
            read_total += comp_size
            block = _decompress_block(comp_chunk)
            key_list.extend(self._split_key_block(block))

        if read_total != key_blocks_len:
            raise ValueError(
                f"MDict key blocks length mismatch: expected {key_blocks_len}, read {read_total}"
            )
        if len(key_list) != num_entries:
            raise ValueError(
                f"MDict key count mismatch: expected {num_entries}, got {len(key_list)}"
            )
        return key_list

    def _split_key_block(self, block: bytes) -> list[tuple[int, str]]:
        result: list[tuple[int, str]] = []
        pos = 0
        end = len(block)
        while pos < end:
            record_offset = struct.unpack(
                self._number_format, block[pos : pos + self._number_width]
            )[0]
            pos += self._number_width
            text_start = pos
            if self._char_width == 2:
                while pos + 1 < end and (block[pos] != 0 or block[pos + 1] != 0):
                    pos += 2
                raw_key = block[text_start:pos]
                pos += 2
            else:
                zero_idx = block.find(b"\x00", pos)
                if zero_idx == -1:
                    raw_key = block[text_start:end]
                    pos = end
                else:
                    raw_key = block[text_start:zero_idx]
                    pos = zero_idx + 1
            result.append((record_offset, raw_key.decode(self._encoding, errors="replace")))
        return result

    def iter_raw_records(self) -> Iterator[tuple[str, bytes]]:
        with self.path.open("rb") as fh:
            fh.seek(self._key_section_offset)
            key_list = self._read_key_list(fh)

            num_record_blocks = struct.unpack(
                self._number_format, _read_exact(fh, self._number_width, self.path)
            )[0]
            num_entries = struct.unpack(
                self._number_format, _read_exact(fh, self._number_width, self.path)
            )[0]
            _record_info_size = struct.unpack(
                self._number_format, _read_exact(fh, self._number_width, self.path)
            )[0]
            _record_blocks_size = struct.unpack(
                self._number_format, _read_exact(fh, self._number_width, self.path)
            )[0]

            if num_entries != len(key_list):
                raise ValueError("MDict record entry count does not match key list")

            record_block_sizes: list[tuple[int, int]] = []
            for _ in range(num_record_blocks):
                comp_size = struct.unpack(
                    self._number_format, _read_exact(fh, self._number_width, self.path)
                )[0]
                decomp_size = struct.unpack(
                    self._number_format, _read_exact(fh, self._number_width, self.path)
                )[0]
                record_block_sizes.append((comp_size, decomp_size))

            key_idx = 0
            total_keys = len(key_list)
            total_uncomp_size = sum(d for _, d in record_block_sizes)
            buf = bytearray()
            buf_start_offset = 0

            for comp_size, _decomp_size in record_block_sizes:
                block_bytes = _decompress_block(_read_exact(fh, comp_size, self.path))
                buf.extend(block_bytes)
                buf_end_offset = buf_start_offset + len(buf)

                consumed_until = buf_start_offset
                while key_idx < total_keys:
                    rec_start, key_text = key_list[key_idx]
                    rec_end = (
                        key_list[key_idx + 1][0]
                        if key_idx + 1 < total_keys
                        else total_uncomp_size
                    )
                    if rec_end > buf_end_offset:
                        break
                    local_start = rec_start - buf_start_offset
                    local_end = rec_end - buf_start_offset
                    yield key_text, bytes(buf[local_start:local_end])
                    consumed_until = rec_end
                    key_idx += 1

                if consumed_until > buf_start_offset:
                    trim = consumed_until - buf_start_offset
                    del buf[:trim]
                    buf_start_offset = consumed_until

    def probe(self, *, sample_limit: int = 8) -> MDictProbeInfo:
        """Inspect header, entry count, first-block compression, and key stats without scanning records."""
        size_bytes = self.path.stat().st_size
        ext_counts: dict[str, int] = {}
        sample_keys: list[str] = []
        compression = "unknown"
        num_entries = 0
        supported = True
        note = "OK"

        try:
            with self.path.open("rb") as fh:
                fh.seek(self._key_section_offset)
                key_list = self._read_key_list(fh)
                num_entries = len(key_list)
                sample_keys = [k for _, k in key_list[:sample_limit]]

                if self.is_mdd:
                    for _, raw_k in key_list:
                        cleaned = raw_k.replace("\\", "/").strip().lower()
                        suffix = Path(cleaned).suffix or "(none)"
                        ext_counts[suffix] = ext_counts.get(suffix, 0) + 1

                num_record_blocks = struct.unpack(
                    self._number_format, _read_exact(fh, self._number_width, self.path)
                )[0]
                _num_rec_entries = struct.unpack(
                    self._number_format, _read_exact(fh, self._number_width, self.path)
                )[0]
                _record_info_size = struct.unpack(
                    self._number_format, _read_exact(fh, self._number_width, self.path)
                )[0]
                _record_blocks_size = struct.unpack(
                    self._number_format, _read_exact(fh, self._number_width, self.path)
                )[0]

                # Skip record block size table to peek at the first record block's 4-byte compression tag
                if num_record_blocks > 0:
                    fh.seek(num_record_blocks * self._number_width * 2, 1)
                    tag = fh.read(4)
                    if tag == b"\x00\x00\x00\x00":
                        compression = "none"
                    elif tag == b"\x02\x00\x00\x00":
                        compression = "zlib"
                    elif tag == b"\x01\x00\x00\x00":
                        compression = "lzo"
                        supported = False
                        note = (
                            "LZO compression detected; convert to zlib or install python-lzo "
                            "before indexing."
                        )
                    else:
                        compression = f"unknown({tag.hex()})"
                        supported = False
                        note = f"Unsupported record block compression tag: {tag.hex()}"
                else:
                    compression = "empty"
        except RuntimeError as exc:
            msg = str(exc)
            if "LZO" in msg:
                compression = "lzo"
            supported = False
            note = msg
        except Exception as exc:
            supported = False
            note = str(exc)

        if supported and self.header.version >= 3.0:
            supported = False
            note = f"MDict v{self.header.version} is not supported (only v1.2 / v2.0)."
        elif supported and (self.header.encrypted & 1):
            supported = False
            note = "DRM/record-encrypted MDict (Encrypted=1) is not supported."

        return MDictProbeInfo(
            path=str(self.path),
            is_mdd=self.is_mdd,
            size_bytes=size_bytes,
            version=self.header.version,
            encoding=self.header.encoding,
            encrypted=self.header.encrypted,
            title=self.header.title,
            num_entries=num_entries,
            compression=compression,
            supported=supported,
            note=note,
            sample_keys=sample_keys,
            extension_counts=dict(
                sorted(ext_counts.items(), key=lambda kv: (-kv[1], kv[0]))
            ),
        )


class MDXReader(_BaseMDictReader):
    """Streaming reader for .mdx dictionary files yielding (headword, raw_html)."""

    def __init__(self, path: str | Path) -> None:
        super().__init__(path, is_mdd=False)

    def iter_entries(self) -> Iterator[tuple[str, str]]:
        for key, raw_payload in self.iter_raw_records():
            html = raw_payload.decode(self._encoding, errors="replace").rstrip("\x00")
            yield key, html


class MDDReader(_BaseMDictReader):
    """Streaming reader for .mdd resource files yielding (resource_path, raw_bytes)."""

    def __init__(self, path: str | Path) -> None:
        super().__init__(path, is_mdd=True)

    def iter_resources(self) -> Iterator[tuple[str, bytes]]:
        yield from self.iter_raw_records()

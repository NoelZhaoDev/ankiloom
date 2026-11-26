"""Copyright-free pure-Python MDict v2.0 (.mdx / .mdd) synthetic fixture writer for tests."""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

from ankiloom.dict_engine.mdict_reader import _ripemd128


def _fast_encrypt(data: bytes, key: bytes) -> bytes:
    out = bytearray(len(data))
    previous = 0x36
    key_len = len(key)
    for i, val in enumerate(data):
        t = val ^ previous ^ (i & 0xFF) ^ key[i % key_len]
        c = ((t >> 4) | (t << 4)) & 0xFF
        out[i] = c
        previous = c
    return bytes(out)


def _compress_block(raw: bytes, *, compress: bool = True) -> bytes:
    checksum = zlib.adler32(raw) & 0xFFFFFFFF
    if compress:
        payload = zlib.compress(raw)
        header = b"\x02\x00\x00\x00"
    else:
        payload = raw
        header = b"\x00\x00\x00\x00"
    return header + struct.pack(">I", checksum) + payload


def _build_mdict_v2(
    items: list[tuple[str, bytes]],
    *,
    is_mdd: bool,
    title: str = "AnkiLoom Synthetic Dict",
    encoding: str = "UTF-8",
    encrypt_key_info: bool = False,
    max_block_entries: int = 4,
    compress: bool = True,
) -> bytes:
    enc = "utf-16-le" if is_mdd else encoding.lower()
    char_width = 2 if enc.startswith("utf-16") else 1
    null_term = b"\x00\x00" if char_width == 2 else b"\x00"

    # Sort deterministically by lowercased key (standard MDict ordering)
    sorted_items = sorted(items, key=lambda kv: kv[0].lower())

    # 1. Build Header
    encrypted_attr = "2" if encrypt_key_info else "0"
    enc_attr = "" if is_mdd else f' Encoding="{encoding}"'
    header_xml = (
        f'<Dictionary GeneratedByEngineVersion="2.0" Encrypted="{encrypted_attr}"'
        f'{enc_attr} Format="Html" Title="{title}" Description="Synthetic test fixture"/>\r\n\x00'
    )
    header_bytes = header_xml.encode("utf-16-le")
    header_adler = zlib.adler32(header_bytes) & 0xFFFFFFFF
    out = bytearray()
    out.extend(struct.pack(">I", len(header_bytes)))
    out.extend(header_bytes)
    out.extend(struct.pack("<I", header_adler))

    # 2. Build Record Blocks first so we know exact uncompressed record offsets
    record_blocks_comp: list[bytes] = []
    record_block_meta: list[tuple[int, int]] = []
    key_record_offsets: list[tuple[int, str]] = []

    current_uncomp_offset = 0
    for start in range(0, len(sorted_items), max_block_entries):
        chunk = sorted_items[start : start + max_block_entries]
        rec_buf = bytearray()
        for key_str, payload in chunk:
            key_record_offsets.append((current_uncomp_offset + len(rec_buf), key_str))
            if is_mdd:
                rec_buf.extend(payload)
            else:
                rec_buf.extend(payload)
                rec_buf.extend(null_term)
        raw_rec_block = bytes(rec_buf)
        comp_rec_block = _compress_block(raw_rec_block, compress=compress)
        record_blocks_comp.append(comp_rec_block)
        record_block_meta.append((len(comp_rec_block), len(raw_rec_block)))
        current_uncomp_offset += len(raw_rec_block)

    # 3. Build Key Blocks & Key Block Info
    key_blocks_comp: list[bytes] = []
    key_info_buf = bytearray()

    for start in range(0, len(key_record_offsets), max_block_entries):
        chunk = key_record_offsets[start : start + max_block_entries]
        kb_raw = bytearray()
        for rec_off, key_str in chunk:
            kb_raw.extend(struct.pack(">Q", rec_off))
            kb_raw.extend(key_str.encode(enc))
            kb_raw.extend(null_term)
        kb_raw_bytes = bytes(kb_raw)
        kb_comp = _compress_block(kb_raw_bytes, compress=compress)
        key_blocks_comp.append(kb_comp)

        first_key_bytes = chunk[0][1].encode(enc)
        last_key_bytes = chunk[-1][1].encode(enc)
        first_size = len(first_key_bytes) // char_width
        last_size = len(last_key_bytes) // char_width

        key_info_buf.extend(struct.pack(">Q", len(chunk)))
        key_info_buf.extend(struct.pack(">H", first_size))
        key_info_buf.extend(first_key_bytes + null_term)
        key_info_buf.extend(struct.pack(">H", last_size))
        key_info_buf.extend(last_key_bytes + null_term)
        key_info_buf.extend(struct.pack(">Q", len(kb_comp)))
        key_info_buf.extend(struct.pack(">Q", len(kb_raw_bytes)))

    key_info_decomp = bytes(key_info_buf)
    key_info_comp = _compress_block(key_info_decomp, compress=compress)
    if encrypt_key_info:
        enc_key = _ripemd128(key_info_comp[4:8] + b"\x95\x36\x00\x00")
        key_info_comp = key_info_comp[:8] + _fast_encrypt(key_info_comp[8:], enc_key)

    all_key_blocks = b"".join(key_blocks_comp)
    key_header = struct.pack(
        ">5Q",
        len(key_blocks_comp),
        len(sorted_items),
        len(key_info_decomp),
        len(key_info_comp),
        len(all_key_blocks),
    )
    key_header_checksum = zlib.adler32(key_header) & 0xFFFFFFFF

    out.extend(key_header)
    out.extend(struct.pack(">I", key_header_checksum))
    out.extend(key_info_comp)
    out.extend(all_key_blocks)

    # 4. Append Record Section
    rec_info_buf = bytearray()
    for comp_sz, decomp_sz in record_block_meta:
        rec_info_buf.extend(struct.pack(">2Q", comp_sz, decomp_sz))
    all_rec_blocks = b"".join(record_blocks_comp)

    out.extend(
        struct.pack(
            ">4Q",
            len(record_blocks_comp),
            len(sorted_items),
            len(rec_info_buf),
            len(all_rec_blocks),
        )
    )
    out.extend(rec_info_buf)
    out.extend(all_rec_blocks)
    return bytes(out)


def write_synthetic_mdx(
    out_path: str | Path,
    entries: list[tuple[str, str]],
    *,
    title: str = "Synthetic Test MDX",
    encrypt_key_info: bool = False,
    max_block_entries: int = 3,
) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    encoded_items = [(k, html.encode("utf-8")) for k, html in entries]
    data = _build_mdict_v2(
        encoded_items,
        is_mdd=False,
        title=title,
        encoding="UTF-8",
        encrypt_key_info=encrypt_key_info,
        max_block_entries=max_block_entries,
    )
    path.write_bytes(data)
    return path


def write_synthetic_mdd(
    out_path: str | Path,
    resources: list[tuple[str, bytes]],
    *,
    title: str = "Synthetic Test MDD",
    encrypt_key_info: bool = False,
    max_block_entries: int = 3,
) -> Path:
    path = Path(out_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = _build_mdict_v2(
        resources,
        is_mdd=True,
        title=title,
        encrypt_key_info=encrypt_key_info,
        max_block_entries=max_block_entries,
    )
    path.write_bytes(data)
    return path

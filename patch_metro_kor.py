#!/usr/bin/env python3
"""
Metro 2033 Redux (Next-Gen Update) Korean Patch Builder & Auto-Patcher (v2)
Zero third-party dependencies (Python 3.10+ standard library only).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import sys
import unicodedata
import zipfile
import zlib
from pathlib import Path

KOR_PKG_NAME = "content2033_KOR_NG.vfs0"
BACKUP_VFX_NAME = "content.vfx.vanilla.bak"
FONTS_CHUNK_CRC = 0xFA8EEA67
FONTS_INNER_CRC = 0xC96EAEB6  # little-endian bytes: 00 b6 ae 6e c9 ...

FONT_NAMES_6 = [
    "font_arial",
    "font_font_regular_us",
    "font_metro_2034_font_2_us",
    "font_metro_for_map_us",
    "font_metro_for_menu_main_strings_us",
    "font_metro_for_menu_us",
]


def default_game_candidates() -> list[Path]:
    home = Path.home()
    return [
        home / ".local/share/Steam/steamapps/common/Metro 2033 Redux",
        home / ".steam/root/steamapps/common/Metro 2033 Redux",
        Path("C:/Program Files (x86)/Steam/steamapps/common/Metro 2033 Redux"),
        Path("D:/SteamLibrary/steamapps/common/Metro 2033 Redux"),
    ]


def find_game_dir(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit).expanduser().resolve()
        if not (p / "content.vfx").is_file():
            raise FileNotFoundError(f"content.vfx not found in: {p}")
        return p
    for cand in default_game_candidates():
        if (cand / "content.vfx").is_file():
            return cand
    raise FileNotFoundError("Metro 2033 Redux installation not found. Pass --game-dir <path>.")


# ── 4A Engine Streaming LZ4 Decompressor ─────────────────────────────────────

def decompress_4a_entry(raw_comp: bytes, size_u: int) -> bytes:
    if len(raw_comp) == size_u:
        return raw_comp
    out = bytearray(size_u)
    op = 0
    pos = 0
    n = len(raw_comp)
    while pos < n:
        bc, bu = struct.unpack_from("<II", raw_comp, pos)
        blk_end = pos + bc
        ip = pos + 8
        if bc - 8 == bu:
            out[op:op + bu] = raw_comp[ip:blk_end]
            op += bu
        else:
            target_op = op + bu
            while ip < blk_end:
                token = raw_comp[ip]
                ip += 1
                lit_len = token >> 4
                if lit_len == 15:
                    while True:
                        s = raw_comp[ip]
                        ip += 1
                        lit_len += s
                        if s != 255:
                            break
                if lit_len:
                    out[op:op + lit_len] = raw_comp[ip:ip + lit_len]
                    ip += lit_len
                    op += lit_len
                if ip >= blk_end or op >= target_op:
                    break
                offset = raw_comp[ip] | (raw_comp[ip + 1] << 8)
                ip += 2
                match_len = (token & 0x0F) + 4
                if match_len == 19:
                    while True:
                        s = raw_comp[ip]
                        ip += 1
                        match_len += s
                        if s != 255:
                            break
                match_pos = op - offset
                if offset >= match_len:
                    out[op:op + match_len] = out[match_pos:match_pos + match_len]
                    op += match_len
                else:
                    for _ in range(match_len):
                        out[op] = out[match_pos]
                        op += 1
                        match_pos += 1
            if op != target_op:
                raise RuntimeError(f"LZ4 block decompress mismatch: {op} != {target_op}")
        pos = blk_end
    if op != size_u:
        raise RuntimeError(f"4A entry decompress mismatch: {op} != {size_u}")
    return bytes(out)


# ── 4A Engine VFX Parser & Writer ────────────────────────────────────────────

def read_cstring(buf: bytes, pos: int) -> tuple[str, int]:
    end = buf.index(b"\x00", pos)
    return buf[pos:end].decode("utf-8", "replace"), end + 1


def write_cstring(s: str) -> bytes:
    return s.encode("utf-8") + b"\x00"


def decode_xor_name(buf: bytes, pos: int) -> tuple[str, int, int]:
    length, key = struct.unpack_from("<BB", buf, pos)
    pos += 2
    raw = buf[pos:pos + length]
    pos += length
    chars = bytes(b ^ key for b in raw[:-1])
    return chars.decode("utf-8", "replace"), key, pos


def vfx_name_key(name: str) -> int:
    raw_chars = name.encode("utf-8")
    return (zlib.crc32(raw_chars) & 0xFF) if raw_chars else 0


def encode_xor_name(name: str, key: int | None = None) -> bytes:
    raw_chars = name.encode("utf-8")
    if not raw_chars:
        return struct.pack("<BBB", 1, 0, 0)
    if key is None:
        key = vfx_name_key(name)
    xored = bytes(b ^ key for b in raw_chars) + b"\x00"
    return struct.pack("<BB", len(xored), key) + xored


class VfxIndex:
    def __init__(self, raw: bytes):
        self.ver, self.comp = struct.unpack_from("<II", raw, 0)
        self.guid = raw[8:24]
        num_pkgs, num_entries, self.num_dups = struct.unpack_from("<III", raw, 24)
        pos = 36
        self.packages: list[dict] = []
        for _ in range(num_pkgs):
            name, pos = read_cstring(raw, pos)
            nl = struct.unpack_from("<I", raw, pos)[0]
            pos += 4
            levels = []
            for _ in range(nl):
                lv, pos = read_cstring(raw, pos)
                levels.append(lv)
            chunk = struct.unpack_from("<I", raw, pos)[0]
            pos += 4
            self.packages.append({"name": name, "levels": levels, "chunk": chunk})

        self.entries: list[dict] = []
        for _ in range(num_entries):
            flags = struct.unpack_from("<H", raw, pos)[0]
            pos += 2
            if flags & 8:
                ns, fi = struct.unpack_from("<HI", raw, pos)
                pos += 6
                nm, xk, pos = decode_xor_name(raw, pos)
                self.entries.append({
                    "is_dir": True, "flags": flags,
                    "num_sub": ns, "first_idx": fi,
                    "name": nm, "xor_key": xk,
                })
            else:
                pk, off, su, sc = struct.unpack_from("<HIII", raw, pos)
                pos += 14
                nm, xk, pos = decode_xor_name(raw, pos)
                self.entries.append({
                    "is_dir": False, "flags": flags,
                    "pkg": pk, "off": off, "su": su, "sc": sc,
                    "name": nm, "xor_key": xk,
                })

        self.duplicates: list[list[int]] = []
        for _ in range(self.num_dups):
            flags, pk, off, su, sc, target_idx = struct.unpack_from("<HHIIII", raw, pos)
            pos += 20
            self.duplicates.append([flags, pk, off, su, sc, target_idx])

        self.footer_tail = raw[pos:]

    def build_paths(self) -> dict[str, int]:
        path_to_idx: dict[str, int] = {}

        def walk(idx: int, prefix: str):
            e = self.entries[idx]
            cur = f"{prefix}/{e['name']}" if prefix and e["name"] else (e["name"] or prefix)
            if cur:
                path_to_idx[cur] = idx
            if e["is_dir"]:
                for child in range(e["first_idx"], e["first_idx"] + e["num_sub"]):
                    if child < len(self.entries) and child != idx:
                        walk(child, cur)

        if self.entries:
            walk(0, "")
        return path_to_idx

    def serialize(self) -> bytes:
        out = bytearray()
        out.extend(struct.pack("<II", self.ver, self.comp))
        out.extend(self.guid)
        out.extend(struct.pack("<III", len(self.packages), len(self.entries), len(self.duplicates)))

        for p in self.packages:
            out.extend(write_cstring(p["name"]))
            out.extend(struct.pack("<I", len(p["levels"])))
            for lv in p["levels"]:
                out.extend(write_cstring(lv))
            out.extend(struct.pack("<I", p["chunk"]))

        for e in self.entries:
            out.extend(struct.pack("<H", e["flags"]))
            if e["is_dir"]:
                out.extend(struct.pack("<HI", e["num_sub"], e["first_idx"]))
            else:
                out.extend(struct.pack("<HIII", e["pkg"], e["off"], e["su"], e["sc"]))
            out.extend(encode_xor_name(e["name"], e["xor_key"]))

        for d in self.duplicates:
            out.extend(struct.pack("<HHIIII", *d))

        out.extend(self.footer_tail)
        return bytes(out)

    def read_entry_from_game(self, game_dir: Path, entry_idx: int) -> bytes:
        e = self.entries[entry_idx]
        pkg_name = self.packages[e["pkg"]]["name"]
        with open(game_dir / pkg_name, "rb") as f:
            f.seek(e["off"])
            comp_bytes = f.read(e["sc"])
        return decompress_4a_entry(comp_bytes, e["su"])


# ── config.bin & stable_us.lng Builders ──────────────────────────────────────

def patch_config_bin(van_cfg: bytes, kor_font_blocks_raw: bytes) -> bytes:
    # Unpack saved Korean font blocks (indices 1, 2, 3, 4, 6, 10, 11)
    kcnt = struct.unpack_from("<I", kor_font_blocks_raw, 0)[0]
    kpos = 4
    kor_blocks: dict[int, bytes] = {}
    for _ in range(kcnt):
        slot_idx, blen = struct.unpack_from("<II", kor_font_blocks_raw, kpos)
        kpos += 8
        kor_blocks[slot_idx] = kor_font_blocks_raw[kpos:kpos + blen]
        kpos += blen

    out = bytearray()
    pos = 0
    replaced = False
    while pos + 8 <= len(van_cfg):
        cid, csz = struct.unpack_from("<II", van_cfg, pos)
        payload = van_cfg[pos + 8:pos + 8 + csz]
        pos += 8 + csz
        if cid == FONTS_CHUNK_CRC:
            # 22-byte CConfig subchunk header:
            # uint8 tag_outer(4), uint32 sub_id(1), uint32 sub_sz(8 + inner_sz),
            # uint32 inner_crc(0xC96EAEB6), uint32 inner_sz(5 + len(blocks)),
            # uint8 tag_inner(4), uint32 font_cnt(14)
            tag_outer, sub_id, _old_sub_sz, inner_crc, _old_inner_sz, tag_inner, font_cnt = struct.unpack_from(
                "<BIIIIBI", payload, 0
            )
            assert tag_outer == 4 and sub_id == 1, f"Unexpected fonts_us header: {(tag_outer, sub_id)}"
            fpos = 22
            new_blocks = bytearray()
            for slot_idx in range(font_cnt):
                fi, bsz = struct.unpack_from("<II", payload, fpos)
                orig_blk = payload[fpos + 8:fpos + 8 + bsz]
                fpos += 8 + bsz
                chosen = kor_blocks.get(slot_idx, orig_blk)
                new_blocks.extend(struct.pack("<II", fi, len(chosen)))
                new_blocks.extend(chosen)
            tail_str_pool = payload[fpos:]
            new_inner_sz = 5 + len(new_blocks)
            new_sub_sz = 8 + new_inner_sz
            new_payload = (
                struct.pack(
                    "<BIIIIBI",
                    tag_outer, sub_id, new_sub_sz, inner_crc, new_inner_sz, tag_inner, font_cnt,
                )
                + bytes(new_blocks)
                + tail_str_pool
            )
            out.extend(struct.pack("<II", cid, len(new_payload)))
            out.extend(new_payload)
            replaced = True
        else:
            out.extend(struct.pack("<II", cid, csz))
            out.extend(payload)

    if not replaced:
        raise RuntimeError("FONTS_CHUNK_CRC (0xfa8eea67) not found in vanilla config.bin")
    return bytes(out)


def parse_lng(raw: bytes) -> tuple[bytes, list[tuple[str, str]]]:
    pos = 0
    chunks: dict[int, bytes] = {}
    while pos + 8 <= len(raw):
        cid, csz = struct.unpack_from("<II", raw, pos)
        chunks[cid] = raw[pos + 8:pos + 8 + csz]
        pos += 8 + csz
    cmap = [struct.unpack_from("<H", chunks[1], i)[0] for i in range(0, len(chunks[1]), 2)]
    body = chunks[2]
    bpos = 0
    items: list[tuple[str, str]] = []
    while bpos < len(body):
        ek = body.index(b"\x00", bpos)
        k = body[bpos:ek].decode("latin1")
        bpos = ek + 1
        chars = []
        while bpos < len(body):
            b0 = body[bpos]
            bpos += 1
            if b0 == 0:
                break
            if b0 >= 0xE0:
                b1 = body[bpos]
                bpos += 1
                idx = (b0 - 0xE0) * 255 + (b1 - 1) + 0xE0
            else:
                idx = b0
            chars.append(chr(cmap[idx]))
        items.append((k, "".join(chars)))
    return chunks[0], items


def sanitize_for_cmap(text: str, char_to_idx: dict[str, int]) -> str:
    rep = {
        "‘": "'", "’": "'", "‚": ",", "“": '"', "”": '"', "„": '"',
        "–": "-", "—": "-", "…": "...", "\u00a0": " ",
        "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "ß": "ss", "æ": "ae", "Æ": "AE",
    }
    out = []
    for ch in text:
        if ch in char_to_idx:
            out.append(ch)
        elif ch in rep and all(c in char_to_idx for c in rep[ch]):
            out.append(rep[ch])
        else:
            norm = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c))
            if norm and all(c in char_to_idx for c in norm):
                out.append(norm)
            elif "?" in char_to_idx:
                out.append("?")
    return "".join(out)


def build_korean_lng(van_lng: bytes, cmap_bytes: bytes, ko_dict: dict[str, str]) -> bytes:
    chunk0, van_items = parse_lng(van_lng)
    cmap = [struct.unpack_from("<H", cmap_bytes, i)[0] for i in range(0, len(cmap_bytes), 2)]
    char_to_idx = {chr(code): i for i, code in enumerate(cmap)}
    if 0 in char_to_idx.values():
        # Index 0 is null terminator in Chunk 2, never emit byte 0 inside a string
        for k_ch, idx_val in list(char_to_idx.items()):
            if idx_val == 0:
                del char_to_idx[k_ch]

    body = bytearray()
    applied_ko = 0
    for key, van_val in van_items:
        if key in ko_dict:
            text = ko_dict[key]
            applied_ko += 1
        else:
            text = van_val
        clean = sanitize_for_cmap(text, char_to_idx)
        body.extend(key.encode("latin1") + b"\x00")
        for ch in clean:
            idx = char_to_idx[ch]
            if idx < 0xE0:
                body.append(idx)
            else:
                rem = idx - 0xE0
                b0 = 0xE0 + (rem // 255)
                b1 = 1 + (rem % 255)
                body.append(b0)
                body.append(b1)
        body.append(0)

    out = bytearray()
    out.extend(struct.pack("<II", 0, len(chunk0)) + chunk0)
    out.extend(struct.pack("<II", 1, len(cmap_bytes)) + cmap_bytes)
    out.extend(struct.pack("<II", 2, len(body)) + bytes(body))
    return bytes(out)


# ── Main Patch / Restore Logic ───────────────────────────────────────────────

def apply_patch(game_dir: Path, assets_dir: Path, export_zip: Path | None = None) -> dict:
    vfx_path = game_dir / "content.vfx"
    bak_path = game_dir / BACKUP_VFX_NAME

    # Ensure clean vanilla content.vfx backup
    if bak_path.is_file():
        van_vfx_bytes = bak_path.read_bytes()
    else:
        cur_bytes = vfx_path.read_bytes()
        if KOR_PKG_NAME.encode("utf-8") in cur_bytes or b"content2033_KOR.vfs0" in cur_bytes:
            raise RuntimeError(
                "content.vfx is already patched and no vanilla backup exists. "
                "Verify integrity of game files in Steam first."
            )
        shutil.copy2(vfx_path, bak_path)
        van_vfx_bytes = cur_bytes

    vfx = VfxIndex(van_vfx_bytes)
    path_map = vfx.build_paths()

    # 1. Extract & patch config.bin
    van_cfg = vfx.read_entry_from_game(game_dir, path_map["content/config.bin"])
    kor_cfg = patch_config_bin(van_cfg, (assets_dir / "korean_font_blocks.bin").read_bytes())

    # 2. Extract & patch stable_us.lng
    van_lng = vfx.read_entry_from_game(game_dir, path_map["content/localization/stable_us.lng"])
    cmap_bytes = (assets_dir / "cmap_2462.bin").read_bytes()
    ko_dict = json.loads((assets_dir / "translations_2033_ko.json").read_text(encoding="utf-8"))
    kor_lng = build_korean_lng(van_lng, cmap_bytes, ko_dict)

    # 3. Extract & patch all 6 font_*.bin headers to 1024x1024 + load 6 *.1024 textures
    patched_assets: list[tuple[str, bytes]] = [
        ("content/config.bin", kor_cfg),
        ("content/localization/stable_us.lng", kor_lng),
    ]
    for fname in FONT_NAMES_6:
        tex_rel = f"content/textures/font/{fname}.1024"
        bin_rel = f"content/textures/font/{fname}.bin"
        tex_bytes = (assets_dir / "fonts" / f"{fname}.1024").read_bytes()
        hdr = bytearray(vfx.read_entry_from_game(game_dir, path_map[bin_rel]))
        if len(hdr) != 44:
            raise RuntimeError(f"Unexpected font header size for {bin_rel}: {len(hdr)}")
        struct.pack_into("<II", hdr, 6, 1024, 1024)
        patched_assets.append((tex_rel, tex_bytes))
        patched_assets.append((bin_rel, bytes(hdr)))

    # 4. Pack content2033_KOR_NG.vfs0 (8-byte Next-Gen header + payloads + 24-byte GUID trailer)
    payload_buf = bytearray()
    asset_offsets: dict[str, tuple[int, int]] = {}
    for rel_path, data in patched_assets:
        off = 8 + len(payload_buf)
        payload_buf.extend(data)
        asset_offsets[rel_path] = (off, len(data))

    vfs0_out = bytearray()
    vfs0_out.extend(struct.pack("<II", 0, len(payload_buf)))
    vfs0_out.extend(payload_buf)
    vfs0_out.extend(struct.pack("<II", 3, len(vfx.guid)))
    vfs0_out.extend(vfx.guid)
    vfs0_bytes = bytes(vfs0_out)

    # 5. Update VfxIndex: add package + redirect/insert file entries in content/textures/font
    kor_pkg_idx = len(vfx.packages)
    base_levels = list(vfx.packages[0]["levels"]) if vfx.packages else ["2033\\000", "2033\\l00_intro"]
    vfx.packages.append({
        "name": KOR_PKG_NAME,
        "levels": base_levels,
        "chunk": len(vfs0_bytes),
    })

    font_dir_idx = path_map["content/textures/font"]
    font_dir = vfx.entries[font_dir_idx]
    insert_pos = font_dir["first_idx"] + font_dir["num_sub"]

    new_font_entries = []
    for rel_path, (off, sz) in asset_offsets.items():
        if rel_path in path_map:
            e = vfx.entries[path_map[rel_path]]
            e["flags"] = 0
            e["pkg"] = kor_pkg_idx
            e["off"] = off
            e["su"] = sz
            e["sc"] = sz
        else:
            fname_only = Path(rel_path).name
            new_font_entries.append({
                "is_dir": False,
                "flags": 0,
                "pkg": kor_pkg_idx,
                "off": off,
                "su": sz,
                "sc": sz,
                "name": fname_only,
                "xor_key": vfx_name_key(fname_only),
            })

    if new_font_entries:
        added = len(new_font_entries)
        for idx, e in enumerate(vfx.entries):
            if e["is_dir"] and idx != font_dir_idx and e["first_idx"] >= insert_pos:
                e["first_idx"] += added
        font_dir["num_sub"] += added
        vfx.entries[insert_pos:insert_pos] = new_font_entries
        for d in vfx.duplicates:
            if d[5] >= insert_pos:
                d[5] += added

    new_vfx_bytes = vfx.serialize()

    # Write atomically to game_dir
    (game_dir / KOR_PKG_NAME).write_bytes(vfs0_bytes)
    vfx_path.write_bytes(new_vfx_bytes)

    if export_zip:
        export_zip.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(export_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
            zf.writestr("content.vfx", new_vfx_bytes)
            zf.writestr(KOR_PKG_NAME, vfs0_bytes)

    return {
        "status": "applied",
        "game_dir": str(game_dir),
        "vfx_guid": vfx.guid.hex(),
        "kor_pkg_name": KOR_PKG_NAME,
        "kor_pkg_size": len(vfs0_bytes),
        "new_vfx_size": len(new_vfx_bytes),
        "patched_asset_count": len(patched_assets),
        "inserted_font_entries": len(new_font_entries),
        "exported_zip": str(export_zip) if export_zip else None,
    }


def restore_vanilla(game_dir: Path) -> dict:
    vfx_path = game_dir / "content.vfx"
    bak_path = game_dir / BACKUP_VFX_NAME
    kor_vfs = game_dir / KOR_PKG_NAME
    if not bak_path.is_file():
        return {"status": "nothing_to_restore", "game_dir": str(game_dir)}
    shutil.copy2(bak_path, vfx_path)
    if kor_vfs.is_file():
        kor_vfs.unlink()
    return {"status": "restored", "game_dir": str(game_dir)}


def main():
    parser = argparse.ArgumentParser(description="Metro 2033 Redux Next-Gen Korean Patcher (v2)")
    parser.add_argument("--game-dir", help="Path to Metro 2033 Redux folder")
    parser.add_argument("--restore", action="store_true", help="Restore vanilla files from backup")
    parser.add_argument("--status", action="store_true", help="Check current patch status")
    parser.add_argument("--export-zip", help="Optional path to export prebuilt release .zip")
    args = parser.parse_args()

    game_dir = find_game_dir(args.game_dir)
    assets_dir = Path(__file__).resolve().parent / "assets"

    if args.status:
        vfx_bytes = (game_dir / "content.vfx").read_bytes()
        patched = KOR_PKG_NAME.encode("utf-8") in vfx_bytes
        print(json.dumps({
            "game_dir": str(game_dir),
            "patched": patched,
            "vanilla_backup_exists": (game_dir / BACKUP_VFX_NAME).is_file(),
            "kor_vfs_exists": (game_dir / KOR_PKG_NAME).is_file(),
        }, indent=2, ensure_ascii=False))
        return

    if args.restore:
        res = restore_vanilla(game_dir)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return

    exp = Path(args.export_zip).expanduser().resolve() if args.export_zip else None
    res = apply_patch(game_dir, assets_dir, export_zip=exp)
    print(json.dumps(res, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

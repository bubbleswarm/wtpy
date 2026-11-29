"""Minimal read-only ELF64 inspector for the Docker runtime review.

We cannot run .so files (or ldd) on the Windows review host, so this module parses
the ELF headers directly to answer two questions the container self-check depends on:

* is every shipped native library a 64-bit little-endian x86-64 ELF object (the
  only thing the Linux image can dlopen), and
* which DT_NEEDED sonames does it declare, so the ldd "not found" allow-list in
  deploy/docker/verify_runtime.py can be validated offline.

Only static bytes are read; nothing is executed, dlopened or written.
"""

from __future__ import annotations

import struct
from pathlib import Path

ELFMAG = b"\x7fELF"
ELFCLASS64 = 2
ELFDATA2LSB = 1
EM_X86_64 = 62
ET_DYN = 3
PT_LOAD = 1
PT_DYNAMIC = 2
DT_NULL = 0
DT_NEEDED = 1
DT_STRTAB = 5
DT_STRTAB_SIZE = 10
DT_SONAME = 14
DT_RPATH = 15
DT_RUNPATH = 29


class ElfError(ValueError):
    """Raised when the file is not a parseable 64-bit little-endian ELF object."""


def parse_elf(path):
    """Return the static ELF facts used by the review tests."""
    blob = Path(path).read_bytes()
    if len(blob) < 64 or blob[:4] != ELFMAG:
        raise ElfError("%s: not an ELF file" % path)
    if blob[4] != ELFCLASS64 or blob[5] != ELFDATA2LSB:
        raise ElfError("%s: not a 64-bit little-endian ELF" % path)

    (e_type, e_machine, _e_version, _e_entry, e_phoff, _e_shoff, _eflags,
     _ehsize, e_phentsize, e_phnum, _shentsize, _shnum, _shstrndx) = struct.unpack_from(
        "<HHIQQQIHHHHHH", blob, 16
    )

    loads = []
    dynamic = None
    for index in range(e_phnum):
        base = e_phoff + index * e_phentsize
        p_type, _p_flags, p_offset, p_vaddr, _p_paddr, p_filesz, _p_memsz, _p_align = (
            struct.unpack_from("<IIQQQQQQ", blob, base)
        )
        if p_type == PT_LOAD:
            loads.append((p_vaddr, p_offset, p_filesz))
        elif p_type == PT_DYNAMIC:
            dynamic = (p_offset, p_filesz)
    if dynamic is None:
        raise ElfError("%s: no PT_DYNAMIC segment (not dynamically linked)" % path)

    def vaddr_to_offset(vaddr):
        for p_vaddr, p_offset, p_filesz in loads:
            if p_vaddr <= vaddr < p_vaddr + p_filesz:
                return p_offset + (vaddr - p_vaddr)
        raise ElfError("%s: virtual address 0x%x is not file-backed" % (path, vaddr))

    needed_offsets = []
    entries = {}
    dyn_offset, dyn_size = dynamic
    for offset in range(dyn_offset, dyn_offset + dyn_size, 16):
        tag, value = struct.unpack_from("<qQ", blob, offset)
        if tag == DT_NULL:
            break
        if tag == DT_NEEDED:
            needed_offsets.append(value)
        elif tag in (DT_STRTAB, DT_STRTAB_SIZE, DT_SONAME, DT_RPATH, DT_RUNPATH):
            entries.setdefault(tag, []).append(value)

    if DT_STRTAB not in entries:
        raise ElfError("%s: dynamic segment declares no DT_STRTAB" % path)
    strtab_offset = vaddr_to_offset(entries[DT_STRTAB][0])

    def dynamic_string(offset):
        start = strtab_offset + offset
        if start >= len(blob):
            raise ElfError("%s: dynamic string offset %d beyond EOF" % (path, offset))
        end = blob.find(b"\x00", start)
        if end < 0:
            raise ElfError("%s: unterminated dynamic string" % path)
        return blob[start:end].decode("utf-8", "replace")

    return {
        "path": str(path),
        "elf_class": blob[4],
        "e_type": e_type,
        "e_machine": e_machine,
        "needed": [dynamic_string(offset) for offset in needed_offsets],
        "soname": [dynamic_string(entries[DT_SONAME][0])] if DT_SONAME in entries else [],
        "rpath": [dynamic_string(value) for value in entries.get(DT_RPATH, [])],
        "runpath": [dynamic_string(value) for value in entries.get(DT_RUNPATH, [])],
    }



def dynamic_symbols(path):
    """Undefined and defined dynamic symbol names (section-header based)."""
    blob = Path(path).read_bytes()
    if len(blob) < 64 or blob[:4] != ELFMAG or blob[4] != ELFCLASS64 or blob[5] != ELFDATA2LSB:
        raise ElfError("%s: not a 64-bit little-endian ELF" % path)
    e_shoff = struct.unpack_from("<Q", blob, 40)[0]
    e_shentsize, e_shnum = struct.unpack_from("<HH", blob, 58)
    if e_shoff == 0 or e_shnum == 0:
        raise ElfError("%s: no section headers (stripped section table)" % path)

    sections = []
    for index in range(e_shnum):
        base = e_shoff + index * e_shentsize
        sh_name, sh_type, _sh_flags, _sh_addr, sh_offset, sh_size, sh_link, _sh_info, _sh_addralign, sh_entsize = (
            struct.unpack_from("<IIQQQQIIQQ", blob, base)
        )
        sections.append(
            {
                "index": index,
                "type": sh_type,
                "offset": sh_offset,
                "size": sh_size,
                "link": sh_link,
                "entsize": sh_entsize or 24,
            }
        )

    for section in sections:
        if section["type"] != 11:  # SHT_DYNSYM
            continue
        strings = sections[section["link"]]
        names = []
        for offset in range(section["offset"], section["offset"] + section["size"], section["entsize"]):
            st_name = struct.unpack_from("<I", blob, offset)[0]
            if not st_name:
                continue
            start = strings["offset"] + st_name
            end = blob.find(b"\x00", start)
            if end < 0:
                raise ElfError("%s: unterminated dynamic symbol name" % path)
            names.append(blob[start:end].decode("utf-8", "replace"))
        return names
    raise ElfError("%s: no SHT_DYNSYM section" % path)

def main(argv=None):
    import json
    import sys

    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        print("usage: elf_needed.py <file.so> [...]", file=sys.stderr)
        return 2
    report = {}
    failures = 0
    for candidate in args:
        try:
            report[str(candidate)] = parse_elf(candidate)
        except ElfError as error:
            failures += 1
            report[str(candidate)] = {"error": str(error)}
    print(json.dumps(report, indent=2, sort_keys=True))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())

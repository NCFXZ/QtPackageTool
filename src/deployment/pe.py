# Qt Package Tool - A PyQt6-based application
# Copyright (c) 2025 NCFXZ
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Read Windows PE architecture and load-time imports without Qt dependencies."""

import mmap
import struct
from dataclasses import dataclass
from pathlib import Path


MAX_SECTIONS = 96  # IMAGE_FILE_HEADER: the Windows loader accepts at most 96.


def _pe_imports(image: mmap.mmap) -> tuple[int, list[str]]:
    if image[:2] != b"MZ":
        raise ValueError("Missing DOS header")
    pe, = struct.unpack_from("<I", image, 0x3C)
    if image[pe:pe + 4] != b"PE\0\0":
        raise ValueError("Missing PE signature")
    machine, section_count, _, _, _, optional_size, _ = struct.unpack_from("<HHIIIHH", image, pe + 4)
    if section_count > MAX_SECTIONS:
        raise ValueError("Invalid PE section count")
    optional = pe + 24
    magic, = struct.unpack_from("<H", image, optional)
    directories = {0x10B: 96, 0x20B: 112}.get(magic)
    if directories is None or optional_size < directories:
        raise ValueError("Invalid PE optional header")
    directory_count, = struct.unpack_from("<I", image, optional + directories - 4)
    if directory_count < 2:
        return machine, []
    if optional_size < directories + 16:
        raise ValueError("Truncated PE import directory")
    import_rva, import_size = struct.unpack_from("<II", image, optional + directories + 8)
    if import_rva == 0:
        return machine, []

    section_table = optional + optional_size
    sections = [
        struct.unpack_from("<III", image, section_table + number * 40 + 12)
        for number in range(section_count)
    ]

    def file_range(rva: int) -> tuple[int, int]:
        for address, size, offset in sections:
            if address <= rva < address + size and offset + size <= len(image):
                return offset + rva - address, offset + size
        raise ValueError("Import data reference outside the PE sections")

    start, section_end = file_range(import_rva)
    end = min(section_end, start + import_size) if import_size else section_end
    imports = []
    for descriptor in range(start, end - 19, 20):
        fields = struct.unpack_from("<5I", image, descriptor)
        if not any(fields):
            return machine, imports
        offset, end_of_name = file_range(fields[3])
        terminator = image.find(b"\0", offset, end_of_name)
        if terminator <= offset:
            raise ValueError("Invalid imported library name")
        imports.append(image[offset:terminator].decode("mbcs"))
    if import_size and imports and (end - start) == len(imports) * 20:
        return machine, imports
    raise ValueError("Unterminated PE import directory")


def read_pe_imports(binary: Path) -> tuple[int, list[str]]:
    try:
        with binary.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as image:
            return _pe_imports(image)
    except (ValueError, struct.error) as exc:
        raise ValueError(f"Could not read PE imports from {binary.name}: {exc}") from exc


@dataclass(frozen=True)
class PEDependencies:
    """Ordinary imports are required at startup; delay imports may be optional."""

    machine: int
    imports: tuple[str, ...]
    delay_imports: tuple[str, ...]


def _delay_imports(image: mmap.mmap) -> list[str]:
    pe, = struct.unpack_from("<I", image, 0x3C)
    section_count, = struct.unpack_from("<H", image, pe + 6)
    if section_count > MAX_SECTIONS:
        raise ValueError("Invalid PE section count")
    optional = pe + 24
    optional_size, = struct.unpack_from("<H", image, pe + 20)
    magic, = struct.unpack_from("<H", image, optional)
    directories = {0x10B: 96, 0x20B: 112}.get(magic)
    if directories is None or optional_size < directories:
        raise ValueError("Invalid PE optional header")
    directory_count, = struct.unpack_from("<I", image, optional + directories - 4)
    if directory_count <= 13:
        return []
    if optional_size < directories + 14 * 8:
        raise ValueError("Truncated PE delay import directory")
    delay_rva, delay_size = struct.unpack_from("<II", image, optional + directories + 13 * 8)
    if not delay_rva:
        return []
    section_table = optional + optional_size
    sections = [struct.unpack_from("<III", image, section_table + number * 40 + 12)
                for number in range(section_count)]

    def file_range(rva: int) -> tuple[int, int]:
        for address, size, offset in sections:
            if address <= rva < address + size and offset + size <= len(image):
                return offset + rva - address, offset + size
        raise ValueError("Delay import reference outside the PE sections")

    image_base, = struct.unpack_from("<I" if magic == 0x10B else "<Q", image,
                                    optional + (28 if magic == 0x10B else 24))
    start, section_end = file_range(delay_rva)
    end = min(section_end, start + delay_size) if delay_size else section_end
    result = []
    for descriptor in range(start, end - 31, 32):
        fields = struct.unpack_from("<8I", image, descriptor)
        if not any(fields):
            return result
        attributes, name = fields[:2]
        if attributes & ~1:
            raise ValueError("Unsupported PE delay import attributes")
        name_rva = name if attributes & 1 else name - image_base
        offset, name_end = file_range(name_rva)
        terminator = image.find(b"\0", offset, name_end)
        if terminator <= offset:
            raise ValueError("Invalid delay imported library name")
        library = image[offset:terminator].decode("ascii")
        if Path(library).name != library or any(char in library for char in "/\\:\0"):
            raise ValueError("Invalid delay imported library name")
        result.append(library)
    if delay_size and result and end - start == len(result) * 32:
        return result
    raise ValueError("Unterminated PE delay import directory")


def read_pe_dependencies(binary: Path) -> PEDependencies:
    """Read both import tables, retaining the optional nature of delay loading."""
    try:
        with binary.open("rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ) as image:
            machine, imports = _pe_imports(image)
            return PEDependencies(machine, tuple(imports), tuple(_delay_imports(image)))
    except (ValueError, struct.error, UnicodeError) as exc:
        raise ValueError(f"Could not read PE dependencies from {binary.name}: {exc}") from exc

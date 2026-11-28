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

"""Toolchain values and pairing rules, independent of discovery and the UI."""

import re
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path


MINGW = "mingw"
MSVC = "msvc"
CLANG_CL = "clang-cl"


class _DescendingVersion:
    __slots__ = ("parts",)

    def __init__(self, text: str):
        self.parts = version_key(text)

    def __lt__(self, other: "_DescendingVersion") -> bool:
        return self.parts > other.parts

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _DescendingVersion) and self.parts == other.parts


@dataclass(frozen=True)
class Toolchain:
    """
    A Qt kit or a compiler. MinGW is described by its GCC version, MSVC by its cl.exe version.
    """

    directory: Path
    arch: str
    gcc: str = ""
    version: str = ""
    kind: str = MINGW
    msvc: str = ""
    name: str = ""
    toolset: str = ""
    host: str = ""
    executable: str = ""
    flavor: str = ""

    @property
    def label(self) -> str:
        return self.name or self.directory.parent.name

    def matches(self, compiler: "Toolchain") -> bool:
        if not self.arch or self.arch != compiler.arch:
            return False
        if self.kind in (MSVC, CLANG_CL):
            if compiler.kind not in (MSVC, CLANG_CL) or (self.kind == CLANG_CL and compiler.kind != CLANG_CL):
                return False
            kit_version, compiler_version = version_key(self.msvc), version_key(compiler.msvc)
            if kit_version and compiler_version and (kit_version[0] < 19 or compiler_version[0] < 19):
                return kit_version[0] == compiler_version[0] and compiler_version >= kit_version
            return bool(compiler.msvc) and version_key(compiler.msvc) >= version_key(self.msvc)
        if self.kind != compiler.kind:
            return False
        # MSYS2's UCRT/MSVCRT and Clang runtimes are not interchangeable just
        # because the target architecture or GCC version happens to match.
        if compiler.flavor and self.flavor != compiler.flavor:
            return False
        return not self.gcc or not compiler.gcc or self.gcc == compiler.gcc


def version_key(text: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", text))


def matching_compiler(kit: Toolchain, compilers: Iterable[Toolchain]) -> Toolchain | None:
    nearby_tools = [parent / "Tools" for parent in kit.directory.parents[:3]]
    return min(
        (compiler for compiler in compilers if kit.matches(compiler)),
        key=lambda compiler: (
            bool(kit.gcc and compiler.gcc != kit.gcc),
            compiler.kind != kit.kind,
            kit.kind == MINGW and not compiler.gcc,
            not any(compiler.directory.is_relative_to(location) for location in nearby_tools),
            _DescendingVersion(compiler.msvc),
            str(compiler.directory).casefold(),
        ),
        default=None,
    )

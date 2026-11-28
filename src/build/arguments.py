# SPDX-License-Identifier: GPL-3.0-or-later

"""Windows argument editing using the C runtime's quoting and backslash rules."""

from subprocess import list2cmdline


def split_arguments(text: str) -> list[str]:
    arguments, current = [], []
    quoted = started = False
    index = 0
    while index < len(text):
        char = text[index]
        if char.isspace() and not quoted:
            if started:
                arguments.append("".join(current))
            current, started = [], False
            index += 1
            continue
        started = True
        if char == "\\":
            end = index
            while end < len(text) and text[end] == "\\":
                end += 1
            count = end - index
            if end < len(text) and text[end] == '"':
                current.extend("\\" * (count // 2))
                if count % 2:
                    current.append('"')
                    index = end + 1
                    continue
                index = end
                char = '"'
            else:
                current.extend("\\" * count)
                index = end
                continue
        if char == '"':
            if quoted and text[index + 1:index + 2] == '"':
                current.append('"')
                index += 1
            else:
                quoted = not quoted
        else:
            current.append(char)
        index += 1
    if quoted:
        raise ValueError("The arguments contain an unclosed double quote.")
    if started:
        arguments.append("".join(current))
    return arguments


def join_arguments(arguments) -> str:
    return list2cmdline(list(arguments))

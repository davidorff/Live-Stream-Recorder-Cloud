"""Treeview selection marker placement based on the columns actually displayed."""
from __future__ import annotations


def _tokens(value) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, (tuple, list)):
        return tuple(str(item) for item in value)
    text = str(value).strip()
    if not text:
        return ()
    if text == "#all":
        return ("#all",)
    return tuple(text.split())


def first_displayed_value_index(tree_columns, display_columns) -> int | None:
    """Map the first visible Treeview data column to its values-tuple index."""
    columns = _tokens(tree_columns)
    if not columns:
        return None
    shown = _tokens(display_columns)
    if not shown or shown == ("#all",):
        return 0
    first = shown[0].strip()
    if first == "#0":
        return None
    if first.startswith("#") and first[1:].isdigit():
        index = int(first[1:]) - 1
        return index if 0 <= index < len(columns) else None
    try:
        return columns.index(first)
    except ValueError:
        return None


def apply_selection_marker(values, *, tree_columns, display_columns, selected: bool) -> tuple:
    """Clear stale marker glyphs, then apply the marker to the first visible value."""
    result = []
    for value in tuple(values or ()):
        text = str(value)
        while text.startswith(("▏ ", "▌ ")):
            text = text[2:]
        result.append(text)
    if selected:
        index = first_displayed_value_index(tree_columns, display_columns)
        if index is not None and index < len(result):
            result[index] = "▌ " + result[index]
    return tuple(result)

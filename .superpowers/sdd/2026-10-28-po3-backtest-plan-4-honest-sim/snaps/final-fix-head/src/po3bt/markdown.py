"""Markdown helpers shared by the run report and the strategy finder report."""


def cell(value: str) -> str:
    """Text safe in a Markdown table cell: a "|" would split the cell, a line break the row."""
    return value.replace("|", "\\|").replace("\n", " ")

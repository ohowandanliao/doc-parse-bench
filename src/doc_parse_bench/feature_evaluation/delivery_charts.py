"""Score tables attributed to one source chart in the verified final delivery."""

from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal

from bs4 import BeautifulSoup, Tag
from markdown_it import MarkdownIt

from .feature_rubric import _measure, _number, _text

_MARKDOWN = MarkdownIt("commonmark", {"html": True}).enable("table")
_UNIT_HEADER = re.compile(r"(.+?)(?:\(([^()]+)\)|\[([^\[\]]+)\])")
_GROUPED_NUMBER = re.compile(r"[+-]?[0-9]{1,3}([, ])[0-9]{3}(?:\1[0-9]{3})*(?:\.[0-9]*)?")
_NEGATED_SERIES = re.compile(r"\*[-−]1(?=$|[()\[\]])")
_SIGNS = {
    "signed": {-1, 0, 1},
    "positive": {1},
    "negative": {-1},
    "nonnegative": {0, 1},
    "nonpositive": {-1, 0},
}

_Slot = tuple[str, str | None, str]


@dataclass
class _Scope:
    required: set[_Slot]
    printed: dict[_Slot, Decimal]
    estimates: set[_Slot]
    estimate_units: set[tuple[str, str]]
    series: dict[str, str]
    categories: dict[str, str]
    allowed_categories: set[str]
    allow_other_categories: bool
    units: dict[str, str]
    signs: dict[str, set[int]]


@dataclass(frozen=True)
class _Cell:
    series: str
    category: str
    unit: str | None
    raw: str


def _labels(canonical: set[str], aliases: dict[str, str]) -> dict[str, str]:
    labels = {label: label for label in canonical}
    for alias, target in aliases.items():
        alias, target = _text(alias), _text(target)
        if not alias or target not in canonical or labels.get(alias, target) != target:
            raise ValueError(f"Invalid or ambiguous chart alias: {alias!r} -> {target!r}")
        labels[alias] = target
    return labels


def _scope(case: dict) -> _Scope:
    printed = {}
    for point in case.get("values") or []:
        slot = (_text(point["series"]), _text(point["category"]), _text(point["unit"]))
        if not all(slot[:2]) or slot in printed:
            raise ValueError(f"Empty or duplicate printed chart slot: {slot!r}")
        printed[slot] = _number(point, truth=True)[0]
    required = set(printed)
    for point in case.get("unscored") or []:
        category = _text(point["category"]) if "category" in point else None
        required.add((_text(point["series"]), category, _text(point["unit"])))

    structure = case.get("structure") or {}
    units = {_text(series): _text(unit) for series, unit in structure.get("units", {}).items()}
    series_categories = {
        _text(series): categories
        for series, categories in structure.get("series_categories", {}).items()
    }
    legacy_units = defaultdict(set)
    for series, _, unit in required:
        legacy_units[series].add(unit)
    for label in structure.get("series", []):
        series = _text(label)
        categories = series_categories.get(series, structure.get("categories", []))
        series_units = {units[series]} if series in units else legacy_units.get(series, {""})
        for unit in series_units:
            if categories:
                required.discard((series, None, unit))
            required.update(
                (series, _text(category) if category is not None else None, unit)
                for category in categories or [None]
            )

    aliases = case.get("aliases") or {}
    sign_convention = structure.get("sign_convention", {})
    if isinstance(sign_convention, str):
        sign_convention = {series: sign_convention for series, _, _ in required}
    signs = {
        series: _SIGNS["nonpositive"] for series, _, _ in required if _NEGATED_SERIES.search(series)
    }
    signs.update({_text(series): _SIGNS[sign] for series, sign in sign_convention.items()})
    estimates = required - printed.keys()
    allowed_categories = {_text(category) for category in structure.get("allowed_categories", [])}
    return _Scope(
        required=required,
        printed=printed,
        estimates=estimates,
        estimate_units={(series, unit) for series, _, unit in estimates},
        series=_labels({series for series, _, _ in required}, aliases.get("series", {})),
        categories=_labels(
            {category for _, category, _ in required if category is not None} | allowed_categories,
            aliases.get("categories", {}),
        ),
        allowed_categories=allowed_categories,
        allow_other_categories=structure.get("allow_other_categories") is True,
        units=_labels({unit for _, _, unit in required} | {"%"}, aliases.get("units", {})),
        signs=signs,
    )


def _matrix(table: Tag) -> list[list[str]] | None:
    if table.find("table") is not None:
        return None
    matrix = []
    for row in table.find_all("tr"):
        cells = row.find_all(["th", "td"], recursive=False)
        if any(cell.get(span, "1") != "1" for cell in cells for span in ("rowspan", "colspan")):
            return None
        matrix.append([cell.get_text(" ", strip=True) for cell in cells])
    if len(matrix) < 2 or len(matrix[0]) < 2 or any(len(row) != len(matrix[0]) for row in matrix):
        return None
    return matrix


def _series_header(label: str, scope: _Scope) -> tuple[str, str | None]:
    if label in scope.series:
        return scope.series[label], None
    match = _UNIT_HEADER.fullmatch(label)
    multiplier = ""
    if match is None:
        marker = _NEGATED_SERIES.search(label)
        if marker and marker.end() == len(label):
            match = _UNIT_HEADER.fullmatch(label[: marker.start()])
            multiplier = marker.group()
    if match:
        name, parens, brackets = match.groups()
        name += multiplier
        unit = parens or brackets
        return scope.series.get(name, name), scope.units.get(unit, unit)
    return label, None


def _known_category(category: str, scope: _Scope) -> bool:
    return bool(category) and (not scope.categories or category in scope.categories)


def _optional_category(category: str, scope: _Scope) -> bool:
    return bool(category) and (category in scope.allowed_categories or scope.allow_other_categories)


def _orient(
    matrix: list[list[str]], caption: str, scope: _Scope, pairs: set[tuple[str, str | None]]
) -> tuple[tuple[int, int], dict[tuple[int, int], _Cell]]:
    headers, *rows = matrix
    series_headers = [_series_header(_text(header), scope) for header in headers[1:]]
    if len(series_headers) == 1:
        header = _text(headers[1])
        names = {
            scope.series[label] for label in (_text(headers[0]), caption) if label in scope.series
        }
        if len(names) == 1 and header and header in scope.units and header not in scope.series:
            series_headers = [(names.pop(), scope.units[header])]

    aligned = set()
    cells = {}
    for row_index, row in enumerate(rows):
        label = _text(row[0])
        category = scope.categories.get(label, label)
        for column_index, (series, unit) in enumerate(series_headers):
            if (series, category) in pairs or (
                (series, None) in pairs and _known_category(category, scope)
            ):
                aligned.add((series, category))
            cells[row_index, column_index] = _Cell(series, category, unit, row[column_index + 1])
    known_series = set(scope.series.values())
    series_hits = len({series for series, _ in series_headers} & known_series)
    return (len(aligned), series_hits), cells


def _table_cells(
    matrix: list[list[str]], caption: str, scope: _Scope, pairs: set[tuple[str, str | None]]
) -> tuple[list[_Cell], bool]:
    forward_hits, forward = _orient(matrix, caption, scope, pairs)
    reverse_hits, reverse = _orient(list(map(list, zip(*matrix))), caption, scope, pairs)
    if forward_hits > reverse_hits:
        return list(forward.values()), False
    if reverse_hits > forward_hits:
        return list(reverse.values()), False
    has_labels = any(forward_hits)
    if has_labels and all(forward[index] == reverse[index[::-1]] for index in forward):
        return list(forward.values()), False
    return [_Cell("", "", None, cell.raw) for cell in forward.values()], has_labels


def _decimal(raw: str) -> Decimal | None:
    if raw.endswith("%"):
        return None
    if _GROUPED_NUMBER.fullmatch(raw):
        raw = raw.replace(",", "").replace(" ", "")
    value, _ = _number({"value": raw})
    return value if isinstance(value, Decimal) else None


def _read_value(
    cell: _Cell, suffixes: list[tuple[re.Pattern, str]]
) -> tuple[Decimal | None, str | None, bool]:
    raw = unicodedata.normalize("NFKC", cell.raw).strip().replace("−", "-")
    approximate = raw.startswith(("~", "≈"))
    if approximate:
        raw = raw[1:].lstrip()
    number = _decimal(raw)
    if number is None:
        for suffix, unit in suffixes:
            match = suffix.search(raw)
            if match:
                number = _decimal(raw[: match.start()].rstrip())
                if number is not None:
                    effective_unit = unit if cell.unit is None or cell.unit == unit else None
                    return number, effective_unit, approximate
    return number, cell.unit or "", approximate


def _printed_counts(tp: int, fp: int, fn: int) -> dict:
    counts = _measure(tp, fp, fn)
    counts["f1"] = counts.pop("score")
    return counts


def _chart_tables(payloads):
    for payload in payloads:
        soup = BeautifulSoup(_MARKDOWN.render(payload), "html.parser")
        for table in soup.find_all("table"):
            if table.find_parent("table") is None:
                caption = table.find("caption", recursive=False)
                yield _matrix(table), _text(caption.get_text()) if caption else ""


def chart_label_matches(case: dict, payloads: list[str]) -> tuple[int, int]:
    """Compare chart labels for attribution without looking at the values."""
    scope = _scope(case)
    pairs = {(series, category) for series, category, _ in scope.required}
    best = (0, 0)
    for matrix, caption in _chart_tables(payloads):
        if matrix is not None:
            forward, _ = _orient(matrix, caption, scope, pairs)
            reverse, _ = _orient(list(map(list, zip(*matrix))), caption, scope, pairs)
            best = max(best, forward, reverse)
    return best


def observe_chart(case: dict, payloads: list[str] | None) -> dict:
    """Score one source. An empty payload list records absence and None records pending evidence.

    Structure uses shared ``categories`` with optional ``series_categories`` overrides and
    a ``sign_convention`` (one rule for all series or a series-to-rule mapping). The rules
    are signed, positive, negative, nonnegative, and nonpositive. A series without specified
    categories needs at least one numeric row and uses the source's known categories if available.
    ``allowed_categories`` and ``allow_other_categories`` permit extra numeric rows for
    estimate series. These rows leave the required anchors and exact-value counts unchanged.
    A source series label with ``*-1`` requires nonpositive plotted values by default.
    Optional case ``aliases`` maps ``series``, ``categories``, or ``units`` to alias-to-source
    dictionaries. Units can appear with a series header or on individual values.

    Usable requires complete structure and exact delivery of the printed values. Pending
    rows do not enter the printed-value denominators. Rates use the rubric's 0–100 scale.
    """
    scope = _scope(case)
    pairs = {(series, category) for series, category, _ in scope.required}
    suffixes = [
        (re.compile(r"\s*".join(map(re.escape, label)) + "$"), scope.units[label])
        for label in sorted(filter(None, scope.units), key=len, reverse=True)
    ]
    cells = []
    tables = parsed_tables = ambiguous_tables = 0
    for matrix, caption in _chart_tables(payloads or []):
        tables += 1
        if matrix is None:
            continue
        parsed_tables += 1
        aligned, ambiguous = _table_cells(matrix, caption, scope, pairs)
        ambiguous_tables += ambiguous
        cells.extend(cell for cell in aligned if cell.raw)

    printed_pairs = {(series, category) for series, category, _ in scope.printed}
    printed_series = {series for series, _ in printed_pairs}
    estimate_pairs = {(series, category) for series, category, _ in scope.estimates}
    estimate_only_series = {series for series, _ in estimate_pairs} - printed_series
    observed = defaultdict(list)
    unexpected_cells = predicted_printed = optional_cells = 0
    for cell in cells:
        number, unit, approximate = _read_value(cell, suffixes)
        exact = (cell.series, cell.category, unit)
        open_category = (cell.series, None, unit)
        requirement = exact if exact in scope.required else open_category
        optional = (cell.series, unit) in scope.estimate_units and _optional_category(
            cell.category, scope
        )
        if requirement in scope.required and (_known_category(cell.category, scope) or optional):
            observed[exact].append((requirement, number, approximate))
        elif optional:
            observed[exact].append((None, number, approximate))
            optional_cells += 1
        else:
            unexpected_cells += 1

        pair = (cell.series, cell.category)
        is_estimate = (
            optional
            or cell.series in estimate_only_series
            or requirement in scope.estimates
            or (pair in estimate_pairs and pair not in printed_pairs)
        )
        if scope.printed and not is_estimate:
            predicted_printed += 1

    matched = set()
    duplicates = hits = invalid_cells = 0
    for slot, observations in observed.items():
        if len(observations) != 1:
            duplicates += 1
            continue
        requirement, number, approximate = observations[0]
        allowed_signs = scope.signs.get(slot[0], _SIGNS["signed"])
        if number is None or int(number > 0) - int(number < 0) not in allowed_signs:
            invalid_cells += 1
            continue
        if requirement is not None:
            matched.add(requirement)
        hits += slot in scope.printed and not approximate and number == scope.printed[slot]

    complete = None
    if scope.required and payloads is not None:
        complete = (
            matched == scope.required
            and not (unexpected_cells or duplicates or invalid_cells or ambiguous_tables)
            and parsed_tables == tables
        )
    printed = None
    if payloads is not None and scope.required:
        printed = _printed_counts(hits, predicted_printed - hits, len(scope.printed) - hits)

    if payloads is None:
        status = "pending"
    elif not payloads:
        status = "missing"
    elif not scope.required:
        status = "pending"
    elif complete and printed is not None and not (printed["fp"] or printed["fn"]):
        status = "usable"
    else:
        status = "partial"
    return {
        "status": status,
        "tables": tables,
        "parseable_tables": parsed_tables,
        "ambiguous_tables": ambiguous_tables,
        "structure": {
            "required": len(scope.required),
            "matched": len(matched),
            "complete": complete,
            "unexpected_cells": unexpected_cells,
            "optional_cells": optional_cells,
            "duplicate_slots": duplicates,
            "invalid_cells": invalid_cells,
        },
        "printed": printed,
    }


def summarize_chart(rows: list[dict]) -> dict:
    """Micro-average printed values across verified observations and count structure delivery."""
    structures = [row["structure"] for row in rows if row["structure"]["complete"] is not None]
    printed = [row["printed"] for row in rows if row["printed"] is not None]
    return {
        "cases": len(rows),
        **{
            status: sum(row["status"] == status for row in rows)
            for status in ("usable", "partial", "missing", "pending")
        },
        "tables": sum(row["tables"] for row in rows),
        "parseable_tables": sum(row["parseable_tables"] for row in rows),
        "parseable_cases": sum(row["parseable_tables"] > 0 for row in rows),
        "structure_cases": len(structures),
        "structure_complete": sum(row["complete"] for row in structures),
        "structure_required": sum(row["required"] for row in structures),
        "structure_matched": sum(row["matched"] for row in structures),
        "printed": _printed_counts(
            *(sum(row[key] for row in printed) for key in ("tp", "fp", "fn"))
        ),
    }

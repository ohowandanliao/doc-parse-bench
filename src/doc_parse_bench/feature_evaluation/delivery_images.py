import re
from collections import Counter
from unicodedata import normalize

from bs4 import BeautifulSoup

from .feature_rubric import _text
from .legacy129.score_image_supplement import MERMAID, graph_labels


def _contains(fragment, text):
    needle = _text(fragment)
    if not needle:
        return False
    pattern = r"\s*".join(re.escape(character) for character in needle)
    if needle[-1].isascii() and needle[-1].isalnum():
        pattern += r"(?![a-zA-Z0-9])"
    if needle[0].isascii() and needle[0].isalnum():
        pattern = r"(?<![a-zA-Z0-9])" + pattern
    return re.search(pattern, normalize("NFKC", text)) is not None


def _plain(payload):
    if re.search(r"<(?:table|p|div|ul|ol|span)\b", payload, re.I):
        soup = BeautifulSoup(payload, "html.parser")
        if soup.find("table"):
            return "\n".join(row.get_text(" | ", strip=True) for row in soup.find_all("tr"))
        return soup.get_text("\n")
    return payload


def _paired(label, value, payload, value_above=False):
    label_pattern = r"\s*".join(re.escape(character) for character in _text(label))
    value_pattern = r"\s*".join(re.escape(character) for character in _text(value))
    lines = [line for line in normalize("NFKC", payload).splitlines() if line.strip()]
    on_same_line = any(
        re.search(
            r"(?<![a-zA-Z0-9])"
            + label_pattern
            + r"[\s:：=|\[\(]*"
            + value_pattern
            + r"(?![a-zA-Z0-9./])",
            line,
        )
        for line in lines
    )
    return on_same_line or (
        value_above
        and any(
            _text(first) == _text(value) and _text(second) == _text(label)
            for first, second in zip(lines, lines[1:])
        )
    )


def _flow(payloads):
    labels, relations = [], set()
    for payload in payloads:
        for graph in MERMAID.finditer(payload):
            try:
                nodes, edges, branches = graph_labels(graph[0])
            except AssertionError:
                continue
            labels.extend(nodes.values())
            labels.extend(branch for _, branch in branches)
            relations.update(
                (_text(nodes[start]), _text(nodes[end]))
                for _, start, end, _ in edges
                if start in nodes and end in nodes
            )
    return labels, relations


def observe_image(case, payloads, image_available, subtypes):
    fields = case.get("fields", [])
    text = [_plain(MERMAID.sub("", payload)) for payload in payloads]
    reading_order_text = "\n".join(text)
    field_by_key = {field["key"]: field["text"] for field in fields}
    labels, relations = _flow(payloads)
    graph_labels_set = {_text(label) for label in labels}
    if case.get("sub_type") != "flowchart":
        text.extend(labels)
        relations = set()
    anchors = case.get("text_anchors", fields)
    hits, misses = [], []
    for anchor in anchors:
        expected = anchor["text"]
        if "pair" in anchor:
            label, value = anchor["pair"]
            matched = any(_paired(label, value, fragment) for fragment in text)
            if anchor.get("value_above") and not matched:
                matched = _paired(label, value, reading_order_text, True)
            (hits if matched else misses).append(expected)
            continue
        for token in anchor.get("tokens", [expected]):
            variants = [token, *anchor.get("aliases", [])] if token == expected else [token]
            matched = any(
                _text(variant) in graph_labels_set
                or any(_contains(variant, fragment) for fragment in text)
                for variant in variants
            )
            (hits if matched else misses).append(token)

    missing_edges = [
        row
        for row in case.get("relations", [])
        if (_text(field_by_key[row["from"]]), _text(field_by_key[row["to"]])) not in relations
    ]
    edge_count = len(case.get("relations", []))
    if hits or relations:
        status = "partial" if misses or missing_edges else "usable"
    elif not anchors and image_available:
        unexpected = [fragment for fragment in text if re.search(r'["“「][^"”」]+["”」]', fragment)]
        status = "pending" if unexpected else "usable"
    else:
        status = "missing"
    return {
        "status": status,
        "text_hits": hits,
        "text_misses": misses,
        "edges_matched": edge_count - len(missing_edges),
        "edges_expected": edge_count,
        "image_available": image_available,
        "expected_subtype": case.get("sub_type"),
        "observed_subtypes": sorted(subtypes),
    }


def summarize_image(rows):
    by_subtype = {}
    for row in rows:
        subtype = row.get("expected_subtype")
        if subtype:
            by_subtype.setdefault(subtype, Counter())[row["status"]] += 1
    anchor_counts = [
        (len(row.get("text_hits", [])), len(row.get("text_misses", [])))
        for row in rows
        if row["status"] != "pending"
    ]
    per_image = [hits / (hits + misses) for hits, misses in anchor_counts if hits + misses]
    return {
        "anchor_hits": sum(len(row.get("text_hits", [])) for row in rows),
        "anchor_total": sum(
            len(row.get("text_hits", [])) + len(row.get("text_misses", [])) for row in rows
        ),
        "edges_matched": sum(row.get("edges_matched", 0) for row in rows),
        "edges_expected": sum(row.get("edges_expected", 0) for row in rows),
        "mean_image_text_recall": 100 * sum(per_image) / len(per_image) if per_image else None,
        "images_with_text_anchors": len(per_image),
        "by_subtype": by_subtype,
    }

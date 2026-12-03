import pytest

from doc_parse_bench.feature_evaluation.delivery_charts import observe_chart, summarize_chart


def _point(series, category, unit, value):
    return {"series": series, "category": category, "unit": unit, "value": value}


def _table(*rows):
    lines = ["| " + " | ".join(row) + " |" for row in rows]
    lines.insert(1, "| " + " | ".join(["---"] * len(rows[0])) + " |")
    return "\n".join(lines)


def _assert_counts(result, tp, fp, fn):
    assert (result["printed"]["tp"], result["printed"]["fp"], result["printed"]["fn"]) == (
        tp,
        fp,
        fn,
    )


def test_aligns_source_labels_and_units_in_transposed_and_split_tables():
    case = {
        "values": [
            _point("地区生产总值", "2021年", "亿元", "1234.50"),
            _point("地区生产总值", "2022年", "亿元", "1260"),
            _point("GDP 增速", "2021年", "%", "-0.25"),
            _point("GDP 增速", "2022年", "%", "2"),
        ],
    }
    html = """
    <table>
    <tr><th></th><th>２０２２ 年</th><th>2021年</th></tr>
    <tr><th>地区生产<br>总值（亿元）</th><td>1 260</td><td>1,234.5</td></tr>
    </table>
    """.strip()
    growth = _table(("年份", "**GDP** 增速 [%]"), ("2021年", "−0.250％"), ("2022年", "+2"))
    row = observe_chart(case, [html, growth])
    assert row["status"] == "usable"
    assert row["parseable_tables"] == 2
    assert row["structure"]["required"] == row["structure"]["matched"] == 4
    assert row["structure"]["complete"] is True
    _assert_counts(row, 4, 0, 0)


@pytest.mark.parametrize(
    ("category", "header", "raw"),
    [
        ("2021", "地区生产总值 (亿元)", "38"),
        ("Year 2021", "地区生产总值 (亿元)", "38"),
        ("2021年", "Gross domestic product (亿元)", "38"),
        ("2021年", "**Value** (亿元)", "38"),
        ("2021年", "地区生产总值 (元)", "38"),
        ("2021年", "地区生产总值 (亿元)", "38%"),
        ("2021年", "地区生产总值", "38"),
    ],
)
def test_correct_numbers_cannot_fix_unmatched_labels_or_units(category, header, raw):
    case = {"values": [_point("地区生产总值", "2021年", "亿元", "38")]}
    row = observe_chart(case, [_table(("年份", header), (category, raw))])
    assert row["status"] == "partial"
    assert row["parseable_tables"] == 1
    assert row["structure"]["matched"] == 0
    _assert_counts(row, 0, 1, 1)


def test_case_can_explicitly_allow_legacy_label_and_unit_aliases():
    case = {
        "values": [_point("城镇新增就业人数", "2019年", "万人", "138.30")],
        "aliases": {
            "series": {"城镇新增就业": "城镇新增就业人数"},
            "categories": {"2019": "2019年"},
            "units": {"万 人次": "万人"},
        },
    }
    row = observe_chart(case, [_table(("年份", "城镇新增就业"), ("2019", "138.3 万 人次"))])
    assert row["status"] == "usable"
    _assert_counts(row, 1, 0, 0)


def test_bare_unit_is_supported_when_the_series_is_explicitly_named():
    case = {"values": [_point("城镇新增就业人数", "2019年", "万人", "138.3")]}
    assert (
        observe_chart(case, [_table(("城镇新增就业人数", "万人"), ("2019年", "138.3"))])["status"]
        == "usable"
    )
    assert (
        observe_chart(case, [_table(("年份", "万人"), ("2019年", "138.3"))])["status"] == "partial"
    )


def test_matches_by_series_and_category_before_checking_values():
    case = {"values": [_point("占比", "D-1", "%", "7.46"), _point("占比", "D-2", "%", "1.25")]}
    wrong = _table(("类别", "占比 (%)"), ("D-2", "7.46"), ("D-1", "~1.25"))
    row = observe_chart(case, [wrong])
    assert row["status"] == "partial"
    assert row["structure"]["complete"] is True
    _assert_counts(row, 0, 2, 2)


def test_approximate_prefix_and_wrong_sign_do_not_match_printed_values():
    case = {"values": [_point("增速", "一月", "%", "-2.5"), _point("增速", "二月", "%", "-1")]}
    payload = _table(("月份", "增速 (%)"), ("一月", "≈−2.50"), ("二月", "+1"))
    row = observe_chart(case, [payload])
    assert row["status"] == "partial"
    assert row["structure"]["complete"] is True
    _assert_counts(row, 0, 2, 2)


def test_duplicate_slots_cannot_select_the_copy_with_the_correct_value():
    case = {"values": [_point("销量", "一月", "件", "38"), _point("销量", "二月", "件", "40")]}
    first = _table(("月份", "销量 (件)"), ("一月", "38"))
    second = _table(("月份", "销量 (件)"), ("二月", "40"))
    duplicate = _table(("月份", "销量 (件)"), ("一月", "37"))
    assert observe_chart(case, [first, second])["status"] == "usable"
    row = observe_chart(case, [first + "\n\n" + duplicate, second])
    assert row["status"] == "partial"
    assert row["structure"]["duplicate_slots"] == 1
    _assert_counts(row, 1, 2, 1)


def test_ambiguous_orientation_cannot_be_resolved_using_magnitudes():
    case = {"values": [_point("甲", "乙", "", "10"), _point("乙", "甲", "", "20")]}
    payload = _table(("", "甲", "乙"), ("甲", "", "20"), ("乙", "10", ""))
    row = observe_chart(case, [payload])
    assert row["status"] == "partial"
    assert row["ambiguous_tables"] == 1
    _assert_counts(row, 0, 2, 2)


def test_same_series_can_have_distinct_printed_units():
    case = {
        "values": [_point("支出构成", "居住", "%", "22"), _point("支出构成", "居住", "元", "6791")]
    }
    row = observe_chart(
        case, [_table(("类别", "支出构成 (%)", "支出构成 (元)"), ("居住", "22", "6791"))]
    )
    assert row["status"] == "usable"
    _assert_counts(row, 2, 0, 0)


@pytest.mark.parametrize(
    ("estimate", "expected_status"),
    [
        ("~−5000", "usable"),
        ("-1e-8", "usable"),
        ("0", "partial"),
        ("2", "partial"),
        ("—", "partial"),
        ("", "partial"),
    ],
)
def test_estimates_require_numeric_populated_slots_and_can_require_signs(estimate, expected_status):
    case = {
        "structure": {
            "series": ["收益", "亏损"],
            "categories": ["上半年", "下半年"],
            "units": {"收益": "万元", "亏损": "万元"},
            "series_categories": {"亏损": ["下半年"]},
            "sign_convention": {"亏损": "negative"},
        },
    }
    payload = _table(
        ("时段", "收益 (万元)", "亏损 (万元)"), ("上半年", "12", ""), ("下半年", "3", estimate)
    )
    row = observe_chart(case, [payload])
    assert row["status"] == expected_status
    assert row["structure"]["required"] == 3
    assert row["structure"]["matched"] == (3 if expected_status == "usable" else 2)
    _assert_counts(row, 0, 0, 0)
    assert row["printed"]["f1"] is None


def test_legacy_estimated_series_are_structure_only_in_a_mixed_chart():
    case = {
        "values": [_point("占比", "D-1", "%", "7.46")],
        "unscored": [{"series": "理论蕴藏量", "unit": "亿kWh"}],
    }
    correct = _table(("地区", "占比", "理论蕴藏量"), ("D-1", "7.46%", "≈30 亿 kWh"))
    row = observe_chart(case, [correct])
    assert row["status"] == "usable"
    _assert_counts(row, 1, 0, 0)

    printed = _table(("地区", "占比"), ("D-1", "7.46%"))
    wrong_category = _table(("地区", "理论蕴藏量 (亿kWh)"), ("D-2", "10"))
    row = observe_chart(case, [printed, wrong_category])
    assert row["status"] == "partial"
    assert row["structure"]["matched"] == 1
    assert row["structure"]["unexpected_cells"] == 1
    _assert_counts(row, 1, 0, 0)


def test_legacy_explicit_estimate_categories_and_structure_overrides():
    case = {
        "unscored": [
            {"series": "实际值", "unit": "%", "category": "样本甲"},
            {"series": "预测值", "unit": "%"},
        ],
        "structure": {
            "series": ["预测值"],
            "categories": ["样本甲"],
            "units": {"预测值": "%"},
        },
    }
    payload = _table(("样本", "实际值 (%)", "预测值 (%)"), ("样本甲", "12", "18"))
    row = observe_chart(case, [payload])
    assert row["status"] == "usable"
    assert row["structure"]["required"] == 2


def test_allowed_intermediate_categories_are_accepted_for_estimate_series_only():
    case = {
        "unscored": [{"series": "理论蕴藏量", "unit": "亿kWh"}],
        "structure": {
            "series": ["理论蕴藏量"],
            "categories": ["2021年", "2023年", "2025年"],
            "allowed_categories": ["2022年", "2024年"],
            "allow_other_categories": False,
            "units": {"理论蕴藏量": "亿kWh"},
        },
    }
    payload = _table(
        ("年份", "理论蕴藏量 (亿kWh)"),
        ("2021年", "10"),
        ("2022年", "11"),
        ("2023年", "12"),
        ("2024年", "13"),
        ("2025年", "14"),
    )
    row = observe_chart(case, [payload])
    assert row["status"] == "usable"
    assert row["structure"]["required"] == 3
    assert row["structure"]["matched"] == 3
    assert row["structure"]["optional_cells"] == 2

    rejected = observe_chart(case, [payload.replace("2024年", "2026年")])
    assert rejected["status"] == "partial"
    assert rejected["structure"]["unexpected_cells"] == 1


def test_allow_other_categories_accepts_unknown_estimate_rows_but_rejects_unknown_series():
    case = {
        "values": [_point("占比", "2021年", "%", "7.46")],
        "unscored": [{"series": "理论蕴藏量", "unit": "亿kWh"}],
        "structure": {
            "series": ["理论蕴藏量"],
            "categories": ["2021年", "2023年", "2025年"],
            "allow_other_categories": True,
            "units": {"理论蕴藏量": "亿kWh"},
        },
    }
    allowed = _table(
        ("年份", "理论蕴藏量 (亿kWh)", "占比 (%)"),
        ("2021年", "10", "7.46"),
        ("2022年", "11", ""),
        ("2023年", "12", ""),
        ("2025年", "14", ""),
    )
    row = observe_chart(case, [allowed])
    assert row["status"] == "usable"
    _assert_counts(row, 1, 0, 0)

    wrong_series = allowed.replace("理论蕴藏量", "陌生系列")
    row = observe_chart(case, [wrong_series])
    assert row["status"] == "partial"
    assert row["structure"]["unexpected_cells"] == 4
    _assert_counts(row, 1, 4, 0)

    print_extras = _table(("年份", "占比 (%)"), ("2022年", "12"))
    row = observe_chart(case, [allowed, print_extras])
    assert row["status"] == "partial"
    _assert_counts(row, 1, 1, 0)


@pytest.mark.parametrize("header", ["10年期美债收益率*-1 (%)", "10年期美债收益率 (%)*-1"])
def test_treasury_star_minus_one_label_preserves_negative_axis_semantics(header):
    case = {
        "structure": {
            "series": ["10年期美债收益率*-1"],
            "categories": ["一月"],
            "units": {"10年期美债收益率*-1": "%"},
        },
    }
    correct = _table(("月份", header), ("一月", "−3.50"))
    assert observe_chart(case, [correct])["status"] == "usable"

    positive = observe_chart(case, [_table(("月份", header), ("一月", "+3.50"))])
    assert positive["status"] == "partial"
    assert positive["structure"]["invalid_cells"] == 1
    assert observe_chart(case, [correct.replace("*-1", "")])["status"] == "partial"


def test_summary_micro_averages_printed_points_and_tracks_evidence_status():
    case = {"values": [_point("销量", "四月", "件", "38"), _point("销量", "五月", "件", "40")]}
    one_correct = _table(("月份", "销量 (件)"), ("四月", "38"), ("五月", "41"))
    estimates = {"unscored": [{"series": "预计销量", "unit": "件"}]}
    rows = [
        observe_chart(case, [one_correct]),
        observe_chart(case, []),
        observe_chart(case, None),
        observe_chart(estimates, [_table(("月份", "预计销量 (件)"), ("四月", "≈39"))]),
        observe_chart(case, ["![图表](chart.png)"]),
        observe_chart(case, ["<table><tr><td>销量</td></tr></table>"]),
    ]
    assert [row["status"] for row in rows] == [
        "partial",
        "missing",
        "pending",
        "usable",
        "partial",
        "partial",
    ]
    assert rows[2]["printed"] is None
    assert observe_chart({}, [one_correct])["status"] == "pending"

    summary = summarize_chart(rows)
    assert summary["cases"] == 6
    assert summary["tables"] == 3
    assert summary["parseable_cases"] == summary["parseable_tables"] == 2
    assert summary["structure_cases"] == 5
    assert summary["structure_complete"] == 2
    assert summary["structure_matched"] == 3
    assert summary["structure_required"] == 9
    _assert_counts(summary, 1, 1, 7)
    assert summary["printed"]["precision"] == 50
    assert summary["printed"]["recall"] == 12.5
    assert summary["printed"]["f1"] == 20
    assert summarize_chart([])["printed"]["f1"] is None

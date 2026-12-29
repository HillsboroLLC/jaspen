"""Jaspen's calculator on its own. Every expected answer here was worked out by hand."""

import json

import pytest

from app.decision_facts import normalize_value
from app.decision_metrics import calculate, calculate_metrics, read_number


def ask(inputs, *steps):
    return calculate({
        "inputs": [{"label": label, "value": value} for label, value in inputs.items()],
        "steps": [dict(zip(("label", "operation", "of", "as_percent"), step)) for step in steps],
    })


def answer(inputs, *steps):
    reply = ask(inputs, *steps)
    assert reply["ok"], reply
    return reply["results"][-1]["result"]


@pytest.mark.parametrize("a,b,operation,expected", [
    ("300000", "120k", "subtract", "180,000"),
    ("120k", "$1.2M", "add", "1,320,000"),
    ("120", "300", "subtract", "-180"),
    ("-4", "-2.5", "multiply", "10"),
    ("-7", "2", "divide", "-3.5"),
    ("0.1", "0.2", "add", "0.3"),
    ("19.99", "3", "multiply", "59.97"),
    ("1200000", "15%", "multiply", "180,000"),
    ("2.5b", "1000", "divide", "2,500,000"),
    ("999999999999", "1", "add", "1,000,000,000,000"),
    ("0.00002", "4", "divide", "0.000005"),
    ("0", "5", "multiply", "0"),
    ("0", "5", "divide", "0"),
    ("2", "3", "divide", "0.6667"),
    ("100", "3", "divide", "33.33"),
    (7, 2.5, "add", "9.5"),
])
def test_each_operation(a, b, operation, expected):
    assert answer({"a": a, "b": b}, ("result", operation, ["a", "b"])) == expected


def test_steps_use_earlier_results_at_full_precision():
    # 50,000,000 / 7 = 7,142,857.142857..., not 50,000,000 x 0.1429.
    assert answer({"one": 1, "weeks": 7, "budget": "$50M"},
                  ("share", "divide", ["one", "weeks"]),
                  ("weekly", "multiply", ["share", "budget"])) == "7,142,857.14"
    assert answer({"one": 1, "three": 3}, ("third", "divide", ["one", "three"]),
                  ("whole", "multiply", ["third", "three"]), ("left", "subtract", ["whole", "one"])) == "0"


def test_a_worked_example_reports_each_result_and_the_inputs_it_used():
    # 1,200,000 x 15% = 180,000; less 120,000 = 60,000; 60,000 of 1,200,000 = 5%.
    reply = ask({"Price": "$1.2M", "Margin rate": "15%", "Setup cost": "120k"},
                ("Margin", "multiply", ["Price", "Margin rate"]),
                ("Net", "subtract", ["Margin", "Setup cost"]),
                ("Net share", "divide", ["Net", "Price"], True))
    assert reply == {"ok": True, "results": [
        {"label": "Margin", "result": "180,000", "operation": "multiply",
         "inputs": [{"label": "Price", "value": "1,200,000"}, {"label": "Margin rate", "value": "15%"}]},
        {"label": "Net", "result": "60,000", "operation": "subtract",
         "inputs": [{"label": "Margin", "value": "180,000"}, {"label": "Setup cost", "value": "120,000"}]},
        {"label": "Net share", "result": "5%", "operation": "divide",
         "inputs": [{"label": "Net", "value": "60,000"}, {"label": "Price", "value": "1,200,000"}]},
    ]}


def test_a_rounded_result_says_so_and_an_exact_one_does_not():
    assert ask({"a": 1, "b": 3}, ("r", "divide", ["a", "b"]))["results"][0]["rounded"] is True
    assert "rounded" not in ask({"a": 1, "b": 4}, ("r", "divide", ["a", "b"]))["results"][0]


def test_several_numbers_can_be_added_or_multiplied():
    assert answer({"a": 1, "b": 2, "c": 3.5}, ("t", "add", ["a", "b", "c"])) == "6.5"
    assert answer({"a": 2, "b": 3, "c": 4}, ("t", "multiply", ["a", "b", "c"])) == "24"


def test_the_same_request_always_gives_the_same_answer():
    request = ({"a": "$1.2M", "b": 7}, ("x", "divide", ["a", "b"]), ("y", "multiply", ["x", "x"]))
    assert len({json.dumps(ask(*request)) for _ in range(50)}) == 1


ADD = ("t", "add", ["a", "b"])


@pytest.mark.parametrize("request_, words", [
    ({"inputs": [{"label": "a", "value": 1}, {"label": "b", "value": 0}],
      "steps": [{"label": "t", "operation": "divide", "of": ["a", "b"]}]}, "divides by zero"),
    (None, "inputs"), ([], "inputs"), ({}, "inputs"), ({"inputs": "5 + 5", "steps": []}, "inputs"),
    ({"inputs": [1, 2], "steps": [3]}, "inputs"),
    ({"inputs": [{"label": "a", "value": 1}]}, "steps"),
    ({"inputs": [{"label": f"n{i}", "value": i} for i in range(21)], "steps": [{}]}, "at most 20"),
    ({"inputs": [{"label": "a", "value": 1}], "steps": [{}] * 21}, "at most 20"),
    ({"inputs": [{"label": "", "value": 1}], "steps": [{}]}, "label"),
    ({"inputs": [{"label": ["a"], "value": 1}], "steps": [{}]}, "label"),
    ({"inputs": [{"label": "a" * 81, "value": 1}], "steps": [{}]}, "label"),
    ({"inputs": [{"label": "a", "value": 1}, {"label": "A ", "value": 2}], "steps": [{}]}, "used twice"),
])
def test_a_request_it_cannot_work_out_gets_a_plain_error(request_, words):
    reply = calculate(request_)
    assert reply["ok"] is False and reply["code"] == "calculation_error" and words in reply["error"]
    assert set(reply) == {"ok", "code", "error"}


@pytest.mark.parametrize("step", [
    ("t", "power", ["a", "b"]), ("t", ["add"], ["a", "b"]), ("t", None, ["a", "b"]), ("t", "add", "a b"),
    ("t", "add", ["a"]), ("t", "add", ["a", "c"]), ("t", "add", ["a", 2]), ("t", "add", ["a", "t"]),
    ("t", "subtract", ["a", "b", "b"]), ("a", "add", ["a", "b"]), (None, "add", ["a", "b"]),
    ("t", "add", ["a"] * 21),
])
def test_a_wrong_step_gets_a_plain_error(step):
    assert ask({"a": 1, "b": 2}, step)["code"] == "calculation_error"


@pytest.mark.parametrize("value", [
    None, True, "", "   ", "about ten", "120 thousand", "NaN", "Infinity", float("nan"), float("inf"), [], {}, [5],
    "1e16", "-1e16", "1e-12", "1e999999", "1e9999999", pytest.param(10 ** 6000, id="huge-integer"), pytest.param("9" * 5000, id="long-text"),
])
def test_a_value_that_is_not_a_sensible_number_gets_a_plain_error(value):
    assert ask({"a": value, "b": 1}, ADD)["code"] == "calculation_error"


def test_a_result_out_of_bounds_gets_a_plain_error():
    assert ask({"a": "1e15", "b": "1e15"}, ("t", "multiply", ["a", "b"]))["code"] == "calculation_error"
    assert ask({"a": "1e-9", "b": "1e-9"}, ("t", "multiply", ["a", "b"]))["code"] == "calculation_error"


def test_one_number_reader_serves_facts_metrics_and_the_calculator():
    for text, number in (("120k", 120_000), ("$1.2M", 1_200_000), ("3b", 3_000_000_000), ("$1,250.50", 1250.5),
                         ("15%", 15), ("-4", -4)):
        assert read_number(text) == number
        assert normalize_value(text, {"type": "number"}) == number
        spec = [{"key": "d", "formula": "difference", "inputs": ["a", "b"]}]
        assert calculate_metrics({"a": text, "b": 0}, spec)["d"]["value"] == number


def test_metric_formulas_add_and_multiply_several_inputs():
    attributes = {"a": 100, "b": "2k", "c": 0.5}
    metrics = calculate_metrics(attributes, [
        {"key": "total", "formula": "sum", "inputs": ["a", "b", "c"]},
        {"key": "times", "formula": "product", "inputs": ["a", "b", "c"]},
        {"key": "gap", "formula": "sum", "inputs": ["a", "missing"]},
    ])
    assert metrics["total"]["value"] == 2100.5 and metrics["times"]["value"] == 100_000
    assert metrics["gap"]["value"] is None and metrics["gap"]["message"] == "Add missing to calculate"


def test_rfp_formulas_keep_their_results_and_rounding():
    from app.decision_kits import get_decision_kit

    # 1,000,000 x 33.3% x 7.7% = 25,641; / 9,000 = 2.849; / 11 = 2,331.
    bid = calculate_metrics({"contract_value": 1_000_000, "win_probability": 33.3, "margin_pct": 7.7,
                             "pursuit_cost": 9_000, "pursuit_effort_fte_weeks": {"value": 11, "source": "assumed"}},
                            get_decision_kit("rfp_bid")["metrics"])
    assert [bid[key]["value"] for key in ("expected_value", "pursuit_roi", "expected_value_per_fte_week")] == [
        25_641, 2.849, 2_331]
    assert bid["expected_value_per_fte_week"]["inputs_assumed"] == ["pursuit_effort_fte_weeks"]
    vendor = get_decision_kit("rfp_vendor_selection")["metrics"]
    assert calculate_metrics({"tco": 1_200_000}, vendor, context={"lowest_tco": 950_000})["tco_vs_lowest"]["value"] == 250_000
    missing = calculate_metrics({"tco": 1_200_000}, vendor)["tco_vs_lowest"]
    assert missing["value"] is None and missing["message"] == "Add lowest_tco to calculate"
    # A third of the cost is stored to six decimals.
    assert calculate_metrics({"a": 1, "b": 3}, [{"key": "r", "formula": "ratio", "inputs": ["a", "b"]}])["r"]["value"] == 0.333333

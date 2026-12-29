"""Jaspen's arithmetic: the number reader, the metric formulas and the conversation's calculator.

Pure and deterministic. The operations below are the only ones: Decision Kit formulas and the AI's
``calculate`` tool both use them. A formula's result is rounded to six decimals, as stored on scorecards; the
calculator carries full precision from step to step and rounds only what it reports.
"""

from decimal import Context, Decimal, ROUND_HALF_UP, localcontext


def read_number(value):
    """A finite number from a value such as 1200000, "$1,200,000", "120k", "1.2M" or "15%" (as 15), else None."""
    if isinstance(value, bool) or value is None:
        return None
    text = str(value).strip().replace(",", "").replace("$", "")
    if not text:
        return None
    multiplier = Decimal(1)
    if text[-1:].lower() in {"k", "m", "b"}:
        multiplier = {"k": Decimal(1000), "m": Decimal(1000000), "b": Decimal(1000000000)}[text[-1].lower()]
        text = text[:-1]
    text = text.rstrip("%").strip()
    try:
        parsed = Decimal(text) * multiplier
    except (ArithmeticError, ValueError):
        return None
    return parsed if parsed.is_finite() else None


def _product(*values):
    result = Decimal(1)
    for value in values:
        result *= value
    return result


OPERATIONS = {
    "add": lambda *values: sum(values, Decimal(0)),
    "subtract": lambda a, b: a - b,
    "multiply": _product,
    "divide": lambda a, b: a / b,
}


def _number(value):
    value = value.quantize(Decimal("0.000001"), rounding=ROUND_HALF_UP).normalize()
    return int(value) if value == value.to_integral_value() else float(value)


def _formula(operation, *values):
    parsed = [read_number(value) for value in values]
    if any(value is None for value in parsed) or (operation == "divide" and not parsed[1]):
        return None
    return _number(OPERATIONS[operation](*parsed))


def expected_value(value, probability, margin):
    values = [read_number(value), read_number(probability), read_number(margin)]
    if any(item is None for item in values):
        return None
    return _number(values[0] * (values[1] / Decimal(100)) * (values[2] / Decimal(100)))


def ratio(a, b):
    return _formula("divide", a, b)


def per_unit(a, quantity):
    return ratio(a, quantity)


def sum_values(*values):
    return _formula("add", *values)


def product(*values):
    return _formula("multiply", *values)


def difference(a, b):
    return _formula("subtract", a, b)


FORMULAS = {"expected_value": expected_value, "ratio": ratio, "per_unit": per_unit, "sum": sum_values,
            "product": product, "difference": difference}


def attribute_entry(attributes, key):
    entry = (attributes or {}).get(key)
    return entry if isinstance(entry, dict) else {"value": entry} if entry is not None else None


def calculate_metrics(attributes, metric_specs, *, context=None):
    attributes = attributes if isinstance(attributes, dict) else {}
    context = context if isinstance(context, dict) else {}
    results = {}
    for spec in metric_specs or []:
        if not isinstance(spec, dict) or spec.get("formula") not in FORMULAS:
            continue
        input_values, input_trace, assumed, missing = [], {}, [], []
        for input_key in spec.get("inputs") or []:
            if str(input_key).startswith("metric:"):
                ref = str(input_key).split(":", 1)[1]
                entry = results.get(ref)
                value = entry.get("value") if isinstance(entry, dict) else None
                trace = {"value": value, "source": "calculated", "metric": ref}
            elif str(input_key).startswith("context:"):
                ref = str(input_key).split(":", 1)[1]
                raw = context.get(ref)
                trace = raw if isinstance(raw, dict) else {"value": raw, "source": "context"}
                value = trace.get("value")
            else:
                trace = attribute_entry(attributes, input_key) or {"value": None, "source": None}
                value = trace.get("value")
            input_values.append(value)
            input_trace[str(input_key)] = {k: trace.get(k) for k in ("value", "source", "evidence") if trace.get(k) is not None}
            if value in (None, ""):
                missing.append(str(input_key).split(":", 1)[-1])
            if trace.get("source") == "assumed":
                assumed.append(str(input_key))
        value = None if missing else FORMULAS[spec["formula"]](*input_values)
        results[spec["key"]] = {
            "value": value,
            "label": spec.get("label") or spec["key"],
            "formula": spec["formula"],
            "inputs": input_trace,
            "inputs_assumed": assumed,
            "missing_inputs": missing,
            "message": f"Add {missing[0]} to calculate" if missing else None,
        }
    return results


CALCULATE = "calculate"
_MAX_ITEMS = 20
_MAX_LABEL = 80
_MAX_NUMBER_TEXT = 40
_LARGEST = Decimal(10) ** 15
_SMALLEST = Decimal(10) ** -9
# Below this share of its inputs, a sum is only the last-digit residue of a repeating decimal such as one third.
_RESIDUE = Decimal(10) ** -40
CALCULATE_TOOL = {
    "name": CALCULATE,
    "description": (
        "Jaspen's calculator. Use it for every calculation, including a simple difference, total or percentage. "
        "It returns each step's result with the inputs it used. It saves and changes nothing."
    ),
    "input_schema": {
        "type": "object",
        "properties": {
            "inputs": {
                "type": "array",
                "maxItems": _MAX_ITEMS,
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "description": "A unique name, such as 'Year one cost'."},
                        "value": {
                            "type": "string",
                            "description": "The number, such as 1200000, 120k, $1.2M or 15%. 15% is used as 0.15.",
                        },
                    },
                    "required": ["label", "value"],
                    "additionalProperties": False,
                },
            },
            "steps": {
                "type": "array",
                "maxItems": _MAX_ITEMS,
                "description": "Worked in order. A step can use the label of any earlier step.",
                "items": {
                    "type": "object",
                    "properties": {
                        "label": {"type": "string", "description": "A unique name for this result."},
                        "operation": {"type": "string", "enum": list(OPERATIONS)},
                        "of": {
                            "type": "array",
                            "items": {"type": "string"},
                            "minItems": 2,
                            "maxItems": _MAX_ITEMS,
                            "description": ("Labels of inputs or earlier steps. Subtract takes the second from the "
                                            "first; divide divides the first by the second."),
                        },
                        "as_percent": {"type": "boolean", "description": "Report the result as a percentage."},
                    },
                    "required": ["label", "operation", "of"],
                    "additionalProperties": False,
                },
            },
        },
        "required": ["inputs", "steps"],
        "additionalProperties": False,
    },
}


class _CalculationError(ValueError):
    pass


def _reading(value, *, percent=False, exact=False):
    """The number for reading: two decimals, or four significant digits below 1. Also whether that rounded it."""
    shown = value * 100 if percent else value
    if exact or not shown:
        rounded = shown
    else:
        places = 2 if abs(shown) >= 1 else 3 - shown.adjusted()
        rounded = shown.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    text = f"{rounded:,f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text + ("%" if percent else ""), rounded != shown


def _items(tool_input, key):
    items = tool_input.get(key) if isinstance(tool_input, dict) else None
    if not isinstance(items, list) or not items or not all(isinstance(item, dict) for item in items):
        raise _CalculationError(f"Send {key} as a list with at least one entry.")
    if len(items) > _MAX_ITEMS:
        raise _CalculationError(f"Send at most {_MAX_ITEMS} {key} at a time.")
    return items


def _label(value):
    label = " ".join(value.split()) if isinstance(value, str) else ""
    if not label or len(label) > _MAX_LABEL:
        raise _CalculationError(f"Every label must be text of 1 to {_MAX_LABEL} characters.")
    return label


def _within_bounds(value, label):
    if value and not _SMALLEST <= abs(value) <= _LARGEST:
        raise _CalculationError(f"{label} is too large or too small to calculate with.")
    return value


def _input_value(value, label):
    readable = isinstance(value, (str, float, Decimal)) or (type(value) is int and abs(value) <= _LARGEST)
    number = read_number(value) if readable and len(str(value)) <= _MAX_NUMBER_TEXT else None
    if number is None:
        raise _CalculationError(f"{label} is not a number Jaspen can read. Write it like 1200000, 120k, 1.2M or 15%.")
    percent = isinstance(value, str) and value.strip().endswith("%")
    return _within_bounds(number / 100 if percent else number, label), percent


def calculate(tool_input):
    """The ``calculate`` tool: labeled numbers and steps in, each result and the inputs it used out.

    Any request it cannot work out returns a plain error, never an exception or a partial answer.
    """
    try:
        with localcontext(Context(prec=50)):
            known, results = {}, []

            def remember(label, value, reading):
                if label.casefold() in known:
                    raise _CalculationError(f"The label {label} is used twice. Give each number its own label.")
                known[label.casefold()] = (value, {"label": label, "value": reading})

            for item in _items(tool_input, "inputs"):
                label = _label(item.get("label"))
                value, percent = _input_value(item.get("value"), label)
                remember(label, value, _reading(value, percent=percent, exact=True)[0])
            for step in _items(tool_input, "steps"):
                label, operation, names = _label(step.get("label")), step.get("operation"), step.get("of")
                if not isinstance(operation, str) or operation not in OPERATIONS:
                    raise _CalculationError(f"{label} needs an operation: {', '.join(OPERATIONS)}.")
                if not isinstance(names, list) or not 2 <= len(names) <= _MAX_ITEMS:
                    raise _CalculationError(f"{label} needs 2 to {_MAX_ITEMS} labels to work with.")
                if operation in ("subtract", "divide") and len(names) != 2:
                    raise _CalculationError(f"{label} can {operation} only two numbers.")
                used = []
                for name in map(_label, names):
                    if name.casefold() not in known:
                        raise _CalculationError(f"{label} uses {name}, which is not an input or an earlier step.")
                    used.append(known[name.casefold()])
                values = [value for value, _ in used]
                if operation == "divide" and not values[1]:
                    raise _CalculationError(f"{label} cannot be worked out: it divides by zero.")
                value = OPERATIONS[operation](*values)
                if operation in ("add", "subtract") and abs(value) < max(map(abs, values)) * _RESIDUE:
                    value = Decimal(0)
                value = _within_bounds(value, label)
                reading, rounded = _reading(Context(prec=30).plus(value), percent=step.get("as_percent") is True)
                remember(label, value, reading)
                results.append({"label": label, "result": reading, "operation": operation,
                                "inputs": [entry for _, entry in used], **({"rounded": True} if rounded else {})})
    except _CalculationError as exc:
        return {"ok": False, "code": "calculation_error", "error": str(exc)}
    return {"ok": True, "results": results}

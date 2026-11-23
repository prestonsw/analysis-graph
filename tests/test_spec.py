from analysis_graph import parse_source


def test_inputs_and_dict_outputs():
    spec = parse_source(
        "def run(a, b=2, *, c='x'):\n"
        "    if a:\n        return {'left': a}\n"
        "    return {'left': b, 'right': c}\n"
    )
    assert [(p.name, p.has_default) for p in spec.inputs] == [("a", False), ("b", True), ("c", True)]
    assert spec.inputs[1].default_repr == "2"
    assert spec.outputs == ["left", "right"]


def test_declared_outputs_win():
    spec = parse_source("OUTPUTS = ['x', 'y']\ndef run():\n    return 1, 2\n")
    assert spec.outputs == ["x", "y"]


def test_default_output_and_nested_returns_ignored():
    spec = parse_source("def run(v):\n    def helper():\n        return {'no': 1}\n    return v\n")
    assert spec.outputs == ["result"]


def test_errors_are_reported_not_raised():
    assert "SyntaxError" in parse_source("def run(:\n").error
    assert "run" in parse_source("x = 1\n").error

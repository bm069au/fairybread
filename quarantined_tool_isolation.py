"""Restricted, isolated runtime testing for quarantined tool candidates.

This is not a general-purpose sandbox for arbitrary Python.

Only a deliberately small arithmetic language is admitted. The worker
receives a validated expression representation, never downloaded Python
source, bytecode, an import path, or a serialized callable.
"""

import ast
import hashlib
import json
import os
import subprocess
import sys
import tempfile

from quarantined_tool_builder import (
    ToolConstructionError,
    _decode_package,
    _decode_source,
    validate_candidate_contract,
)

MAX_CASES = 32
MAX_EXPRESSION_NODES = 64
MAX_EXPRESSION_DEPTH = 12
MAX_INTEGER_BITS = 128
MAX_WORKER_INPUT = 65536
MAX_WORKER_OUTPUT = 16384
WORKER_TIMEOUT_SECONDS = 5

class IsolationError(ToolConstructionError):
    """A candidate or its trusted test plan failed isolated validation."""

_BINARY_OPERATORS = {
    ast.Add: "add",
    ast.Sub: "sub",
    ast.Mult: "mul",
    ast.FloorDiv: "floordiv",
    ast.Mod: "mod",
}

_UNARY_OPERATORS = {
    ast.UAdd: "positive",
    ast.USub: "negative",
}

def _integer(value):
    if type(value) is not int or value.bit_length() > MAX_INTEGER_BITS:
        raise IsolationError("Expected a bounded integer.")
    return value

def _expression(node, names, budget, depth=0):
    budget[0] -= 1
    if budget[0] < 0 or depth > MAX_EXPRESSION_DEPTH:
        raise IsolationError("Arithmetic expression limit exceeded.")

    if isinstance(node, ast.Constant):
        return ["constant", _integer(node.value)]

    if isinstance(node, ast.Name):
        if not isinstance(node.ctx, ast.Load) or node.id not in names:
            raise IsolationError("Unknown expression parameter.")
        return ["parameter", node.id]

    if isinstance(node, ast.BinOp):
        operator = _BINARY_OPERATORS.get(type(node.op))
        if operator is None:
            raise IsolationError("Unsupported arithmetic operation.")
        return [
            operator,
            _expression(node.left, names, budget, depth + 1),
            _expression(node.right, names, budget, depth + 1),
        ]

    if isinstance(node, ast.UnaryOp):
        operator = _UNARY_OPERATORS.get(type(node.op))
        if operator is None:
            raise IsolationError("Unsupported unary operation.")
        return [
            operator,
            _expression(node.operand, names, budget, depth + 1),
        ]

    raise IsolationError("Candidate is outside the isolated arithmetic subset.")

def _selected_function(raw, digest, candidate_id, entry_point):
    matches = []
    for entry in _decode_package(raw, digest):
        data, text = _decode_source(entry)
        source_digest = hashlib.sha256(data).hexdigest()
        identity = hashlib.sha256(
            (source_digest + ":" + entry_point).encode("ascii")
        ).hexdigest()
        if identity != candidate_id:
            continue

        tree = ast.parse(text, mode="exec")
        matches.extend(
            node for node in tree.body
            if isinstance(node, ast.FunctionDef)
            and node.name == entry_point
        )

    if len(matches) != 1:
        raise IsolationError("Selected function is missing or ambiguous.")
    return matches[0]

def _prepare_function(function):
    body = list(function.body)
    if (
        body
        and isinstance(body[0], ast.Expr)
        and isinstance(body[0].value, ast.Constant)
        and type(body[0].value.value) is str
    ):
        body.pop(0)

    if (
        len(body) != 1
        or not isinstance(body[0], ast.Return)
        or body[0].value is None
    ):
        raise IsolationError("Expected exactly one arithmetic return expression.")

    arguments = function.args
    positional = list(arguments.args)
    keyword_only = list(arguments.kwonlyargs)
    names = [item.arg for item in positional + keyword_only]
    defaults = {}

    offset = len(positional) - len(arguments.defaults)
    for index, default in enumerate(arguments.defaults):
        if not isinstance(default, ast.Constant):
            raise IsolationError("Unsupported positional default.")
        defaults[positional[offset + index].arg] = _integer(default.value)

    for parameter, default in zip(keyword_only, arguments.kw_defaults):
        if default is not None:
            if not isinstance(default, ast.Constant):
                raise IsolationError("Unsupported keyword default.")
            defaults[parameter.arg] = _integer(default.value)

    expression = _expression(
        body[0].value,
        set(names),
        [MAX_EXPRESSION_NODES],
    )
    return names, defaults, expression

def _prepare_cases(cases, names, defaults):
    if type(cases) is not list or not 1 <= len(cases) <= MAX_CASES:
        raise IsolationError("Invalid trusted test case count.")

    prepared = []
    expected = []
    allowed = set(names)

    for case in cases:
        if type(case) is not dict or set(case) != {"arguments", "expected"}:
            raise IsolationError("Invalid trusted test case.")

        supplied = case["arguments"]
        if type(supplied) is not dict or not set(supplied).issubset(allowed):
            raise IsolationError("Unexpected test arguments.")

        arguments = dict(defaults)
        for name, value in supplied.items():
            arguments[name] = _integer(value)

        if set(arguments) != allowed:
            raise IsolationError("Missing required test arguments.")

        prepared.append(arguments)
        expected.append(_integer(case["expected"]))

    return prepared, expected

_WORKER = r"""
import json
import sys

def bounded(value):
    if type(value) is not int or value.bit_length() > 128:
        raise ValueError("Integer limit exceeded")
    return value

def calculate(expression, arguments, depth=0):
    if depth > 12:
        raise ValueError("Expression depth exceeded")

    operation = expression[0]

    if operation == "constant":
        return bounded(expression[1])
    if operation == "parameter":
        return bounded(arguments[expression[1]])

    left = calculate(expression[1], arguments, depth + 1)
    if operation == "positive":
        return bounded(+left)
    if operation == "negative":
        return bounded(-left)

    right = calculate(expression[2], arguments, depth + 1)

    if operation == "add":
        return bounded(left + right)
    if operation == "sub":
        return bounded(left - right)
    if operation == "mul":
        return bounded(left * right)
    if operation == "floordiv":
        return bounded(left // right)
    if operation == "mod":
        return bounded(left % right)

    raise ValueError("Unsupported operation")

try:
    raw = sys.stdin.buffer.read(65537)
    if not raw or len(raw) > 65536:
        raise ValueError("Invalid input size")
    request = json.loads(raw)
    cases = request["cases"]
    if type(cases) is not list or not 1 <= len(cases) <= 32:
        raise ValueError("Invalid test count")
    results = [
        calculate(request["expression"], arguments)
        for arguments in cases
    ]
    sys.stdout.write(json.dumps(results, separators=(",", ":")))
except Exception:
    sys.exit(1)
"""

def _run_worker(expression, cases):
    payload = json.dumps(
        {"expression": expression, "cases": cases},
        separators=(",", ":"),
        allow_nan=False,
    ).encode("ascii")

    if len(payload) > MAX_WORKER_INPUT:
        raise IsolationError("Worker input limit exceeded.")

    environment = {}
    if os.name == "nt":
        for name in ("SYSTEMROOT", "WINDIR"):
            if name in os.environ:
                environment[name] = os.environ[name]

    try:
        with tempfile.TemporaryDirectory(prefix="fairybread-isolation-") as folder:
            completed = subprocess.run(
                [sys.executable, "-I", "-S", "-B", "-c", _WORKER],
                input=payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=folder,
                env=environment,
                timeout=WORKER_TIMEOUT_SECONDS,
                check=False,
                shell=False,
                close_fds=True,
            )
    except subprocess.TimeoutExpired as exc:
        raise IsolationError("Isolated worker timed out.") from exc
    except (OSError, subprocess.SubprocessError) as exc:
        raise IsolationError("Isolated worker could not run.") from exc

    if completed.returncode != 0:
        raise IsolationError("Isolated arithmetic evaluation failed.")

    output = completed.stdout
    if (
        type(output) is not bytes
        or not output
        or len(output) > MAX_WORKER_OUTPUT
    ):
        raise IsolationError("Invalid isolated worker output size.")

    try:
        results = json.loads(output.decode("ascii"))
    except (ValueError, UnicodeError, RecursionError) as exc:
        raise IsolationError("Malformed isolated worker output.") from exc

    if type(results) is not list or len(results) != len(cases):
        raise IsolationError("Unexpected isolated result count.")

    return [_integer(value) for value in results]

def validate_isolated_candidate(
    raw,
    expected_sha256,
    *,
    candidate_id,
    expected_entry_point,
    expected_parameters,
    test_cases,
):
    """Check trusted vectors using isolated restricted-expression evaluation.

    The caller supplies the trusted digest, identity, parameter contract,
    and expected results. None of these are read from downloaded metadata.

    A pass validates only the supported arithmetic semantics. It does not
    establish that arbitrary Python is safe to import or execute.
    """
    validate_candidate_contract(
        raw,
        expected_sha256,
        candidate_id=candidate_id,
        expected_entry_point=expected_entry_point,
        expected_parameters=expected_parameters,
    )

    function = _selected_function(
        raw,
        expected_sha256,
        candidate_id,
        expected_entry_point,
    )
    names, defaults, expression = _prepare_function(function)
    cases, expected = _prepare_cases(test_cases, names, defaults)
    actual = _run_worker(expression, cases)

    if actual != expected:
        raise IsolationError("Isolated results do not match trusted expectations.")

    return {
        "schema_version": 1,
        "package_sha256": expected_sha256,
        "candidate_id": candidate_id,
        "entry_point": expected_entry_point,
        "state": "quarantined",
        "runtime_validation": "passed",
        "validation_scope": "restricted_integer_expression_v1",
        "native_python_execution": False,
        "test_case_count": len(cases),
        "security_review": "pending",
        "build_approved": False,
        "execution_approved": False,
        "registration_approved": False,
    }
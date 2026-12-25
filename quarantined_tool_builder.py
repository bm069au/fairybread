"""Non-executing construction of quarantined Python tool candidates."""

import ast
import base64
import binascii
import hashlib
import hmac
import json
import re

MAX_PACKAGE_BYTES = 2 * 1024 * 1024
MAX_SOURCE_BYTES = 128 * 1024
MAX_TOTAL_SOURCE_BYTES = 512 * 1024
MAX_SOURCE_FILES = 32
MAX_AST_NODES = 5000
MAX_FUNCTIONS = 32
MAX_PARAMETERS = 16

_DIGEST = re.compile(r"[0-9a-f]{64}")
_IDENTIFIER = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,63}")

class ToolConstructionError(ValueError):
    """A quarantined candidate failed construction requirements."""

def _unique_object(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise ToolConstructionError("Duplicate JSON field.")
        result[name] = value
    return result

def _decode_package(raw, expected_sha256):
    if not isinstance(raw, bytes):
        raise ToolConstructionError("Package must be bytes.")
    if not raw or len(raw) > MAX_PACKAGE_BYTES:
        raise ToolConstructionError("Invalid package size.")
    if not isinstance(expected_sha256, str):
        raise ToolConstructionError("Missing trusted package digest.")
    if not _DIGEST.fullmatch(expected_sha256):
        raise ToolConstructionError("Invalid package digest.")

    actual = hashlib.sha256(raw).hexdigest()
    if not hmac.compare_digest(actual, expected_sha256):
        raise ToolConstructionError("Package integrity mismatch.")

    try:
        package = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=_unique_object,
        )
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ToolConstructionError("Malformed source package.") from exc

    if not isinstance(package, dict):
        raise ToolConstructionError("Invalid package structure.")
    if package.get("security_review") != "pending":
        raise ToolConstructionError("Expected pending security review.")

    sources = package.get("sources")
    if not isinstance(sources, list):
        raise ToolConstructionError("Missing source collection.")
    if not 1 <= len(sources) <= MAX_SOURCE_FILES:
        raise ToolConstructionError("Invalid source count.")
    return sources

def _decode_source(entry):
    if not isinstance(entry, dict):
        raise ToolConstructionError("Invalid source entry.")

    encoded = entry.get("source_base64")
    if not isinstance(encoded, str) or not encoded:
        raise ToolConstructionError("Missing encoded source.")

    encoded_limit = 4 * ((MAX_SOURCE_BYTES + 2) // 3)
    if len(encoded) > encoded_limit:
        raise ToolConstructionError("Encoded source exceeds limit.")

    try:
        data = base64.b64decode(encoded, validate=True)
        text = data.decode("utf-8")
    except (ValueError, UnicodeError, binascii.Error) as exc:
        raise ToolConstructionError("Invalid source encoding.") from exc

    if not data or len(data) > MAX_SOURCE_BYTES:
        raise ToolConstructionError("Invalid source size.")
    if "\x00" in text:
        raise ToolConstructionError("Null bytes in source.")

    return data, text

def _function_descriptor(node, source_digest):
    if not _IDENTIFIER.fullmatch(node.name):
        raise ToolConstructionError("Unsupported function identifier.")
    if node.decorator_list:
        raise ToolConstructionError("Decorated entry points unsupported.")

    arguments = node.args
    if (
        arguments.vararg is not None
        or arguments.kwarg is not None
        or arguments.posonlyargs
    ):
        raise ToolConstructionError("Unsupported function signature.")

    positional = list(arguments.args)
    keyword_only = list(arguments.kwonlyargs)
    parameters = positional + keyword_only

    if len(parameters) > MAX_PARAMETERS:
        raise ToolConstructionError("Too many parameters.")

    required_count = len(positional) - len(arguments.defaults)
    fields = []

    for index, parameter in enumerate(parameters):
        name = parameter.arg
        if not _IDENTIFIER.fullmatch(name):
            raise ToolConstructionError("Unsupported parameter identifier.")

        if index < len(positional):
            required = index < required_count
        else:
            offset = index - len(positional)
            required = arguments.kw_defaults[offset] is None

        fields.append({
            "name": name,
            "required": required,
            "keyword_only": index >= len(positional),
        })

    identity = hashlib.sha256(
        (source_digest + ":" + node.name).encode("ascii")
    ).hexdigest()

    return {
        "candidate_id": identity,
        "entry_point": node.name,
        "source_sha256": source_digest,
        "parameters": fields,
        "state": "quarantined",
        "build_approved": False,
        "execution_approved": False,
        "registration_approved": False,
    }

def construct_candidates(raw, expected_sha256):
    """Construct inert descriptors without importing or executing source.

    The expected digest must come from the trusted discovery record,
    not from metadata supplied inside the downloaded package.

    Static inspection is not a security review or execution test.
    """
    sources = _decode_package(raw, expected_sha256)
    candidates = []
    seen = set()
    total_bytes = 0
    total_nodes = 0

    for entry in sources:
        data, text = _decode_source(entry)
        total_bytes += len(data)
        if total_bytes > MAX_TOTAL_SOURCE_BYTES:
            raise ToolConstructionError("Combined source limit exceeded.")

        source_digest = hashlib.sha256(data).hexdigest()

        try:
            tree = ast.parse(text, mode="exec")
        except (SyntaxError, ValueError, RecursionError) as exc:
            raise ToolConstructionError("Invalid Python source.") from exc

        for unused in ast.walk(tree):
            total_nodes += 1
            if total_nodes > MAX_AST_NODES:
                raise ToolConstructionError("AST complexity limit exceeded.")

        local_names = set()
        for node in tree.body:
            if not isinstance(node, ast.FunctionDef):
                continue
            if node.name.startswith("_"):
                continue
            if node.name in local_names:
                raise ToolConstructionError("Ambiguous function definition.")

            local_names.add(node.name)
            descriptor = _function_descriptor(node, source_digest)
            identifier = descriptor["candidate_id"]

            if identifier in seen:
                raise ToolConstructionError("Duplicate candidate identity.")

            seen.add(identifier)
            candidates.append(descriptor)

            if len(candidates) > MAX_FUNCTIONS:
                raise ToolConstructionError("Candidate limit exceeded.")

    if not candidates:
        raise ToolConstructionError("No supported public entry points.")

    return {
        "schema_version": 1,
        "package_sha256": expected_sha256,
        "state": "quarantined",
        "static_validation": "passed",
        "runtime_validation": "not_run",
        "security_review": "pending",
        "build_approved": False,
        "execution_approved": False,
        "registration_approved": False,
        "candidate_count": len(candidates),
        "candidates": candidates,
    }

def _validate_contract_module(tree):
    """Reject module-level behavior outside the supported static contract."""
    for index, node in enumerate(tree.body):
        if (
            index == 0
            and isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
        ):
            continue

        if not isinstance(node, ast.FunctionDef):
            raise ToolConstructionError(
                "Contract validation requires a function-only module."
            )

        if node.decorator_list or getattr(node, "type_params", ()):
            raise ToolConstructionError(
                "Decorated or generic functions are unsupported."
            )

        arguments = node.args
        parameters = (
            list(arguments.posonlyargs)
            + list(arguments.args)
            + list(arguments.kwonlyargs)
        )
        if arguments.vararg is not None:
            parameters.append(arguments.vararg)
        if arguments.kwarg is not None:
            parameters.append(arguments.kwarg)

        annotations = [
            parameter.annotation for parameter in parameters
        ] + [node.returns]

        for annotation in annotations:
            if annotation is None:
                continue
            if isinstance(annotation, ast.Name):
                if annotation.id in {
                    "str", "int", "float", "bool", "bytes",
                    "list", "dict", "tuple", "set", "object",
                }:
                    continue
            if isinstance(annotation, ast.Constant):
                if annotation.value is None:
                    continue
                if isinstance(annotation.value, str):
                    continue
            raise ToolConstructionError(
                "Unsupported definition-time annotation."
            )

        defaults = list(arguments.defaults) + [
            item for item in arguments.kw_defaults if item is not None
        ]
        for default in defaults:
            if not isinstance(default, ast.Constant):
                raise ToolConstructionError(
                    "Only constant parameter defaults are supported."
                )
            if type(default.value) not in (
                str, int, float, bool, bytes, type(None)
            ):
                raise ToolConstructionError(
                    "Unsupported parameter default."
                )

def _validate_expected_parameters(expected_parameters):
    """Validate a trusted, ordered parameter contract."""
    if not isinstance(expected_parameters, list):
        raise ToolConstructionError("Expected a parameter contract list.")
    if len(expected_parameters) > MAX_PARAMETERS:
        raise ToolConstructionError("Parameter contract exceeds limit.")

    names = set()
    keyword_only_seen = False
    for field in expected_parameters:
        if not isinstance(field, dict):
            raise ToolConstructionError("Invalid contract parameter.")
        if set(field) != {"name", "required", "keyword_only"}:
            raise ToolConstructionError("Invalid contract parameter fields.")

        name = field["name"]
        if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
            raise ToolConstructionError("Invalid contract parameter name.")
        if name in names:
            raise ToolConstructionError("Duplicate contract parameter.")
        names.add(name)

        if type(field["required"]) is not bool:
            raise ToolConstructionError("Invalid required parameter flag.")
        if type(field["keyword_only"]) is not bool:
            raise ToolConstructionError("Invalid keyword-only flag.")

        if field["keyword_only"]:
            keyword_only_seen = True
        elif keyword_only_seen:
            raise ToolConstructionError("Invalid contract parameter order.")

def validate_candidate_contract(
    raw,
    expected_sha256,
    *,
    candidate_id,
    expected_entry_point,
    expected_parameters,
):
    """Compile and check a selected candidate without executing its source.

    The package digest, candidate identity and expected callable contract
    must come from trusted caller-controlled records. Downloaded metadata
    cannot supply its own approval or substitute its own requirements.

    Compilation is not an execution sandbox or a security review.
    """
    if not isinstance(candidate_id, str) or not _DIGEST.fullmatch(candidate_id):
        raise ToolConstructionError("Invalid selected candidate identity.")
    if (
        not isinstance(expected_entry_point, str)
        or not _IDENTIFIER.fullmatch(expected_entry_point)
    ):
        raise ToolConstructionError("Invalid expected entry point.")

    _validate_expected_parameters(expected_parameters)
    report = construct_candidates(raw, expected_sha256)
    selected = [
        item for item in report["candidates"]
        if hmac.compare_digest(item["candidate_id"], candidate_id)
    ]

    if len(selected) != 1:
        raise ToolConstructionError("Selected candidate was not found.")

    candidate = selected[0]
    if candidate["entry_point"] != expected_entry_point:
        raise ToolConstructionError("Entry point contract mismatch.")
    if candidate["parameters"] != expected_parameters:
        raise ToolConstructionError("Parameter contract mismatch.")

    matching_sources = []
    for entry in _decode_package(raw, expected_sha256):
        data, text = _decode_source(entry)
        digest = hashlib.sha256(data).hexdigest()
        if hmac.compare_digest(digest, candidate["source_sha256"]):
            matching_sources.append(text)

    if len(matching_sources) != 1:
        raise ToolConstructionError("Candidate source is missing or ambiguous.")

    text = matching_sources[0]
    try:
        tree = ast.parse(text, filename="<quarantined-tool>", mode="exec")
        _validate_contract_module(tree)
        compile(
            tree,
            "<quarantined-tool>",
            "exec",
            dont_inherit=True,
            optimize=0,
        )
    except ToolConstructionError:
        raise
    except (SyntaxError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        raise ToolConstructionError(
            "Candidate compilation failed."
        ) from exc

    return {
        "schema_version": 1,
        "package_sha256": expected_sha256,
        "candidate_id": candidate["candidate_id"],
        "source_sha256": candidate["source_sha256"],
        "entry_point": candidate["entry_point"],
        "parameters": [dict(field) for field in candidate["parameters"]],
        "state": "quarantined",
        "static_validation": "passed",
        "compilation": "passed",
        "contract_validation": "passed",
        "runtime_validation": "not_run",
        "security_review": "pending",
        "build_approved": False,
        "execution_approved": False,
        "registration_approved": False,
    }

def compact_candidate_index(report):
    """Return bounded identifiers without exposing downloaded source."""
    if not isinstance(report, dict):
        raise ToolConstructionError("Invalid construction report.")
    if report.get("state") != "quarantined":
        raise ToolConstructionError("Expected quarantined report.")

    candidates = report.get("candidates")
    if not isinstance(candidates, list):
        raise ToolConstructionError("Invalid candidate collection.")
    if not 1 <= len(candidates) <= MAX_FUNCTIONS:
        raise ToolConstructionError("Invalid candidate count.")

    result = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            raise ToolConstructionError("Invalid candidate descriptor.")

        identifier = candidate.get("candidate_id")
        name = candidate.get("entry_point")

        if not isinstance(identifier, str) or not _DIGEST.fullmatch(identifier):
            raise ToolConstructionError("Invalid candidate identity.")
        if not isinstance(name, str) or not _IDENTIFIER.fullmatch(name):
            raise ToolConstructionError("Invalid entry point.")

        result.append({
            "candidate_id": identifier,
            "entry_point": name,
            "state": "quarantined",
            "execution_approved": False,
        })

    return result
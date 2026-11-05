"""Validate local API contracts and typed request templates without network access."""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
from typing import Any
from urllib.parse import unquote, urlparse

from jsonschema import Draft202012Validator
from openapi_spec_validator import OpenAPIV31SpecValidator
from referencing import Registry


METHODS = frozenset({"get", "put", "post", "delete", "options", "head", "patch", "trace"})
PLACEHOLDER = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")
SYNTHETIC_VALUES = {"string": "synthetic", "integer": 1, "number": 1.0, "boolean": True}


@dataclass
class ValidationReport:
    operations: int = 0
    catalog_requests: int = 0
    client_endpoints: int = 0
    errors: list[str] = field(default_factory=list)


def read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise ValueError(f"Cannot read JSON file {path}: {error}") from error


def resolve_pointer(document: Any, reference: str) -> Any:
    """Resolve document-local JSON Pointers without loading remote resources."""
    if not isinstance(reference, str) or not reference.startswith("#"):
        raise ValueError(f"External reference {reference!r} is unsupported")
    pointer = unquote(reference[1:])
    if not pointer:
        return document
    if not pointer.startswith("/"):
        raise ValueError(f"Reference {reference!r} must be a local JSON Pointer")
    value = document
    try:
        for encoded in pointer[1:].split("/"):
            if re.search(r"~(?![01])", encoded):
                raise ValueError("invalid JSON Pointer escape")
            token = encoded.replace("~1", "/").replace("~0", "~")
            if isinstance(value, list):
                if not re.fullmatch(r"0|[1-9][0-9]*", token):
                    raise ValueError("invalid array index")
                value = value[int(token)]
            else:
                value = value[token]
    except (KeyError, IndexError, TypeError, ValueError) as error:
        raise ValueError(f"Broken reference {reference!r}") from error
    return value


def check_references(document: Any) -> None:
    pending = [document]
    while pending:
        value = pending.pop()
        if isinstance(value, dict):
            for key, child in value.items():
                if key in {"$ref", "$dynamicRef"}:
                    resolve_pointer(document, child)
                pending.append(child)
        elif isinstance(value, list):
            pending.extend(value)


def resolve_object(document: dict, value: Any) -> dict:
    seen = set()
    while isinstance(value, dict) and "$ref" in value:
        reference = value["$ref"]
        if reference in seen:
            raise ValueError(f"Circular reference object {reference!r}")
        seen.add(reference)
        value = resolve_pointer(document, reference)
    if not isinstance(value, dict):
        raise ValueError("Expected an OpenAPI object")
    return value


def materialize(value: Any, variables: dict) -> Any:
    """Use synthetic typed values to check templates; never resolve credentials."""
    if isinstance(value, dict):
        return {key: materialize(child, variables) for key, child in value.items()}
    if isinstance(value, list):
        return [materialize(child, variables) for child in value]
    if isinstance(value, str) and "${" in value:
        match = PLACEHOLDER.fullmatch(value)
        if not match:
            raise ValueError("Placeholders must occupy the whole JSON value")
        name = match[1]
        if name not in variables:
            raise ValueError(f"Undeclared template variable {name}")
        return SYNTHETIC_VALUES[variables[name]["type"]]
    return value


def check_request(spec: dict, path_item: dict, operation: dict, entry: dict, validator) -> None:
    parameters = {}
    for value in [*path_item.get("parameters", []), *operation.get("parameters", [])]:
        parameter = resolve_object(spec, value)
        name = parameter["name"].lower() if parameter["in"] == "header" else parameter["name"]
        parameters[(parameter["in"], name)] = parameter
    sections = {"path": entry["pathValues"], "query": entry["query"],
                "header": {key.lower(): value for key, value in entry["headers"].items()}}
    security = spec.get("components", {}).get("securitySchemes", {})
    allowed_headers = {"accept", "content-type"}
    allowed_query = set()
    for value in security.values():
        scheme = resolve_object(spec, value)
        if scheme.get("type") == "apiKey":
            if scheme["in"] == "header":
                allowed_headers.add(scheme["name"].lower())
            elif scheme["in"] == "query":
                allowed_query.add(scheme["name"])
    for location, values in sections.items():
        for name, value in values.items():
            parameter = parameters.get((location, name))
            if parameter:
                validator.evolve(schema=parameter["schema"]).validate(value)
            elif not (location == "header" and name in allowed_headers or
                      location == "query" and name in allowed_query):
                raise ValueError(f"Undocumented {location} parameter {name!r}")
    for (location, name), parameter in parameters.items():
        if parameter.get("required") and name not in sections.get(location, {}):
            raise ValueError(f"Missing required {location} parameter {name!r}")
    path_names = set(re.findall(r"\{([^{}]+)\}", entry["path"]))
    if set(entry["pathValues"]) != path_names:
        raise ValueError("pathValues must match the path placeholders exactly")
    body = entry["body"]
    if "requestBody" in operation:
        request_body = resolve_object(spec, operation["requestBody"])
        if body is None:
            raise ValueError("A body template is required for a documented requestBody")
        schema = request_body["content"]["application/json"]["schema"]
        validator.evolve(schema=schema).validate(body)
    elif body is not None:
        raise ValueError("A body template was supplied without a documented requestBody")


def check_catalog(root: Path, spec: dict, operations: dict, report: ValidationReport) -> None:
    catalog = read_json(root / "catalog.json")
    if catalog.get("spec") != "openapi.json" or not isinstance(catalog.get("operations"), list):
        raise ValueError("catalog.json needs spec=openapi.json and an operations array")
    variables = catalog.get("variables")
    if not isinstance(variables, dict):
        raise ValueError("catalog.json needs a variables object")
    for name, definition in variables.items():
        if not re.fullmatch(r"[A-Z][A-Z0-9_]*", name) or not isinstance(definition, dict) or definition.get("type") not in SYNTHETIC_VALUES:
            raise ValueError(f"Invalid variable declaration {name!r}")
    validator = Draft202012Validator(spec, registry=Registry())
    covered = set()
    for index, template in enumerate(catalog["operations"], 1):
        label = f"Catalog request {index}"
        try:
            key = (template["method"], template["path"])
            if key not in operations:
                raise ValueError("No matching documented operation")
            operation = operations[key]
            label = f"Catalog request {template['operationId']}"
            if template["operationId"] != operation["operationId"]:
                raise ValueError("operationId must match the specification")
            if key in covered:
                raise ValueError("Duplicate catalog operation")
            path_item = resolve_object(spec, spec["paths"][key[1]])
            servers = operation.get("servers", path_item.get("servers", spec.get("servers", [{"url": "/"}])))
            if template["server"] not in [server["url"] for server in servers]:
                raise ValueError("server does not match the specification")
            for section in ("query", "headers", "pathValues"):
                if not isinstance(template.get(section), dict):
                    raise ValueError(f"{section} must be an object")
            if "body" not in template or "bodyFile" in template or "sample" in template:
                raise ValueError("Use inline body templates without capture file references")
            entry = materialize(template, variables)
            check_request(spec, path_item, operation, entry, validator)
            covered.add(key)
            report.catalog_requests += 1
        except Exception as error:
            report.errors.append(f"{label}: {getattr(error, 'message', str(error))}")
    for method, path in sorted(operations.keys() - covered):
        report.errors.append(f"{method.upper()} {path}: no valid catalog request")


def check_client_contracts(root: Path, operations: dict, report: ValidationReport) -> None:
    client = read_json(root / "client-contracts.json")
    if client.get("schemaVersion") != 2 or not isinstance(client.get("endpoints"), list):
        raise ValueError("client-contracts.json needs schemaVersion=2 and an endpoints array")
    if client.get("observedOpenApi") != "openapi.json" or client.get("observedCatalog") != "catalog.json":
        raise ValueError("Client manifest links must point to openapi.json and catalog.json")
    known = {operation["operationId"]: (method, path) for (method, path), operation in operations.items()}
    seen = set()
    for endpoint in client["endpoints"]:
        name = endpoint["id"]
        if not isinstance(name, str) or not name or name in seen:
            raise ValueError("Client endpoint IDs must be nonempty and unique")
        seen.add(name)
        if endpoint["method"].lower() not in METHODS or not endpoint["path"].startswith("/"):
            raise ValueError(f"Invalid client endpoint method/path: {name}")
        if urlparse(endpoint["host"]).scheme != "https" or not urlparse(endpoint["host"]).netloc:
            raise ValueError(f"Invalid client endpoint host: {name}")
        basis = endpoint.get("contractBasis")
        if basis not in {"standalone_replayed", "public_client_source_only", "unauthenticated_rejected"}:
            raise ValueError(f"Missing or invalid client contract basis: {name}")
        if basis == "standalone_replayed" and known.get(name) != (endpoint["method"].lower(), endpoint["path"]):
            raise ValueError(f"Replayed client endpoint does not match OpenAPI: {name}")
        report.client_endpoints += 1


def validate_project(root: Path) -> ValidationReport:
    root = root.resolve()
    report = ValidationReport()
    try:
        spec = read_json(root / "openapi.json")
        if not isinstance(spec, dict) or spec.get("openapi") != "3.1.0":
            raise ValueError("openapi.json must be an OpenAPI 3.1.0 object")
        # Reject remote references before a validation library can resolve them.
        check_references(spec)
        OpenAPIV31SpecValidator(spec).validate()
        operations = {}
        for path, value in spec["paths"].items():
            path_item = resolve_object(spec, value)
            for method in METHODS & path_item.keys():
                operations[(method, path)] = resolve_object(spec, path_item[method])
        if not operations:
            raise ValueError("No documented operations")
        report.operations = len(operations)
        check_catalog(root, spec, operations, report)
        check_client_contracts(root, operations, report)
    except Exception as error:
        report.errors.append(f"Contract validation failed: {getattr(error, 'message', str(error))}")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1], help="Contract project directory")
    report = validate_project(parser.parse_args().root)
    if report.errors:
        print(f"FAIL: {len(report.errors)} contract validation error(s)")
        for error in report.errors:
            print(f"- {error}")
        return 1
    print(f"PASS: OpenAPI 3.1.0, local references, {report.operations} operations, "
          f"{report.catalog_requests} typed request templates, {report.client_endpoints} client endpoints")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

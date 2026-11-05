"""Inspect one API contract or request template offline using only the standard library."""

from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[1]
METHODS = {"get", "put", "post", "delete", "options", "head", "patch", "trace"}


def read(relative: str, root: Path = ROOT):
    return json.loads((root / relative).read_text(encoding="utf-8-sig"))


def operation_document(spec: dict, entry: dict) -> dict:
    """Keep inherited routing/security and the selected operation's component closure."""
    path, method = entry["path"], entry["method"]
    path_item = spec["paths"][path]
    selected = {key: copy.deepcopy(value) for key, value in path_item.items()
                if key not in METHODS or key == method}
    result = {key: copy.deepcopy(spec[key]) for key in
              ("openapi", "info", "servers", "security", "jsonSchemaDialect") if key in spec}
    result["paths"] = {path: selected}
    result["components"] = {}
    for requirement in [*spec.get("security", []), *selected[method].get("security", [])]:
        for name in requirement:
            result["components"].setdefault("securitySchemes", {})[name] = copy.deepcopy(spec["components"]["securitySchemes"][name])
    pending = [result]
    seen = set()
    while pending:
        value = pending.pop()
        if isinstance(value, list):
            pending.extend(value)
        elif isinstance(value, dict):
            reference = value.get("$ref")
            if reference and reference not in seen:
                parts = reference.split("/")
                if len(parts) != 4 or parts[:2] != ["#", "components"]:
                    raise ValueError(f"Unsupported component reference: {reference}")
                category, name = (part.replace("~1", "/").replace("~0", "~") for part in parts[2:])
                component = copy.deepcopy(spec["components"][category][name])
                result["components"].setdefault(category, {})[name] = component
                seen.add(reference)
                pending.append(component)
            pending.extend(list(value.values()))
    return result


def request_template(catalog: dict, entry: dict) -> dict:
    result = {key: copy.deepcopy(entry[key]) for key in
              ("operationId", "method", "server", "path", "pathValues", "query", "headers", "body", "contractBasis", "notes")}
    names = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)\}", json.dumps(result)))
    result["variables"] = {name: catalog["variables"][name] for name in sorted(names)}
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", nargs="?", help="Operation ID; omitted to list the catalog")
    parser.add_argument("--request", action="store_true", help="Emit the request template with typed placeholders")
    parser.add_argument("--root", type=Path, default=ROOT, help="Contract project directory")
    args = parser.parse_args()
    catalog = read("catalog.json", args.root)
    if not args.operation:
        if args.request:
            parser.error("An operation ID is required with --request")
        for item in catalog["operations"]:
            print(f"{item['operationId']:<24} {item['summary']}")
        return 0
    entry = next((item for item in catalog["operations"] if item["operationId"] == args.operation), None)
    if entry is None:
        parser.error(f"Unknown operation {args.operation!r}; run without an operation to list valid IDs")
    output = request_template(catalog, entry) if args.request else operation_document(read("openapi.json", args.root), entry)
    print(json.dumps(output, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

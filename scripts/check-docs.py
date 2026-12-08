#!/usr/bin/env python3
import os
import re
import sys
from pathlib import Path

ROOT = Path(os.environ["REPO_ROOT"])
MODULES_SRC = ROOT / os.environ["CUSTOM_MODULES_DIR"]
DOCS = ROOT / os.environ["DOCS_DIR"]
DOCS_MODULES = ROOT / os.environ["DOCS_MODULES_DIR"]
DOCS_ENDPOINTS = ROOT / os.environ["DOCS_ENDPOINTS_DIR"]

STRICT = "--strict" in sys.argv
ONLY = sys.argv[sys.argv.index("--only") + 1] if "--only" in sys.argv else None
if ONLY not in (None, "modules", "endpoints", "links"):
    print("usage: check-docs.sh [--strict] [--only modules|endpoints|links]", file=sys.stderr)
    sys.exit(2)

errors = []
warnings = []


def rel(path):
    return str(path.relative_to(ROOT))


def error(message):
    errors.append(message)


def warn(message):
    warnings.append(message)


def read(path):
    return path.read_text(encoding="utf-8", errors="replace")


def headings(text):
    return {m.group(1).strip() for m in re.finditer(r"^##\s+(.+?)\s*$", text, re.M)}


def register_rows(register, target_pattern):
    if not register.is_file():
        return set()
    return set(re.findall(target_pattern, read(register)))


def source_modules():
    found = {}
    if not MODULES_SRC.is_dir():
        return found
    for info in MODULES_SRC.rglob("*.info.yml"):
        if "tests" in info.relative_to(MODULES_SRC).parts or "node_modules" in info.parts:
            continue
        found[info.name[: -len(".info.yml")]] = info.parent
    return found


def permission_names(permissions_file):
    names = []
    for line in read(permissions_file).splitlines():
        match = re.match(r"""^(['"]?)([^\s#'"][^'"]*?)\1:\s*$""", line)
        if match and match.group(2) != "permission_callbacks":
            names.append(match.group(2))
    return names


def check_modules():
    if not DOCS_MODULES.is_dir():
        error(f"{rel(DOCS_MODULES)} does not exist")
        return
    register = DOCS_MODULES / "README.md"
    if not register.is_file():
        error(f"{rel(register)} (the module register) does not exist")
    rows = register_rows(register, r"\]\(([A-Za-z0-9_./-]+?)\.md\)")
    modules = source_modules()

    for name, directory in sorted(modules.items()):
        single = DOCS_MODULES / f"{name}.md"
        split_index = DOCS_MODULES / name / "README.md"
        if not single.is_file():
            error(f"module {name}: no documentation file {rel(single)}")
            continue
        if name not in rows:
            error(f"module {name}: no row in {rel(register)}")
        if split_index.is_file():
            index_text = read(split_index)
            required = {"Purpose", "Depends on", "Topics"}
            missing = required - headings(index_text)
            if missing:
                error(f"module {name}: {rel(split_index)} lacks section(s): {', '.join(sorted(missing))}")
            if "Topics" not in headings(read(single)):
                error(f"module {name}: root pointer {rel(single)} lacks the Topics section")
            for topic in re.findall(r"\]\(([^)#\s]+\.md)\)", index_text):
                if not (split_index.parent / topic).is_file():
                    error(f"module {name}: topic file {topic} listed in {rel(split_index)} does not exist")
            doc_text = index_text
        else:
            doc_text = read(single)
            missing = {"Purpose", "Provides", "Depends on"} - headings(doc_text)
            if missing:
                error(f"module {name}: {rel(single)} lacks section(s): {', '.join(sorted(missing))}")
        permissions_file = directory / f"{name}.permissions.yml"
        if permissions_file.is_file():
            names = permission_names(permissions_file)
            if names and "Permissions" not in headings(doc_text):
                error(f"module {name}: defines permissions but its doc has no Permissions section")
            for permission in names:
                if permission not in doc_text:
                    error(f"module {name}: permission '{permission}' is not documented")

    documented = {p.stem for p in DOCS_MODULES.glob("*.md") if not p.name.startswith("_") and p.name != "README.md"}
    for name in sorted(documented - set(modules)):
        warn(f"{rel(DOCS_MODULES / (name + '.md'))} documents '{name}', which is not a module under {os.environ['CUSTOM_MODULES_DIR']}")
    for name in sorted(rows - {n for n in rows if n in modules} - documented):
        warn(f"{rel(register)} lists '{name}', which has no documentation file")
    if not (DOCS_MODULES / "_template.md").is_file():
        warn(f"{rel(DOCS_MODULES / '_template.md')} is missing (run init-project.sh)")


def check_endpoints():
    if not DOCS_ENDPOINTS.is_dir():
        error(f"{rel(DOCS_ENDPOINTS)} does not exist")
        return
    register = DOCS_ENDPOINTS / "README.md"
    if not register.is_file():
        error(f"{rel(register)} (the endpoint register) does not exist")
    rows = register_rows(register, r"\]\(([A-Za-z0-9_./-]+?)\.md\)")
    required = {"Kind", "Purpose", "Behavior not visible in a schema", "Schema"}

    endpoint_files = sorted(p for p in DOCS_ENDPOINTS.glob("*.md") if not p.name.startswith("_") and p.name != "README.md")
    for path in endpoint_files:
        name = path.stem
        text = read(path)
        missing = required - headings(text)
        if re.match(r"#\s+\S", text) is None:
            error(f"{rel(path)}: no level-1 title")
        if missing:
            error(f"{rel(path)}: lacks section(s): {', '.join(sorted(missing))}")
        if name not in rows:
            error(f"{rel(path)}: no row in {rel(register)}")
        kind_match = re.search(r"^##\s+Kind\s*\n+\s*(?:<!--.*?-->\s*)?([^\n]+)", text, re.M | re.S)
        kind = kind_match.group(1).strip().lower() if kind_match else ""
        openapi = DOCS_ENDPOINTS / f"{name}.openapi.yaml"
        if kind.startswith("custom") and not openapi.is_file():
            error(f"{rel(path)}: custom endpoint without {rel(openapi)}")
        if kind and not (kind.startswith("custom") or kind.startswith("json:api")):
            error(f"{rel(path)}: Kind must be 'Custom' or 'JSON:API', found '{kind_match.group(1).strip()}'")
        if kind.startswith("json:api") and not openapi.is_file():
            warn(f"{rel(path)}: JSON:API resource without {rel(openapi)} (required only when the front end contacts it directly)")

    for openapi in sorted(DOCS_ENDPOINTS.glob("*.openapi.yaml")):
        if openapi.name.startswith("_"):
            continue
        text = read(openapi)
        if not re.search(r"^openapi:\s*\S", text, re.M) or not re.search(r"^paths:", text, re.M):
            error(f"{rel(openapi)}: not an OpenAPI document (needs top-level 'openapi:' and 'paths:')")
        if not (DOCS_ENDPOINTS / openapi.name.replace(".openapi.yaml", ".md")).is_file():
            error(f"{rel(openapi)}: no matching endpoint documentation file")
    for name in sorted(rows - {p.stem for p in endpoint_files}):
        warn(f"{rel(register)} lists '{name}', which has no documentation file")
    for template in ("_template.md", "_template.openapi.yaml"):
        if not (DOCS_ENDPOINTS / template).is_file():
            warn(f"{rel(DOCS_ENDPOINTS / template)} is missing (run init-project.sh)")


def check_links():
    if not DOCS.is_dir():
        error(f"{rel(DOCS)} does not exist")
        return
    link = re.compile(r"(?<!!)\[[^\]]*\]\(([^)\s]+)\)")
    for path in sorted(DOCS.rglob("*.md")):
        if path.name.startswith("_template"):
            continue
        in_fence = False
        for number, line in enumerate(read(path).splitlines(), 1):
            if line.lstrip().startswith("```"):
                in_fence = not in_fence
            if in_fence:
                continue
            for target in link.findall(line):
                if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
                    continue
                file_part = target.split("#", 1)[0]
                if file_part and not (path.parent / file_part).exists():
                    error(f"{rel(path)}:{number}: broken link '{target}'")


if ONLY in (None, "modules"):
    check_modules()
if ONLY in (None, "endpoints"):
    check_endpoints()
if ONLY in (None, "links"):
    check_links()

for message in errors:
    print(f"ERROR: {message}")
for message in warnings:
    print(f"WARN: {message}")
failed = bool(errors) or (STRICT and bool(warnings))
print(f"{'FAIL' if failed else 'OK'}: {len(errors)} error(s), {len(warnings)} warning(s)")
sys.exit(1 if failed else 0)

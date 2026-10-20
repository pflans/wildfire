"""Frozen, versioned prompt sets for the AI edit and summary functions.

Each version lives in its own directory (`v1/`, `v2/`, ...) and holds the prompt files,
`style-guide.md`, `schemas/` and `examples/` together. A released version is never edited
in place; changes go in a new version directory. See `v1/README.md` for the assembly rules.
"""
import json
import re
from pathlib import Path

PROMPTS_DIR = Path(__file__).parent
# Function name -> example file prefix in `examples/`.
FUNCTIONS = {"edit-findings": "edit", "summary": "summary"}


def versions() -> list[str]:
    """Released versions, oldest first."""
    found = [p.name for p in PROMPTS_DIR.iterdir() if p.is_dir() and re.fullmatch(r"v\d+", p.name)]
    return sorted(found, key=lambda v: int(v[1:]))


def latest_version() -> str:
    return versions()[-1]


def _version_dir(version: str | None) -> Path:
    version = version or latest_version()
    path = PROMPTS_DIR / version
    if version not in versions():
        raise ValueError(f"unknown prompt version {version!r}")
    return path


def _check_function(function: str) -> None:
    if function not in FUNCTIONS:
        raise ValueError(f"unknown AI function {function!r}")


def load_schema(function: str, kind: str, version: str | None = None) -> dict:
    """The `input` or `output` JSON schema for a function."""
    _check_function(function)
    path = _version_dir(version) / "schemas" / f"{function}.{kind}.schema.json"
    return json.loads(path.read_text())


def load_examples(function: str, version: str | None = None) -> list[dict]:
    """Example files for a function, in file name order, each with `input` and `output`."""
    _check_function(function)
    paths = sorted((_version_dir(version) / "examples").glob(f"{FUNCTIONS[function]}-*.json"))
    return [json.loads(p.read_text()) for p in paths]


def render_examples(examples: list[dict]) -> str:
    """Examples as `Input:` / `Output:` JSON blocks. The `_source` note is not sent."""
    blocks = []
    for n, example in enumerate(examples, 1):
        blocks.append(
            f"### Example {n}\n"
            f"Input:\n{json.dumps(example['input'], indent=2, ensure_ascii=False)}\n\n"
            f"Output:\n{json.dumps(example['output'], indent=2, ensure_ascii=False)}"
        )
    return "\n\n".join(blocks)


def load_prompt(function: str, version: str | None = None) -> str:
    """The assembled system prompt: the text after the prompt file's `---` line, with the
    style guide and rendered examples filled in. Defaults to the latest version."""
    _check_function(function)
    vdir = _version_dir(version)
    text = (vdir / f"{function}.prompt.md").read_text()
    parts = re.split(r"^---[ \t]*$", text, flags=re.MULTILINE)
    if len(parts) < 2:
        raise ValueError(f"{function}.prompt.md has no --- line")
    prompt = parts[1].strip()
    style_guide = (vdir / "style-guide.md").read_text().strip()
    examples = render_examples(load_examples(function, vdir.name))
    return prompt.replace("{{style_guide}}", style_guide).replace("{{examples}}", examples)

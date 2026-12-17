"""Load versioned Markdown skills for bounded Agent planning."""

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Skill: 
    name: str
    version: str
    applies_to: tuple[str, ...]
    keywords: tuple[str, ...]
    instructions: str
    source: str


def _frontmatter(lines: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}
    for line in lines:
        if not line.strip() or line.strip() == "---":
            continue
        if ":" in line:
            key, value = line.split(":", 1)
            values[key.strip()] = value.strip()
    return values


def load_skill(path: Path) -> Skill:
    lines = path.read_text(encoding="utf8").splitlines()
    if not lines or lines[0].strip() != "---":
        raise ValueError(f"SKILL_FRONTMATTER_REQUIRED:{path.name}")
    end = next((index for index, line in enumerate(lines[1:], 1) if line.strip() == "---"), None)
    if end is None:
        raise ValueError(f"SKILL_FRONTMATTER_UNCLOSED:{path.name}")
    metadata = _frontmatter(lines[1:end])
    required = {"name", "version", "applies_to", "keywords"}
    if not required <= metadata.keys():
        raise ValueError(f"SKILL_METADATA_INCOMPLETE:{path.name}")
    return Skill(
        name=metadata["name"],
        version=metadata["version"],
        applies_to=tuple(item.strip() for item in metadata["applies_to"].split(",") if item.strip()),
        keywords=tuple(item.strip().casefold() for item in metadata["keywords"].split(",") if item.strip()),
        instructions="\n".join(lines[end + 1:]).strip(),
        source=str(path),
    )


def discover_skills(root: str | Path) -> tuple[Skill, ...]:
    directory = Path(root)
    return tuple(load_skill(path) for path in sorted(directory.glob("*/SKILL.md")))


def match_skills(root: str | Path, task_kind: str, detail: str, limit: int = 2) -> list[Skill]:
    text = detail.casefold()
    matches = []
    for skill in discover_skills(root):
        if task_kind not in skill.applies_to and "*" not in skill.applies_to:
            continue
        score = sum(keyword in text for keyword in skill.keywords)
        if score:
            matches.append((score, skill.name, skill))
    return [skill for _, _, skill in sorted(matches, key=lambda item: (-item[0], item[1]))[:limit]]

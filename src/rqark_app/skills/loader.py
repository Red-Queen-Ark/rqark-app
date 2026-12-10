import logging
from pathlib import Path
from typing import Any

import yaml

from rqark_app.skills.source import FilesystemSource, SkillSource
from rqark_app.skills.types import LOCAL_SKILLS_DIR, Skill

logger = logging.getLogger(__name__)

FENCE = '---'
FENCE_ENDS = frozenset({'---', '...'})


def parse_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split the leading YAML block off a SKILL.md and return it with the body.

    Pure: no IO, no cache. A file without a fence carries no metadata, so it is
    returned whole with an empty mapping. A block that is not a YAML mapping
    raises ``ValueError``; the caller decides whether that is fatal (it is not).
    """
    source = text.removeprefix('\ufeff')
    lines = source.splitlines(keepends=True)
    if not lines or lines[0].strip() != FENCE:
        return {}, text
    for index in range(1, len(lines)):
        if lines[index].strip() in FENCE_ENDS:
            raw = ''.join(lines[1:index])
            body = ''.join(lines[index + 1 :])
            break
    else:
        return {}, text
    try:
        data = yaml.safe_load(raw)
    except yaml.YAMLError as error:
        raise ValueError(f'frontmatter is not valid YAML: {error}') from error
    if data is None:
        return {}, body
    if not isinstance(data, dict):
        raise ValueError('frontmatter is not a mapping')
    return {str(key): value for key, value in data.items()}, body


def _text(value: Any) -> str:
    return ' '.join(str(value).split()) if value is not None else ''


def _skill_of(name: str, directory: str, source: str, text: str) -> Skill | None:
    """Turn one SKILL.md into a Skill, or None when it is not usable."""
    if text.startswith('\ufeff'):
        text = text[1:]
    try:
        meta, _body = parse_frontmatter(text)
    except ValueError as error:
        logger.warning('skipping skill %s: %s', directory, error)
        return None
    skill_name = _text(meta.get('name'))
    if not skill_name:
        logger.warning('skipping skill %s: frontmatter has no name', directory)
        return None
    if skill_name != name:
        logger.warning('skipping skill %s: directory name disagrees with name %r', directory, skill_name)
        return None
    return Skill(name=skill_name, description=_text(meta.get('description')), dir=directory, source=source, when_to_use=_text(meta.get('when_to_use')))


_cache: dict[tuple[str, str], tuple[tuple[float, int], Skill]] = {}


def _source(root: Path | SkillSource) -> SkillSource:
    return FilesystemSource(root) if isinstance(root, Path) else root


def scan(root: Path | SkillSource) -> list[Skill]:
    """List the skills of one source, one level deep.

    A SKILL.md is read once per (mtime, size): an unchanged one is not parsed
    again, a touched one is. A broken file never fails the scan.
    """
    source = _source(root)
    token = source.token
    skills: list[Skill] = []
    names: set[str] = set()
    seen: set[tuple[str, str]] = set()
    for directory_name, directory, mtime, size in source.dirs():
        key = (token, directory)
        stamp = (mtime, size)
        cached = _cache.get(key)
        if cached is not None and cached[0] == stamp:
            skill = cached[1]
        else:
            try:
                text = source.read(directory)
            except OSError as error:
                logger.warning('skipping skill %s: %s', directory, error)
                _cache.pop(key, None)
                continue
            skill = _skill_of(directory_name, directory, source.source, text)
            if skill is None:
                _cache.pop(key, None)
                continue
            _cache[key] = (stamp, skill)
        seen.add(key)
        if skill.name in names:
            logger.warning('skipping skill %s: name %r is already taken', directory, skill.name)
            continue
        names.add(skill.name)
        skills.append(skill)
    for key in [key for key in _cache if key[0] == token and key not in seen]:
        _cache.pop(key, None)
    skills.sort(key=lambda skill: skill.name)
    return skills


def read_body(root: Path | SkillSource, skill: Skill) -> str:
    """The body of one skill, without its frontmatter."""
    source = _source(root)
    try:
        text = source.read(skill.dir)
    except OSError as error:
        raise ValueError(f'cannot read skill {skill.name}: {error}') from error
    if text.startswith('\ufeff'):
        text = text[1:]
    try:
        _meta, body = parse_frontmatter(text)
    except ValueError as error:
        raise ValueError(f'cannot read skill {skill.name}: {error}') from error
    return body.strip()


class SkillLoader:
    """A skills root, scanned lazily."""

    def __init__(self, root: Path | SkillSource):
        self.source = _source(root)

    @classmethod
    def for_config(cls, config_path: str | Path) -> 'SkillLoader':
        """The local skills root of one config directory: <config>/skills."""
        return cls(FilesystemSource(Path(config_path) / LOCAL_SKILLS_DIR))

    @classmethod
    def at(cls, root: Path) -> 'SkillLoader':
        return cls(FilesystemSource(root))

    def list(self) -> list[Skill]:
        return scan(self.source)

    def get(self, name: str) -> Skill | None:
        return next((skill for skill in self.list() if skill.name == name), None)

    def read(self, skill: Skill) -> str:
        return read_body(self.source, skill)

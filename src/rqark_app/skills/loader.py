import logging
import shlex
from pathlib import Path
from typing import Any

import yaml

from rqark_app.skills.types import LOCAL_SKILLS_DIR, LOCAL_SOURCE, SANDBOX_SKILLS_PATH, SANDBOX_SOURCE, SKILL_FILE, Skill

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


class _LocalView:
    """Reads a skills root on this machine."""

    source = LOCAL_SOURCE

    def __init__(self, root: Path):
        self.root = root

    @property
    def token(self) -> str:
        return str(self.root)

    def dirs(self) -> list[tuple[str, str, float, int]]:
        if not self.root.is_dir():
            return []
        rows: list[tuple[str, str, float, int]] = []
        for entry in sorted(self.root.iterdir()):
            if not entry.is_dir():
                continue
            try:
                stat = (entry / SKILL_FILE).stat()
            except OSError:
                continue
            rows.append((entry.name, str(entry), stat.st_mtime, stat.st_size))
        return rows

    def read(self, directory: str) -> str:
        return (Path(directory) / SKILL_FILE).read_text(encoding='utf-8')


class _SandboxView:
    """Reads the skills root of a sandbox container through its workspace."""

    source = SANDBOX_SOURCE

    def __init__(self, workspace: Any):
        self.workspace = workspace
        self.root = SANDBOX_SKILLS_PATH

    @property
    def token(self) -> str:
        """One cache space per container: two users share the same container path."""
        return f'{self.source}:{self.workspace.container_name}'

    def dirs(self) -> list[tuple[str, str, float, int]]:
        script = f"find {shlex.quote(self.root)} -mindepth 2 -maxdepth 2 -type f -name {shlex.quote(SKILL_FILE)} -printf '%h\\0%T@\\0%s\\0'"
        result = self.workspace.run_shell(script)
        if result.exit_code != 0:
            return []
        fields = result.stdout.split('\0')
        rows: list[tuple[str, str, float, int]] = []
        for index in range(0, len(fields) - 3, 3):
            directory, mtime, size = fields[index : index + 3]
            if not directory:
                continue
            try:
                rows.append((directory.rsplit('/', 1)[-1], directory, float(mtime), int(size)))
            except ValueError:
                continue
        rows.sort()
        return rows

    def read(self, directory: str) -> str:
        result = self.workspace.run_shell(f'cat -- {shlex.quote(f"{directory}/{SKILL_FILE}")}')
        if result.exit_code != 0:
            raise OSError(result.stderr.strip() or 'cannot read SKILL.md')
        return result.stdout


def _view(root: Any) -> _LocalView | _SandboxView:
    if isinstance(root, Path):
        return _LocalView(root)
    return _SandboxView(root)


_cache: dict[tuple[str, str], tuple[tuple[float, int], Skill]] = {}


def scan(root: Path | Any) -> list[Skill]:
    """List the skills under one root, one level deep.

    A body is read once per (mtime, size): an unchanged SKILL.md is not parsed
    again, a touched one is. A broken file never fails the scan.
    """
    view = _view(root)
    token = view.token
    skills: list[Skill] = []
    names: set[str] = set()
    seen: set[tuple[str, str]] = set()
    for directory_name, directory, mtime, size in view.dirs():
        key = (token, directory)
        stamp = (mtime, size)
        cached = _cache.get(key)
        if cached is not None and cached[0] == stamp:
            skill = cached[1]
        else:
            try:
                text = view.read(directory)
            except OSError as error:
                logger.warning('skipping skill %s: %s', directory, error)
                _cache.pop(key, None)
                continue
            skill = _skill_of(directory_name, directory, view.source, text)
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


def read_body(root: Path | Any, skill: Skill) -> str:
    """The body of one skill, without its frontmatter."""
    view = _view(root)
    try:
        text = view.read(skill.dir)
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
    """A skills root, already scanned lazily: local for this process, sandbox for a container."""

    def __init__(self, root: Path | Any):
        self.root = root

    @classmethod
    def for_config(cls, config_path: str | Path) -> 'SkillLoader':
        """The local skills root of one config directory: <config>/skills."""
        return cls(Path(config_path) / LOCAL_SKILLS_DIR)

    def list(self) -> list[Skill]:
        return scan(self.root)

    def get(self, name: str) -> Skill | None:
        return next((skill for skill in self.list() if skill.name == name), None)

    def read(self, skill: Skill) -> str:
        return read_body(self.root, skill)

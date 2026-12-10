from pathlib import Path
from typing import Protocol

from rqark_app.skills.types import SKILL_FILE


class SkillSource(Protocol):
    """Where a skills root lives.

    A source owns the only two things that differ between environments: how the
    directories under the root are listed, and how a file in one is read. A
    filesystem source ships here; anything else is a source of its own.
    """

    @property
    def source(self) -> str:
        """The value carried on every ``Skill`` this source lists."""
        ...

    @property
    def token(self) -> str:
        """One cache space per root, so two roots cannot shadow each other."""
        ...

    def dirs(self) -> list[tuple[str, str, float, int]]:
        """``(directory name, directory, mtime, size)`` for every SKILL.md one level down."""
        ...

    def read(self, directory: str) -> str:
        """The text of the SKILL.md inside ``directory``."""
        ...


class FilesystemSource:
    """A skills root on this machine."""

    def __init__(self, root: Path, source: str = 'local'):
        self.root = root
        self._source = source

    @property
    def source(self) -> str:
        return self._source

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

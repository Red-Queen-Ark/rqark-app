from pathlib import Path
from typing import Protocol

from rqark_app.skills.types import SKILL_FILE


class SkillSource(Protocol):
    @property
    def source(self) -> str: ...

    @property
    def token(self) -> str: ...

    def dirs(self) -> list[tuple[str, str, float, int]]: ...

    def read(self, directory: str) -> str: ...


class FilesystemSource:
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

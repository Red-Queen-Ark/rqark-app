from dataclasses import dataclass

LOCAL_SOURCE = 'local'

SKILL_FILE = 'SKILL.md'
LOCAL_SKILLS_DIR = 'skills'


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    dir: str
    source: str
    when_to_use: str = ''

    @property
    def local(self) -> bool:
        return self.source == LOCAL_SOURCE

from dataclasses import dataclass

LOCAL_SOURCE = 'local'

SKILL_FILE = 'SKILL.md'
LOCAL_SKILLS_DIR = 'skills'


@dataclass(frozen=True)
class Skill:
    """One skill directory: its frontmatter and where the directory lives.

    ``dir`` is the directory of the skill itself, never the root that holds it,
    so the model can be pointed at ``scripts/`` and ``reference/`` without
    knowing the layout above it.
    """

    name: str
    description: str
    dir: str
    source: str
    when_to_use: str = ''

    @property
    def local(self) -> bool:
        return self.source == LOCAL_SOURCE

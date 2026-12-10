from rqark_core.types.prompt import BasePrompt, PromptContext

from rqark_app.skills import SkillLoader
from rqark_app.tools.context import SKILLS_KEY

_head = '## Skills'


class SkillsPrompt(BasePrompt):
    """One line per skill, so a skill costs a description and nothing more.

    Priority 55 sorts it after AgentsMdPrompt (50): the project rules come
    first, the capabilities the agent may reach for come after them.
    """

    priority = 55

    async def get_messages(self, ctx: PromptContext | None = None) -> str | None:
        extras = ctx.extras if ctx is not None else {}
        loader = extras.get(SKILLS_KEY)
        if not isinstance(loader, SkillLoader):
            return None
        skills = loader.list()
        if not skills:
            return None
        lines = [f'- {skill.name}: {skill.description}' if skill.description else f'- {skill.name}' for skill in skills]
        return '\n'.join([_head, '', *lines])

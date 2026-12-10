from pathlib import Path

import pytest
from rqark_core.types.prompt import PromptContext

from rqark_app.prompts.skills import SkillsPrompt
from rqark_app.skills import SkillLoader, parse_frontmatter, scan
from rqark_app.skills import loader as loader_module
from rqark_app.skills.types import LOCAL_SOURCE
from rqark_app.tools.context import SKILLS_KEY
from rqark_app.tools.skill import MAX_BODY_CHARS
from rqark_app.tools.skill import Skill as SkillTool


def write_skill(root: Path, directory: str, frontmatter: str, body: str = 'body text') -> Path:
    path = root / directory
    path.mkdir(parents=True, exist_ok=True)
    (path / 'SKILL.md').write_text(f'---\n{frontmatter}\n---\n\n{body}', encoding='utf-8')
    return path


def test_frontmatter_is_split_from_the_body():
    meta, body = parse_frontmatter('---\nname: pdf-forms\ndescription: fill PDFs\n---\n\n# Body\ntext')
    assert meta == {'name': 'pdf-forms', 'description': 'fill PDFs'}
    assert body.strip() == '# Body\ntext'


def test_frontmatter_reads_when_to_use():
    meta, _ = parse_frontmatter('---\nname: a\nwhen_to_use: when a PDF arrives\n---\n')
    assert meta['when_to_use'] == 'when a PDF arrives'


def test_a_file_without_a_fence_has_no_metadata():
    meta, body = parse_frontmatter('# Just markdown\n')
    assert meta == {}
    assert body == '# Just markdown\n'


def test_a_byte_order_mark_does_not_hide_the_fence():
    meta, _ = parse_frontmatter('\ufeff---\nname: a\n---\n')
    assert meta == {'name': 'a'}


def test_an_unterminated_fence_is_not_a_metadata_block():
    meta, body = parse_frontmatter('---\nname: a\nno end')
    assert meta == {}
    assert body == '---\nname: a\nno end'


def test_a_yaml_sequence_is_rejected():
    with pytest.raises(ValueError):
        parse_frontmatter('---\n- a\n- b\n---\n')


def test_broken_yaml_is_rejected():
    with pytest.raises(ValueError):
        parse_frontmatter('---\nname: [\n---\n')


def test_scan_lists_one_level_of_directories(tmp_path: Path):
    write_skill(tmp_path, 'pdf-forms', 'name: pdf-forms\ndescription: fill PDFs')
    write_skill(tmp_path, 'bug-fix', 'name: bug-fix\ndescription: fix a defect')
    (tmp_path / 'not-a-skill').mkdir()

    skills = scan(tmp_path)

    assert [skill.name for skill in skills] == ['bug-fix', 'pdf-forms']
    assert skills[0].description == 'fix a defect'
    assert skills[0].source == LOCAL_SOURCE
    assert skills[0].dir == str(tmp_path / 'bug-fix')


def test_scan_of_a_missing_root_is_empty(tmp_path: Path):
    assert scan(tmp_path / 'nope') == []


def test_a_directory_name_that_disagrees_with_name_is_skipped(tmp_path: Path):
    write_skill(tmp_path, 'pdf-forms', 'name: pdf_form')
    assert scan(tmp_path) == []


def test_a_missing_name_is_skipped(tmp_path: Path):
    write_skill(tmp_path, 'pdf-forms', 'description: no name here')
    assert scan(tmp_path) == []


def test_a_malformed_file_is_skipped_and_the_rest_survives(tmp_path: Path):
    write_skill(tmp_path, 'broken', 'name: [')
    write_skill(tmp_path, 'good', 'name: good')

    assert [skill.name for skill in scan(tmp_path)] == ['good']


def test_the_body_is_read_once_until_the_file_changes(tmp_path: Path, monkeypatch):
    write_skill(tmp_path, 'pdf-forms', 'name: pdf-forms')
    reads: list[str] = []
    original = loader_module.FilesystemSource.read

    def counting(self, directory):
        reads.append(directory)
        return original(self, directory)

    monkeypatch.setattr(loader_module.FilesystemSource, 'read', counting)

    scan(tmp_path)
    scan(tmp_path)
    assert len(reads) == 1

    path = tmp_path / 'pdf-forms' / 'SKILL.md'
    path.write_text('---\nname: pdf-forms\ndescription: changed\n---\n', encoding='utf-8')
    skills = scan(tmp_path)
    assert len(reads) == 2
    assert skills[0].description == 'changed'


def test_a_removed_skill_leaves_the_cache(tmp_path: Path):
    write_skill(tmp_path, 'pdf-forms', 'name: pdf-forms')
    scan(tmp_path)
    (tmp_path / 'pdf-forms' / 'SKILL.md').unlink()

    assert scan(tmp_path) == []
    assert [key for key in loader_module._cache if key[0] == str(tmp_path)] == []


def test_the_loader_gets_by_name_and_reads_the_body(tmp_path: Path):
    write_skill(tmp_path, 'pdf-forms', 'name: pdf-forms', body='# Fill a form')
    loader = SkillLoader(tmp_path)

    skill = loader.get('pdf-forms')

    assert skill is not None
    assert loader.read(skill).strip() == '# Fill a form'
    assert loader.get('nope') is None


def turn(loader: SkillLoader | None) -> PromptContext:
    return PromptContext(extras={SKILLS_KEY: loader} if loader is not None else {})


async def test_the_prompt_has_one_line_per_skill(tmp_path: Path):
    write_skill(tmp_path, 'pdf-forms', 'name: pdf-forms\ndescription: fill and flatten AcroForm PDFs')
    write_skill(tmp_path, 'bug-fix', 'name: bug-fix\ndescription: reproduce a defect')

    text = await SkillsPrompt().get_messages(turn(SkillLoader(tmp_path)))

    assert text == '## Skills\n\n- bug-fix: reproduce a defect\n- pdf-forms: fill and flatten AcroForm PDFs'


async def test_the_prompt_is_none_without_skills(tmp_path: Path):
    assert await SkillsPrompt().get_messages(turn(SkillLoader(tmp_path))) is None


async def test_the_prompt_is_none_when_the_turn_carries_no_loader():
    assert await SkillsPrompt().get_messages(PromptContext()) is None
    assert await SkillsPrompt().get_messages() is None


def test_the_prompt_keeps_a_description_on_one_line(tmp_path: Path):
    write_skill(tmp_path, 'pdf-forms', 'name: pdf-forms\ndescription: |\n  fill PDFs\n  then flatten')
    assert scan(tmp_path)[0].description == 'fill PDFs then flatten'


async def test_the_tool_returns_the_body_and_the_directory(tmp_path: Path):
    write_skill(tmp_path, 'pdf-forms', 'name: pdf-forms', body='# Fill a form')

    result = await SkillTool().run(turn(SkillLoader(tmp_path)), name='pdf-forms')

    assert result.startswith('# Fill a form')
    assert f'Skill directory: {tmp_path / "pdf-forms"}' in result


async def test_an_unknown_skill_is_an_error_result(tmp_path: Path):
    result = await SkillTool().run(turn(SkillLoader(tmp_path)), name='nope')
    assert result == "Error: unknown skill 'nope'"


async def test_a_turn_without_a_loader_is_an_error_result():
    assert await SkillTool().run(name='pdf-forms') == "Error: unknown skill 'pdf-forms'"


async def test_a_long_body_is_truncated(tmp_path: Path):
    write_skill(tmp_path, 'big', 'name: big', body='x' * (MAX_BODY_CHARS + 500))

    result = await SkillTool().run(turn(SkillLoader(tmp_path)), name='big')

    assert 'truncated at 16000 characters' in result
    assert len(result) < MAX_BODY_CHARS + 200


def test_the_schema_does_not_enumerate_skill_names():
    schema = SkillTool().get_openai_schema()
    parameters = schema['function']['parameters']
    assert parameters['properties']['name']['type'] == 'string'
    assert 'enum' not in parameters['properties']['name']


class FakeSource:
    """A source of its own, which is all a caller outside this package ships."""

    source_name = 'remote'

    def __init__(self, token: str, listing: list[tuple[str, str, float, int]], files: dict[str, str]):
        self._token = token
        self.listing = listing
        self.files = files

    @property
    def source(self) -> str:
        return self.source_name

    @property
    def token(self) -> str:
        return self._token

    def dirs(self):
        return self.listing

    def read(self, directory: str) -> str:
        return self.files[directory]


def test_a_source_of_its_own_is_scanned_like_the_filesystem_one():
    source = FakeSource('remote:one', [('pdf-forms', '/skills/pdf-forms', 1_700_000_000.0, 120)], {'/skills/pdf-forms': '---\nname: pdf-forms\ndescription: fill PDFs\n---\n\n# Body'})

    skills = scan(source)

    assert [skill.name for skill in skills] == ['pdf-forms']
    assert skills[0].source == 'remote'
    assert skills[0].dir == '/skills/pdf-forms'


def test_two_sources_with_the_same_directories_do_not_share_a_cache_space():
    listing = [('pdf-forms', '/skills/pdf-forms', 1_700_000_000.0, 120)]
    text = '---\nname: pdf-forms\ndescription: fill PDFs\n---\n'

    first = FakeSource('remote:one', listing, {'/skills/pdf-forms': text})
    second = FakeSource('remote:two', listing, {'/skills/pdf-forms': text})

    scan(first)
    scan(second)

    assert len(loader_module._cache) >= 2
    assert ('remote:two', '/skills/pdf-forms') in loader_module._cache


def test_the_loader_of_a_config_path_reads_its_skills_directory(tmp_path: Path):
    write_skill(tmp_path / 'skills', 'pdf-forms', 'name: pdf-forms')

    loader = SkillLoader.for_config(tmp_path)

    assert loader.source.root == tmp_path / 'skills'
    assert [skill.name for skill in loader.list()] == ['pdf-forms']


async def test_a_turn_carries_the_loader_the_app_was_built_with(tmp_path: Path):
    from rqark_app.app import AgentApp
    from rqark_app.session.storage import JSONLStorage
    from rqark_app.types.agent import BaseAgent

    write_skill(tmp_path, 'pdf-forms', 'name: pdf-forms\ndescription: fill PDFs')
    loader = SkillLoader.at(tmp_path)
    app = AgentApp([], JSONLStorage(tmp_path / 'sessions'), skills=loader)

    agent = BaseAgent()
    agent.id = ''
    agent.name = 'probe'
    agent.description = ''
    agent.prompts = [SkillsPrompt()]
    agent.tools = []

    seen: dict = {}

    async def no_loop(session, core, *_args, **_kwargs):
        seen.update(core.extras)
        return session

    app._loop = no_loop
    await app.chat('hi', agent)

    assert seen[SKILLS_KEY] is loader
    assert await SkillsPrompt().get_messages(PromptContext(extras=seen)) == '## Skills\n\n- pdf-forms: fill PDFs'


async def test_a_turn_of_an_app_without_skills_carries_no_loader(tmp_path: Path):
    from rqark_app.app import AgentApp
    from rqark_app.session.storage import JSONLStorage
    from rqark_app.types.agent import BaseAgent

    app = AgentApp([], JSONLStorage(tmp_path / 'sessions'))

    agent = BaseAgent()
    agent.id = ''
    agent.name = 'probe'
    agent.description = ''
    agent.prompts = []
    agent.tools = []

    seen: dict = {}

    async def no_loop(session, core, *_args, **_kwargs):
        seen.update(core.extras)
        return session

    app._loop = no_loop
    await app.chat('hi', agent)

    assert SKILLS_KEY not in seen

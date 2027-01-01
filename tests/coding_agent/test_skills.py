from pathlib import Path

import pytest

from coding_agent.host.skills import MAX_METADATA_BYTES, MAX_SKILL_BYTES, split_skill
from coding_agent.plugins.skills.parser import parse_skill


def skill_file(root: Path, text: str, name="sample") -> Path:
    path = root / name / "SKILL.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.mark.parametrize("header,name,description,warnings", [
    ("name: other\ndescription: useful", "other", "useful", 0),
    ("description: useful", "sample", "useful", 0),
    ("name: ''\ndescription: useful", "sample", "useful", 0),
    ("name: Bad--Name\ndescription: useful", "Bad--Name", "useful", 1),
    ("description: >\n  first\n  second\nmetadata: {x: y}\nallowed-tools: bash", "sample", "first second\n", 0),
    ("name: " + "a" * 65 + "\ndescription: " + "d" * 1025, "a" * 65, "d" * 1025, 2),
])
def test_parse(tmp_path, header, name, description, warnings):
    path = skill_file(tmp_path, "\ufeff---\n" + header + "\n---\nBODY")
    skill, diagnostics = parse_skill(path, "user")
    assert skill.name == name and skill.description == description
    assert len(diagnostics) == warnings and not hasattr(skill, "body")
    assert split_skill(path.read_text(encoding="utf-8-sig"))[1] == "BODY"


@pytest.mark.parametrize("text,reason", [
    ("no frontmatter", "description"),
    ("---\nname: test\n---", "description"),
    ("---\ndescription: ''\n---", "description"),
    ("---\n- item\n---", "映射"),
    ("---\ndescription: [invalid\n---", "解析失败"),
    ("---\nname: 1\ndescription: valid\n---", "name 类型"),
    ("---\ndescription: false\n---", "description 类型"),
    ("---\ndescription: valid\ndisable-model-invocation: 'true'\n---", "类型"),
    ("---\ndescription: valid", "结束"),
    ("---\ndescription: " + "x" * MAX_METADATA_BYTES + "\n---", "frontmatter 超过"),
    ("x" * (MAX_SKILL_BYTES + 1), "技能文件超过"),
    ("\x00", "UTF-8"),
])
def test_rejected(tmp_path, text, reason):
    skill, diagnostics = parse_skill(skill_file(tmp_path, text), "project")
    assert skill is None and reason in diagnostics[-1].message
    assert diagnostics[-1].path.name == "SKILL.md"


def test_decode_and_hidden(tmp_path):
    path = skill_file(tmp_path, "---\ndescription: useful\ndisable-model-invocation: true\n---\nbody")
    assert parse_skill(path, "path")[0].disable_model_invocation
    path.write_bytes(b"\xff")
    assert parse_skill(path, "path")[0] is None

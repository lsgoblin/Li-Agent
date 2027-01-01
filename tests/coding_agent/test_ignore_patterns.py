"""技能忽略规则的转义、字符类和路径边界。"""

import pytest

from coding_agent.plugins.skills.ignore import IgnoreMatcher


@pytest.mark.parametrize(("rule", "included", "ignored"), [
    (r"\!literal", "literal", "!literal"),
    ("a\\   ", "a", "a "),
    ("[!a].md", "a.md", "b.md"),
    ("[]x]", "z", "]"),
    ("[abc", "a", "[abc"),
    ("a/**/b", "other/a/b", "a/more/b"),
    (r"\*.md", "readme.md", "*.md"),
])
def test_ignore_pattern_boundaries(tmp_path, rule, included, ignored):
    (tmp_path / ".gitignore").write_text(rule + "\n", encoding="utf-8")
    matcher, warnings = IgnoreMatcher().extend(tmp_path)
    assert not warnings
    assert not matcher.ignores(tmp_path / included, is_dir=False)
    assert matcher.ignores(tmp_path / ignored, is_dir=False)

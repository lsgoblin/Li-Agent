"""每次构建按来源和名称去重，相同顺序沿用登记次序。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Section:
    source: str
    name: str
    text: str
    order: int
    category: str = "system"
    contributors: tuple[str, ...] = ()
    private: bool = False
    kind: str = "instruction"


@dataclass(frozen=True)
class PromptPreview:
    sections: tuple[Section, ...]
    paths: tuple[str, ...]

    @property
    def text(self):
        return "\n\n".join(section.text for section in self.sections)

    @property
    def measurement(self):
        return tuple((section.category, section.text) for section in self.sections)


class PromptRegistry:
    def __init__(self):
        self.sections = {}

    def add(self, source, name, text, *, order, category="system", contributors=(), private=False, kind="instruction"):
        if (source, name) in self.sections:
            raise ValueError("提示段来源和名称重复")
        self.sections[source, name] = Section(source, name, text, order, category, contributors, private, kind)

    def render(self, paths):
        return PromptPreview(tuple(sorted(self.sections.values(), key=lambda item: item.order)), paths)

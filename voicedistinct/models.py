from dataclasses import dataclass, field


@dataclass
class Chapter:
    index: int
    title: str
    text: str


@dataclass
class Book:
    source_path: str
    title: str
    author: str | None
    chapters: list[Chapter] = field(default_factory=list)


@dataclass
class Character:
    name: str
    aliases: list[str] = field(default_factory=list)
    gender: str = ""
    age: str = ""
    personality: str = ""
    speaking_style: str = ""
    role: str = ""
    first_chapter: int = 0


@dataclass
class Segment:
    index: int
    kind: str
    text: str
    speaker: str
    confidence: float
    source: str
    instruct: str = ""
    needs_review: bool = False
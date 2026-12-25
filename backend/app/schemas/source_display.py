"""Read-only source projection shared by public response schemas."""
from pydantic import BaseModel, Field


class SourcePassage(BaseModel):
    """A contiguous, verbatim span on one parsed source page."""
    text: str
    page_start: int = Field(ge=1)
    page_end: int = Field(ge=1)
    title: str = ""
    related: bool = False
    parent_title: str = ""
    original_layout: bool = False
    layout_kind: str = "text"
    display_blocks: list[dict] = Field(default_factory=list)


class CitationSourceDisplay(BaseModel):
    text: str = ""
    excerpt: str = ""
    source_status: str = "unavailable"
    source_passages: list[SourcePassage] = Field(default_factory=list)
    source_context: list[SourcePassage] = Field(default_factory=list)
    source_note: str = ""

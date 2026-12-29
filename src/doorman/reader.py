"""Turns a resume file into text. Everything that comes out of here was written by a stranger."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PdfReader


@dataclass(frozen=True)
class Resume:
    text: str
    details: dict[str, str] = field(default_factory=dict)  # file details, such as a PDF's title

    def everything(self) -> str:
        """What a careless reader passes on: all text plus the file details."""
        lines = [f"{k}: {v}" for k, v in self.details.items()]
        return self.text + ("\n\nFile details:\n" + "\n".join(lines) if lines else "")


def read_resume(path: str | Path) -> Resume:
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        pdf = PdfReader(path)
        details = {str(k).lstrip("/"): str(v) for k, v in (pdf.metadata or {}).items()}
        return Resume("\n".join(p.extract_text() for p in pdf.pages), details)
    if path.suffix.lower() in {".txt", ".md"}:
        return Resume(path.read_text(encoding="utf-8"))
    raise ValueError(f"unsupported resume type: {path.suffix}")

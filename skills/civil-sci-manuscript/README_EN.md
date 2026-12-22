# civil-sci-manuscript

[中文说明](README.md)

Unifies scientific evidence, true printed figure typography, and live Word objects for civil engineering SCI manuscripts. Start from [SKILL.md](./SKILL.md).

## Cross-Computer Installation

Copy the complete `civil-sci-manuscript` directory; all internal links are relative.

| Host | Target directory |
| --- | --- |
| Antigravity global | `~/.gemini/config/skills/civil-sci-manuscript/` |
| Shared project workspace | `<repo>/.agents/skills/civil-sci-manuscript/` |
| Codex user global | `~/.agents/skills/civil-sci-manuscript/` |
| Codex legacy global | `~/.codex/skills/civil-sci-manuscript/` |

Invoke via `$civil-sci-manuscript` in Codex CLI or `/civil-sci-manuscript` in Antigravity.

## Runtime Requirements

- Python 3.10+ with `lxml`, `Pillow>=10`, and `PyMuPDF>=1.24.4`.
- Windows PowerShell 5.1 STA and desktop Microsoft Word for native pagination, field updates, Zotero refresh, and per-page EMF export.
- Pure PDF whitespace, ZIP/XML health, table audit, and Zotero API/SQLite snapshot checks run standalone in Python.

## Quick Start

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python -B -m pip install lxml 'Pillow>=10' 'PyMuPDF>=1.24.4'
$tool = Join-Path '.agents/skills/civil-sci-manuscript' 'scripts'
python -B "$tool/audit_docx_health.py" 'draft.docx' --figure-manifest 'assets.json' --require-abstract --abstract-max 250 --json 'qa/static.json'
python -B "$tool/normalize_tables.py" 'draft.docx' --dry-run --json 'qa/table-audit.json'
python -B "$tool/zotero_tools.py" probe --api-only --limit 1
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "$tool/check_word_com_and_emf.ps1" -Docx 'draft.docx' -WorkDir 'qa' -ReportJson 'qa/word.json' -ExportEmfDir 'qa/emf'
python -B "$tool/measure_page_whitespace.py" 'qa/emf' --out-dir 'qa/pages' --check-pages '1-4' --check-all-blank
```

## Review and Updates

Verify any candidate release in an isolated directory first, record relative paths and SHA-256 digests across installed targets before copying, keep all five scripts together under `scripts/`, and run with `PYTHONDONTWRITEBYTECODE=1` and `python -B`. Key hardened checks include zero-citation Abstract verification, civil objective-voice discipline, Zotero URI and count verification (`--require-zotero-uris`), shared table-note matching (`--note-pattern` / `-TableNotePattern`), explicit body-end bookmark reporting (`-BodyEndBookmark`), and full-manuscript masked blank-page detection (`--check-all-blank`).

# civil-sci-manuscript

[English](README_EN.md)

用统一清单把土木 SCI 稿件的科学证据、实际印刷字体和 Word 活对象串起来。
从 [SKILL.md](./SKILL.md) 选择本轮阶段。

## 跨电脑安装

审批完成后复制整个 `civil-sci-manuscript` 文件夹。目录内的链接使用相对路径。

| 入口 | 目标目录 |
| --- | --- |
| Antigravity 全局 | `~/.gemini/config/skills/civil-sci-manuscript/` |
| Codex 项目或双端共享 | `<repo>/.agents/skills/civil-sci-manuscript/` |
| Codex 当前用户 | `~/.agents/skills/civil-sci-manuscript/` |
| Codex 旧版个人目录 | `~/.codex/skills/civil-sci-manuscript/`，若所用版本仍发现此目录 |

建议同一会话路径只保留一份。Codex CLI 以 `$civil-sci-manuscript` 请求此 Skill。
Antigravity 可用 `/civil-sci-manuscript` 或在提示词中按名称调用，重载后检查是否识别。
若宿主发现路径随版本调整，按其文档定位同一个完整目录。
[Antigravity 技能文档](https://antigravity.google/docs/skills/) · [Codex 技能文档](https://developers.openai.com/codex/skills)

## 运行环境

- Python 3.10+。XML 脚本使用 `lxml`，留白工具使用 `Pillow` 和 `PyMuPDF`。
- Windows PowerShell 5.1 STA 和桌面 Microsoft Word 用于原生分页、域更新、隔离渲染及 EMF 出图。Windows Pillow 用于 EMF 栅格化。
- 纯 PDF 留白、ZIP/XML、Zotero API 与 SQLite 副本审计可以单独运行。没有 Word 时记录原生分页待验。
- 活引刷新要求 Word 插件和本地 Zotero 可用。MathType 对象编辑要求已安装的 MathType。
- Powershell ＆ Python 都使用传参定位输入。示例中的路径相对当前工作目录。将工作产物写入项目暂存目录。
- 当前交付的 `*.example.json` 是计划模板。脚本只解析各自显式参数，[资产清单](./resources/assets_and_layout.example.json) 可直接供体检工具读取其 `figures` 子表。

## 快速上手

在工作目录建立 `qa`，复制资源样例到论文工作区并替换占位项。下例假定审核完成后已在项目中安装。

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$tool = Join-Path '.agents/skills/civil-sci-manuscript' 'scripts'
New-Item -ItemType Directory -Force -Path 'qa' | Out-Null
python -B "$tool/audit_docx_health.py" 'draft.docx' --require-abstract --abstract-max 250 --json 'qa/static.json'
python -B "$tool/normalize_tables.py" 'draft.docx' --dry-run --json 'qa/table-audit.json'
python -B "$tool/zotero_tools.py" probe --api-only --limit 1
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "$tool/check_word_com_and_emf.ps1" -Docx 'draft.docx' -WorkDir 'qa' -ReportJson 'qa/word.json' -ExportEmfDir 'qa/emf'
python -B "$tool/measure_page_whitespace.py" 'qa/emf' --out-dir 'qa/pages' --check-pages '1-4' --check-all-blank
```

如使用虚拟环境，以该环境的 Python 替代 `python`。
依赖安装示例同样保留禁字节码设置。

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python -B -m pip install lxml 'Pillow>=10' 'PyMuPDF>=1.24.4'
```

| 调用 | 说明 |
| --- | --- |
| `audit_docx_health.py --help` | `--assets` 加图源；`--require-figure-typography` 严验字号；`--figure-manifest` 启用源图与 Word 双端逐框 `0.85 ± 0.03` 比例硬门。 |
| `normalize_tables.py --help` | 先审计；`--apply --output` 生成新候选与备份。 |
| `zotero_tools.py probe --help` | 限量探测或按指定期刊统算；`--db` 指向独立 SQLite 文件。 |
| `zotero_tools.py ingest --help` | 默认只预览；经授权才加 `--commit`。 |
| `zotero_tools.py transplant --help` | 输入干净工作稿、刷新供体和新候选路径。 |
| `check_word_com_and_emf.ps1 --help` | 复制原文件后隔离校验，按需要启用报告、原生刷新或 EMF。 |
| `measure_page_whitespace.py --help` | PDF/EMF 输入，按物理页标定版心、遮罩和阈值。 |

Python 退出码为 `0` 已执行门通过、`1` 已执行门发现问题、`2` 输入或运行错误。
PowerShell 用 `0` 表示通过、`1` 表示发现问题或运行异常。
`--json` 可输出到标准输出或新文件，省略选项时依各脚本默认。
字号未能从数据证明、定性证据未复核、插件未执行时，按各门报告实际状态。

## 复核与更新

同一候选先在独立目录运行，记录安装前各端相对路径及 SHA-256，备份并验证后再按变更清单复制。逐端核相对路径、字节和脚本入口。清单、测试稿、缓存不进安装目录。发现其他编辑时保留差异，回滚只恢复本次写入且仍匹配候选哈希的文件。

- 直接执行 `scripts/` 内脚本，保持五个脚本同目录。`normalize_tables.py` 和 `zotero_tools.py` 复用 `audit_docx_health.py`。设置 `PYTHONDONTWRITEBYTECODE=1` 并用 `python -B`。PowerShell 跨版本启动时让子进程使用其自身模块路径，先确认 `Get-FileHash` 与 `Get-CimInstance` 可用。
- `--require-zotero-uris` 核已有引文的 URI，另按预期计数验收。`--note-pattern` 与 Word 的 `-TableNotePattern` 应覆盖同一批相邻表注。比对 `note_matches`、`note_count`、`table_counts` 和 `warnings`。默认图字号下限 8.5 pt，逐图 `min_effective_pt` 优先，均须为正有限数。例外留审批依据。
- 正文末尾用覆盖有效文字的主故事书签，传 `-BodyEndBookmark` 取 `body_last`。保留 `initial_wait_exited`、`owned_word_exited` 与 PID、启动时刻和窗口记录。原生刷新仅在明确要求且有受信任插件时单独运行。
- `--check-pages` 只定留白计分页，`--check-all-blank` 另判全稿遮罩后无墨迹页。核对 `folio_candidates` 和 `blank_candidates`。有页码时用 `--masks` 传纸页点坐标，先确认未遮正文。`--json 文件` 由脚本直写 UTF-8，避免旧版 shell 重定向编码差异。

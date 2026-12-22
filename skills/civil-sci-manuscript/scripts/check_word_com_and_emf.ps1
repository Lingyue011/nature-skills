#requires -Version 5.1
<#
.SYNOPSIS
Audits a DOCX copy with a new Word COM instance and optionally exports page EMFs.
.DESCRIPTION
Runs in Windows PowerShell 5.1 STA. The source is copied, checked and left untouched.
ZoteroRefresh saves only an explicitly named donor; supply a verified completion marker.
Successful inspection returns 0, and errors or failed gates return 1.
.PARAMETER Docx
Path to the manuscript or cover letter.
.PARAMETER ExportEmfDir
New directory for per-page EMFs and a point-based page manifest.
.PARAMETER ZoteroRefresh
Enable the native Zotero refresh macro on the staged copy.
#>
[CmdletBinding()]
param(
    [Alias('h','?','-help')][switch]$Help,
    [Alias('Path')][string]$Docx,
    [string]$ReportJson,
    [string]$BodyEndBookmark,
    [string]$ExportEmfDir,
    [string]$WorkDir = [IO.Path]::GetTempPath(),
    [ValidateRange(0, 99999)][int]$ExpectedPages = 0,
    [ValidateRange(0, 100000)][int]$AbstractMaxWords = 0,
    [string]$AbstractPattern = '^\s*Abstract\b\s*(?:[:.\-]\s*|\s*$)',
    [string]$AbstractEndPattern = '^\s*(?:Key\s*words|Index terms|Introduction)\b|^\s*\d+(?:\.\d+)*[.)]?\s+\S',
    [string]$HeadingPattern = '^\s*(?:Abstract|Acknowledg(?:e)?ments|References|Bibliography|Supplementary Material)\s*$',
    [string]$FigureCaptionPattern = '^\s*(?:Fig(?:ure)?\.?)\s+[A-Z]?\d+(?:[.-]\d+)*\b',
    [string]$TableCaptionPattern = '^\s*Table\s+[A-Z]?\d+(?:[.-]\d+)*\b',
    [string]$TableNotePattern = '^\s*(?:Table\s+notes?|Notes?)\s*[:.]',
    [ValidateSet('Below','Above')][string]$FigureCaptionPosition = 'Below',
    [switch]$RequireTableSamePage,
    [switch]$ZoteroRefresh,
    [string]$ZoteroTemplate,
    [string]$RefreshedDocx,
    [string]$ZoteroExpectedRegex,
    [string]$ZoteroStaleRegex,
    [ValidateRange(2, 300)][int]$RefreshWaitSeconds = 40
)
$ErrorActionPreference = 'Stop'
if ($Help) {
    Get-Help $MyInvocation.MyCommand.Path -Full
    exit 0
}
if (-not $Docx) {
    Get-Help $MyInvocation.MyCommand.Path -Full
    exit 1
}

function Get-NewPath([string]$Value) {
    if (-not $Value) { return $null }
    $full = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Value)
    if ((Test-Path -LiteralPath $full) -or -not (Test-Path -LiteralPath (Split-Path -Parent $full) -PathType Container)) {
        throw "Expected a new path in an existing parent directory: $full"
    }
    return $full
}

function Get-RangePage($Range, [switch]$Last) {
    $offset = [int]$Range.Start
    if ($Last) { $offset = [Math]::Max($offset, [int]$Range.End - 1) }
    return [int]$document.Range($offset, $offset).Information(3)
}

function Get-ParagraphPages($Range) {
    return [ordered]@{first = (Get-RangePage $Range); last = (Get-RangePage $Range -Last)}
}

function Test-Caption($Entry, [string]$Pattern) {
    $match = [regex]::Match($Entry.line, $Pattern, 'IgnoreCase')
    if (-not $match.Success) { return $false }
    if ($match.Value -match '[:.\u2013\u2014]\s*$' -or
        $Entry.line.Substring($match.Index + $match.Length) -match '^\s*[:.\u2013\u2014]') { return $true }
    $style = $Entry.range.Style
    if ($null -ne $style -and $style.NameLocal -eq $document.Styles.Item(-35).NameLocal) { return $true }
    foreach ($captionField in $Entry.range.Fields) {
        if ($captionField.Code.Text -match '^\s*SEQ\s+') { return $true }
    }
    return $false
}

function Write-NewJson([string]$File, $Result) {
    $bytes = [Text.Encoding]::UTF8.GetBytes(($Result | ConvertTo-Json -Depth 12))
    $stream = [IO.File]::Open($File, [IO.FileMode]::CreateNew)
    try { $stream.Write($bytes, 0, $bytes.Length) }
    finally { $stream.Dispose() }
}

function Test-OwnedWindow([long]$Handle, $ProcessInfo, $PriorIds, $Birth) {
    if (-not $Handle -or !$ProcessInfo -or $ProcessInfo.Id -in $PriorIds) { return $false }
    [uint32]$actual = 0
    [void][ManuscriptWordPid]::GetWindowThreadProcessId([IntPtr]$Handle, [ref]$actual)
    $live = Get-Process -Id $ProcessInfo.Id -ErrorAction SilentlyContinue
    return ($actual -eq $ProcessInfo.Id -and $null -ne $live -and $live.StartTime -eq $Birth)
}

function Get-BodyPage($Doc, $Name, $Pages) {
    if (!$Doc.Bookmarks.Exists($Name)) { throw "Missing body bookmark: $Name" }
    $span = $Doc.Bookmarks.Item($Name).Range
    if ($span.StoryType -ne 1) { throw "Bookmark outside main story: $Name" }
    while ($span.End -gt $span.Start) {
        $last = $Doc.Range(($span.End - 1), $span.End).Text
        if ($last -notmatch '^[\s\x00-\x1f]*$') { break }
        $span.End = $span.End - 1
    }
    if ($span.End -le $span.Start) { throw "Empty body bookmark: $Name" }
    # wdActiveEndPageNumber counts from the document start, ignoring section numbering.
    # Locate the physical start without GoTo, which can activate a hidden window.
    $pos = [int]$span.End - 1
    $physical = [int]$Doc.Range($pos,$pos).Information(3)
    if ($physical -lt 1 -or $physical -gt $Pages) { throw 'Physical page unavailable.' }
    $low = 0
    $high = $pos
    while ($low -lt $high) {
        $mid = [int][Math]::Floor(($low + $high) / 2)
        if ($Doc.Range($mid,$mid).Information(3) -lt $physical) { $low = $mid + 1 }
        else { $high = $mid }
    }
    $result.body_page_start = $low
    $result.body_last_position = $pos
    return $physical
}

$word = $null
$document = $null
$owned = $null
$verifiedOwner = $false
$lock = $null
$locked = $false
$staging = $null
$sourceHash = $null
$source = $null
$reportPath = $null
$result = [ordered]@{status = 'fail'; findings = @(); open_and_repair = $false}
try {
    if ([Threading.Thread]::CurrentThread.GetApartmentState() -ne 'STA') {
        throw 'Run from Windows PowerShell with -STA.'
    }
    $source = (Resolve-Path -LiteralPath $Docx).ProviderPath
    if ([IO.Path]::GetExtension($source) -ine '.docx') { throw 'Input must be a DOCX file.' }
    $sourceHash = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash
    $reportPath = Get-NewPath $ReportJson
    $emfPath = Get-NewPath $ExportEmfDir
    $donorPath = Get-NewPath $RefreshedDocx
    if (@($reportPath, $emfPath, $donorPath | Where-Object { $_ } | Select-Object -Unique).Count -ne
        @($reportPath, $emfPath, $donorPath | Where-Object { $_ }).Count) {
        throw 'The report, EMF directory and donor need separate paths.'
    }
    if ($ZoteroRefresh -and (-not $donorPath -or -not $ZoteroExpectedRegex)) {
        throw 'Zotero refresh requires -RefreshedDocx and a verified -ZoteroExpectedRegex completion marker.'
    }
    if (-not $ZoteroRefresh -and ($donorPath -or $ZoteroTemplate -or $ZoteroExpectedRegex -or $ZoteroStaleRegex)) {
        throw 'Refresh options require -ZoteroRefresh.'
    }
    $workingParent = (Resolve-Path -LiteralPath $WorkDir).ProviderPath
    $staging = Join-Path $workingParent ('word-com-' + [Guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($staging)
    $copy = Join-Path $staging 'staged.docx'
    [IO.File]::Copy($source, $copy)
    [IO.File]::SetAttributes($copy, [IO.FileAttributes]::Normal)
    $result.source_sha256 = $sourceHash.ToLowerInvariant()

    Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class ManuscriptWordPid {
    [DllImport("user32.dll", SetLastError=true)]
    public static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint pid);
}
'@
    $lock = New-Object Threading.Mutex($false, 'Local\CivilSciManuscriptWordCom')
    $locked = $lock.WaitOne([TimeSpan]::FromSeconds(10))
    if (-not $locked) { throw 'Another isolated Word inspection is starting in this session.' }
    $previous = @(Get-Process WINWORD -ErrorAction SilentlyContinue)
    $previousIds = @($previous | ForEach-Object Id)
    $result.preexisting_word_pids = $previousIds
    $births = @($previous | ForEach-Object { "$($_.Id)/$($_.StartTime.Ticks)" })
    $result.previous_identity = $births
    $result.hwnd = $null
    $result.pids_open = @()
    $started = Get-Date
    $createdWord = New-Object -ComObject Word.Application
    $currentSession = (Get-Process -Id $PID).SessionId
    $candidates = @(Get-Process WINWORD -ErrorAction SilentlyContinue | Where-Object {
        $_.Id -notin $previousIds -and $_.SessionId -eq $currentSession -and
        $_.StartTime -ge $started.AddSeconds(-1)
    })
    if ($candidates.Count -ne 1 -or $createdWord.Documents.Count -ne 0) {
        throw 'Could not establish an exclusive new Word COM process; no existing instance was modified.'
    }
    $owned = $candidates[0]
    $proc = Get-CimInstance Win32_Process -Filter ('ProcessId=' + $owned.Id)
    if ($proc.CommandLine -notmatch '(?i)[/-]Automation\b|[/-]Embedding\b') {
        throw 'New Word process was not started as an automation server.'
    }
    $birth = $owned.StartTime
    $result.owned_start = $birth.ToString('o')
    $word = $createdWord
    $result.owned_word_pid = $owned.Id
    $word.AutomationSecurity = 3
    $result.automation_security = [int]$word.AutomationSecurity
    if ($result.automation_security -ne 3) { throw 'Document macro protection unavailable.' }
    $result.refresh_requested = [bool]$ZoteroRefresh
    $word.DisplayAlerts = 0
    $word.ScreenUpdating = $false
    $word.Visible = $false
    $readOnly = -not $ZoteroRefresh
    # ConfirmConversions, ReadOnly, AddToRecentFiles, Visible and OpenAndRepair are explicit.
    $document = $word.Documents.Open($copy, $false, $readOnly, $false, '', '', $false, '', '', 0, 0, $false, $false, 0, $true, '')
    [uint32]$windowPid = 0
    $window = $document.ActiveWindow
    [void][ManuscriptWordPid]::GetWindowThreadProcessId([IntPtr][long]$window.Hwnd, [ref]$windowPid)
    if ($windowPid -ne $owned.Id) { throw "Word document window PID $windowPid differs from owned PID $($owned.Id)." }
    if ($word.Documents.Count -ne 1 -or $document.FullName -ine $copy -or $document.ReadOnly -ne $readOnly) {
        throw 'Unexpected Word document identity or open mode.'
    }
    $result.hwnd = [long]$window.Hwnd
    if (!(Test-OwnedWindow $result.hwnd $owned $previousIds $birth)) { throw 'Ownership changed during Open.' }
    $verifiedOwner = $true
    $result.pids_open = @(Get-Process WINWORD | ForEach-Object Id)
    $result.source_opened_read_only_copy = $readOnly
    $result.word_version = $word.Version
    $result.document_window_pid = [int]$windowPid
    $lock.ReleaseMutex()
    $locked = $false

    for ($i = 1; $i -le $document.Fields.Count; $i++) {
        $field = $document.Fields.Item($i)
        if ($field.Code.Text -match '^\s*(?:INCLUDETEXT|INCLUDEPICTURE|LINK|DDE(?:AUTO)?|DATABASE|RD)\b') {
            throw "External field at character $($field.Code.Start) needs a separate approved inspection."
        }
    }

    if ($ZoteroRefresh) {
        if ($ZoteroTemplate) {
            $template = (Resolve-Path -LiteralPath $ZoteroTemplate).ProviderPath
            if ([IO.Path]::GetFileName($template) -ine 'Zotero.dotm') { throw 'Expected a Zotero.dotm template.' }
            $addin = @($word.AddIns | Where-Object { (Join-Path $_.Path $_.Name) -ieq $template })
            if ($addin.Count -eq 0) { $null = $word.AddIns.Add($template, $true) }
        }
        $addin = @($word.AddIns | Where-Object { $_.Name -ieq 'Zotero.dotm' -and $_.Installed })
        if ($addin.Count -ne 1) { throw 'Expected one loaded native Zotero.dotm add-in.' }
        if ($document.Content.Text -match $ZoteroExpectedRegex -and -not $ZoteroStaleRegex) {
            throw 'The expected refresh marker is already present. Supply a stale marker or a discriminating completion marker.'
        }
        if ($ZoteroStaleRegex -and $document.Content.Text -notmatch $ZoteroStaleRegex) {
            throw 'The expected stale marker is absent before refresh.'
        }
        $result.zotero_template = Join-Path $addin[0].Path $addin[0].Name
        if ($ZoteroTemplate -and $result.zotero_template -ine $template) { throw 'Unexpected loaded Zotero template.' }
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $null = $word.Run('ZoteroRefresh')
        do {
            Start-Sleep -Milliseconds 250
            $body = $document.Content.Text
            $complete = $body -match $ZoteroExpectedRegex -and (-not $ZoteroStaleRegex -or $body -notmatch $ZoteroStaleRegex)
        } until ($complete -or $clock.Elapsed.TotalSeconds -ge $RefreshWaitSeconds)
        if (-not $complete) { throw 'Zotero refresh did not produce the expected visible result.' }
        $result.zotero_refresh_marker_verified = $true
    }

    $fieldResult = [int]$document.Fields.Update()
    $result.fields_update = $fieldResult
    if ($fieldResult -ne 0) { $result.findings += "Fields.Update returned field index $fieldResult." }
    if ($document.Content.Text -match 'Error!\s*(?:Reference source not found|Bookmark not defined|No text of specified style)|(?:\u9519\u8bef|\u932f\u8aa4)[!\uff01]\s*(?:\u672a\u627e\u5230\u5f15\u7528\u6e90|\u672a\u5b9a\u4e49\u4e66\u7b7e)') {
        $result.findings += 'Visible broken field after update.'
    }

    $window.View.Type = 3
    $document.Repaginate()
    $result.pages = [int]$document.ComputeStatistics(2)
    if ($PSBoundParameters.ContainsKey('BodyEndBookmark')) {
        $result.body_bookmark = $BodyEndBookmark
        $result.body_last = Get-BodyPage $document $BodyEndBookmark $result.pages
    }
    if ($ExpectedPages -and $result.pages -ne $ExpectedPages) {
        $result.findings += "Expected $ExpectedPages pages, found $($result.pages)."
    }

    $paragraphs = New-Object 'System.Collections.Generic.List[object]'
    $captions = New-Object 'System.Collections.Generic.List[object]'
    $chapters = New-Object 'System.Collections.Generic.List[object]'
    $tables = New-Object 'System.Collections.Generic.List[object]'
    $objects = New-Object 'System.Collections.Generic.List[object]'
    $abstractStart = $null
    $abstractEnd = $null
    $pictureAnchors = @{}
    foreach ($shape in $document.Shapes) {
        if ($shape.Type -in @(11, 13)) {
            $anchor = [string]$shape.Anchor.Paragraphs.Item(1).Range.Start
            $pictureAnchors[$anchor] = $true
        }
    }
    foreach ($paragraph in $document.Paragraphs) {
        $range = $paragraph.Range
        $line = $range.Text.Trim([char[]]@(7, 13, 10, 9, 32))
        $heading = $paragraph.OutlineLevel -le 9 -or $line -match $HeadingPattern
        $hasPicture = $pictureAnchors.ContainsKey([string]$range.Start)
        foreach ($shape in $range.InlineShapes) {
            if ($shape.Type -in @(3, 4)) { $hasPicture = $true }
        }
        $paragraphs.Add([pscustomobject]@{range = $range; startpos = $range.Start; endpos = $range.End; line = $line; picture = $hasPicture})
        if ($heading -and $line) { $chapters.Add(@{title = $line; page = (Get-RangePage $range)}) }
        if ($hasPicture) { $objects.Add((Get-ParagraphPages $range)) }
        if ($null -eq $abstractStart) {
            $match = [regex]::Match($line, $AbstractPattern, 'IgnoreCase')
            if ($match.Success) {
                $rawMatch = [regex]::Match($range.Text, $AbstractPattern, 'IgnoreCase')
                $abstractStart = [int]$range.Start + $rawMatch.Length
                $abstractEnd = [int]$range.End
            }
        } elseif ($null -ne $abstractEnd -and $abstractEnd -eq $range.Start) {
            if ($line -match $AbstractEndPattern -or ($heading -and $line)) {
                $abstractEnd = [int]$range.Start - 1
            } else {
                $abstractEnd = [int]$range.End
            }
        }
    }
    $result.abstract_words = $null
    if ($null -ne $abstractStart -and $abstractEnd -ge $abstractStart) {
        $result.abstract_words = [int]$document.Range($abstractStart, $abstractEnd).ComputeStatistics(0)
    }
    if ($AbstractMaxWords -and ($null -eq $result.abstract_words -or $result.abstract_words -eq 0 -or $result.abstract_words -gt $AbstractMaxWords)) {
        $result.findings += "Abstract words unavailable or outside 1-$AbstractMaxWords."
    }

    $step = -1
    if ($FigureCaptionPosition -eq 'Above') { $step = 1 }
    for ($i = 0; $i -lt $paragraphs.Count; $i++) {
        $label = $paragraphs[$i]
        if (-not (Test-Caption $label $FigureCaptionPattern)) { continue }
        if ($label.range.Information(12)) { continue }
        $labelPages = Get-ParagraphPages $label.range
        $centered = [int]$label.range.ParagraphFormat.Alignment -eq 1
        $linked = @()
        for ($j = $i + $step; $j -ge 0 -and $j -lt $paragraphs.Count; $j += $step) {
            $item = $paragraphs[$j]
            if ($item.picture) { $linked += Get-ParagraphPages $item.range; continue }
            if ($item.line) { break }
        }
        if ($label.picture) { $linked += $labelPages }
        $same = $linked.Count -gt 0 -and $labelPages.first -eq $labelPages.last
        foreach ($image in $linked) {
            $same = $same -and $image.first -eq $labelPages.first -and $image.last -eq $labelPages.first
        }
        $captions.Add(@{text = $label.line; first = $labelPages.first; last = $labelPages.last;
                        centered = $centered; same_page = $same; picture_anchors = $linked})
        if (-not $centered -or -not $same) { $result.findings += "Figure caption: $($label.line), centered=$centered, same_page=$same." }
    }

    foreach ($table in $document.Tables) {
        $tableRange = $table.Range
        $tabstart = $tableRange.Start
        $tabend = $tableRange.End
        $rowPages = Get-ParagraphPages $tableRange
        $entry = [ordered]@{first = $rowPages.first; last = $rowPages.last; caption = $null; notes = @()}
        $before = $null
        foreach ($item in $paragraphs) {
            if ($item.endpos -le $tabstart -and $item.line) { $before = $item; continue }
            if ($item.startpos -ge $tabend -and $item.line) {
                if ($item.line -notmatch $TableNotePattern) { break }
                $entry.notes += @{text = $item.line; pages = (Get-ParagraphPages $item.range)}
            }
        }
        if ($before -and (Test-Caption $before $TableCaptionPattern)) {
            $entry.caption = @{text = $before.line; pages = (Get-ParagraphPages $before.range)}
        }
        $entry.same_page = ($null -ne $entry.caption -and $rowPages.first -eq $rowPages.last -and
            $entry.caption.pages.first -eq $rowPages.first -and $entry.caption.pages.last -eq $rowPages.first)
        foreach ($note in $entry.notes) {
            $entry.same_page = $entry.same_page -and $note.pages.first -eq $rowPages.first -and $note.pages.last -eq $rowPages.first
        }
        if ($RequireTableSamePage -and -not $entry.same_page) {
            $result.findings += "Table $($tables.Count + 1), page $($rowPages.first): caption, table or note is missing or spans pages."
        }
        $tables.Add($entry)
    }
    $result.chapters = @($chapters.ToArray())
    $result.figure_captions = @($captions.ToArray())
    $result.picture_anchor_pages = @($objects.ToArray())
    $result.tables = @($tables.ToArray())
    if ($emfPath) {
        [void](New-Item -ItemType Directory -Path $emfPath)
        $sectionCanvases = @(foreach ($section in $document.Sections) {
            $setup = $section.PageSetup
            @{first_page = (Get-RangePage $section.Range); width = [double]$setup.PageWidth; height = [double]$setup.PageHeight;
              margins = @{left = [double]$setup.LeftMargin; top = [double]$setup.TopMargin;
                          right = [double]$setup.RightMargin; bottom = [double]$setup.BottomMargin}}
        })
        $pane = $window.Panes.Item(1)
        $result.canvas = @(for ($number = 1; $number -le $result.pages; $number++) {
            $setup = $sectionCanvases[0]
            foreach ($sectionCanvas in $sectionCanvases) {
                if ($sectionCanvas.first_page -lt $number -or
                    ($sectionCanvas.first_page -eq $number -and $setup.first_page -lt $number)) {
                    $setup = $sectionCanvas
                }
            }
            $page = $pane.Pages.Item($number)
            $file = 'page-{0:D3}.emf' -f $number
            $bits = [byte[]]$page.EnhMetaFileBits
            if ($bits.Length -lt 88) { throw "Word returned an empty EMF for page $number." }
            [IO.File]::WriteAllBytes((Join-Path $emfPath $file), $bits)
            $emfWidth = ([BitConverter]::ToInt32($bits, 32) - [BitConverter]::ToInt32($bits, 24)) * 72.0 / 2540.0
            $emfHeight = ([BitConverter]::ToInt32($bits, 36) - [BitConverter]::ToInt32($bits, 28)) * 72.0 / 2540.0
            if ([Math]::Abs($emfWidth - $setup.width) -gt 3 -or [Math]::Abs($emfHeight - $setup.height) -gt 3) {
                throw "Page $number EMF frame and Word section dimensions differ."
            }
            @{number = $number; file = $file; width = $setup.width; height = $setup.height; margins = $setup.margins}
        })
        Write-NewJson (Join-Path $emfPath 'pages.json') @{canvas = $result.canvas; source_sha256 = $result.source_sha256}
    }
    if ($ZoteroRefresh -and $result.findings.Count -eq 0) {
        $document.Save()
        if (-not $document.Saved) { throw 'Word did not save the staged Zotero donor.' }
        [IO.File]::Copy($copy, $donorPath, $false)
        $result.refreshed_donor_sha256 = (Get-FileHash -LiteralPath $donorPath -Algorithm SHA256).Hash.ToLowerInvariant()
    }
} catch {
    $result.findings += ("Line {0}: {1}" -f $_.InvocationInfo.ScriptLineNumber, $_.Exception.Message)
} finally {
    try {
        $mayQuit = $false
        if ($verifiedOwner -and $document.FullName -ieq $copy -and
            (Test-OwnedWindow $result.hwnd $owned $previousIds $birth)) {
            $document.Close(0)
            $mayQuit = $word.Documents.Count -eq 0
        } elseif ($null -ne $word -and $null -eq $document -and $word.Documents.Count -eq 0) {
            # Some Word builds expose no HWND until a document opens. Never infer it from PID alone.
            $mayQuit = Test-OwnedWindow ([long]$word.Hwnd) $owned $previousIds $birth
        }
        if ($mayQuit -and $word.Documents.Count -eq 0) {
            $word.Quit([ref]0)
        } elseif ($null -ne $createdWord) {
            $result.findings += 'Unsafe ownership or other documents present. Quit withheld.'
        }
    } catch { $result.findings += "Cleanup: $($_.Exception.Message)" }
    $label = $item = $before = $paragraph = $shape = $table = $tableRange = $section = $setup = $addin = $null
    $paragraphs = $window = $pane = $page = $range = $field = $document = $word = $null
    if ($null -ne $createdWord) {
        try { [void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($createdWord) }
        catch { $result.findings += $_.Exception.Message }
        $createdWord = $null
    }
    [GC]::Collect()
    [GC]::WaitForPendingFinalizers()
    [GC]::Collect()
    if ($null -ne $owned) {
        try {
            $result.initial_wait_exited = $owned.WaitForExit(4000)
            $result.owned_word_exited = $result.initial_wait_exited
            if (!$result.initial_wait_exited) {
                $result.exit_retry_ms = 10000
                $result.owned_word_exited = $owned.WaitForExit(10000)
            }
            if (!$result.owned_word_exited) { $result.findings += "Word PID $($owned.Id) still active. Recheck identity after host exit." }
        } catch { $result.findings += "Exit not verified: $($_.Exception.Message)" }
    }
    if ($null -ne $lock) {
        if ($locked) { $lock.ReleaseMutex() }
        $lock.Dispose()
    }
    if ($staging) {
        try {
            $stagedDoc = Join-Path $staging 'staged.docx'
            if ([IO.File]::Exists($stagedDoc)) { [IO.File]::Delete($stagedDoc) }
            [IO.Directory]::Delete($staging, $false)
        } catch { $result.findings += "Could not clear staging directory $staging." }
    }
    if ($sourceHash) {
        $result.source_unchanged = (Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash -eq $sourceHash
        if (-not $result.source_unchanged) { $result.findings += 'Input hash changed during audit.' }
    }
    if ($null -ne $previous) {
        $after = @(Get-Process WINWORD -ErrorAction SilentlyContinue)
        $result.pids_after = @($after | ForEach-Object Id)
        $afterBirths = @($after | ForEach-Object { "$($_.Id)/$($_.StartTime.Ticks)" })
        $result.after_identity = $afterBirths
        if (@($births | Where-Object { $_ -notin $afterBirths }).Count) {
            $result.findings += 'Pre-existing Word process identity changed.'
        }
        $result.preexisting_word_pids_after = @(Get-Process WINWORD -ErrorAction SilentlyContinue |
            Where-Object Id -In $previousIds | ForEach-Object Id)
        if ($result.preexisting_word_pids_after.Count -ne $previousIds.Count) {
            $result.findings += 'The pre-existing Word process inventory changed during audit.'
        }
    }
}
if ($result.findings.Count -eq 0) { $result.status = 'pass' }
if ($reportPath) { Write-NewJson $reportPath $result }
$result | ConvertTo-Json -Depth 12
if ($result.status -eq 'pass') { exit 0 }
exit 1


# Word、Zotero 与 MathType 总装

## DOCX 部件保护与表格

在工作副本上做 OPC ZIP 部件级补丁。用 lxml.etree 保存根 `nsmap` 与 `mc:Ignorable`，检验仅通过属性值引用的前缀仍有声明。保持原关系 ID、内容类型、OLE、预览、书签、章节属性和 XML 子节点顺序。静态核对改动部件白名单与未改动部件全部字节，再做 Word 打开和可见验收。

三线表默认 Times New Roman，表内 9.5 pt、表注 8.5 pt。显式写 `w:rFonts`、`w:sz` 和 `w:szCs`。
用 `w:vertAlign` 保存原生上下标，逐字符校核负号、单位、N/A、希腊字、斜体 Note. 及数字精度。
表区 `m:oMath` 和 `m:oMathPara` 均为 0。表内公式超过简单文本和单级上下标时，先由作者给出等价表述再变换。
顶、中、底线默认 1.5/0.75/1.5 pt。使用末个重复标题行作为中线位置，无标题行标记时用首行。
`--note-pattern` 用于匹配表后相邻的表注块；段落类型、跨页连续性及多段说明按实际文档逐项核对。
Word 依赖样式和相邻边框冲突解析，必须回读最终显示。复杂表格、公式和特殊表格边线例外经原作者确认。

将表题与表体连排，表行用 `cantSplit`。必要时做局部锚点或分页调整。避免表内长段落 `keepNext` 链。
单元格指标通过 `Table ID × case × model × metric × window` 比对，表册同步使用同一证据清单。

## Zotero 原生引用

1. 用 `probe --api-only` 优先从 loopback 本地 API 读目录。启用 Zotero 客户端本地应用通信后验证实际 items GET。
   `probe --db` 解析独立 SQLite 副本，使用不可变只读连接。数据库开放 WAL 或日志时，提供由合法备份工具生成的独立快照。
2. 文献写入先查 DOI 重复。授权后用 `ingest --commit --item` 传核实过的 Zotero `journalArticle` 元数据，Connector 创建后以精确键和 DOI GET 回读。
   使用个人库为当前 Connector 保存目标，以单一写入者运行。连接超时先查库，避免重复提交。
3. 在干净工作稿按需用 Word 插件插入引用和书目，并记录活引数量和条目身份。
   批量注入时构造 begin → instrText → separate → 显示结果 → end，保留独立 `citationID`、真实有序 `uris`、`id/itemData`，使用有效 CSL 和 `ZOTERO_PREF_*`。
4. 隔离启动 Word，以 `-ZoteroRefresh` 在副本中运行 Word 已信任的 `Zotero.dotm` 的 `ZoteroRefresh`，提供新旧可辨识标记。
   用候选的书目编号、样式、Zotero URI 和引用缓存一致性核对刷新效果。
5. 通过 `transplant` 从有活引和书目的纯净工作稿重建候选。供体需具有同一主文的 citationID 与每处按序的 URI 集合。
   工具精准移植复杂域指令与缓存、独立段落书目及属性，部件改动限定为 `word/document.xml` 和 `docProps/custom.xml`。
   书目有新外链、附加对象、嵌套引用或覆盖正文时先调整源结构并审查关系。
6. 从最终主稿按 Zotero 键生成编号表，同步表册或补充材料的静态引用。核对题录、原文、跨文档编号与缺失孤立引用。
   若 SI 沿用主稿编号，以主稿映射复核；若有独立书目，在副本独立刷新并明示编号体系。

示例以工作目录中的稿件与路径为参数。用内容锚点确认插件异步完成，标记正则用目标区段特有的词或编号构造。

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
$tool = Join-Path '.agents/skills/civil-sci-manuscript' 'scripts'
python -B "$tool/zotero_tools.py" probe --api-only --collection 'COLLKEY1' --journal 'Engineering Structures'
powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "$tool/check_word_com_and_emf.ps1" -Docx 'staged-live.docx' -WorkDir 'qa' -ZoteroRefresh -RefreshedDocx 'qa/refreshed.docx' -ZoteroExpectedRegex 'phrase from updated bibliography'
python -B "$tool/zotero_tools.py" transplant 'staged-live.docx' 'qa/refreshed.docx' 'qa/candidate.docx'
```

默认读取一条。加 `--journal` 按给定 scope 分页并依 DOI / Zotero 键去重，别名通过 `--aliases` 传入。
引用嵌入包、SQLite 和账户访问信息限制在授权工作区。
[Zotero API 文档](https://www.zotero.org/support/dev/web_api/v3/basics) · [Connector HTTP 接口](https://www.zotero.org/support/dev/client_coding/connector_http_server)

## MathType 6.9

- 副本执行 `MTCommand_TeXToggle`，先验证当前安装和命令分配。
  旧版转换有约 500 字符边界，按最大输入设测试。压缩无语义排版命令，保留原 TeX 与差异记录。
- 对旧版 `\star` 失真，用经视觉确认的 `*` 表示同一数学记号。对 †、多级上下标和粗斜体做 Word、原生式与预览对照。
- 原生对象核 `Equation.DSMT4` ProgID、非空 Equation Native 流、OLE 文件、WMF/EMF 预览、关系 ID、内容类型和哈希。
  工具的 MathType 计数来自 ProgID，原生流与预览仍需包内复核。
- 迁移到 SI 时建立旧式号 → 新式号关系，按期刊示例生成 `(S.1)`。
  同文档 REF 与 GOTOBUTTON 指向有效书签，按名称和 ID 回读；跨文件引用写定稿编号和文档归属。
- 需要验证自动重排时，在一次性副本增式后重新编号，逐式检查书签、引用和结果。最终候选保持经审核的 OLE 对象。

## 原生 Word、EMF、留白与补充材料

Word 用新进程和独立工作副本。比对启动前和退出后的用户 Word PID，验证 COM 窗口归属、文档路径、只读方式及 `OpenAndRepair=false`。
`Fields.Update()==0` 后复查失效结果，并以 Word `ComputeStatistics` 获取页数和摘要词数。
图题默认下置且居中，按相邻锚点查同页。浮动跨图组、异常锚点和版面实际位置应在 Word 输出中核实。

原生 PDF 导出挂起时，可从 `ActiveWindow.Panes.Item(1).Pages.Item(i).EnhMetaFileBits` 导出 EMF。
每页记录 Word 物理尺寸与边距，同匹配的 EMF 通过 QA PDF 重建。该 PDF 为等尺渲染验收件。
先在副本核页数和底部墨迹，再以缩略图逐页目检。COM 超时清理前核对已记录的进程归属和启动时刻。

留白默认按 `(纸页底 − 版心最后有效墨迹底) / 纸页高` 计算，项目参考上限 0.35。
`--basis body` 改用版心高度。选中正文页，按实际左右边距遮掉行号，上下排除页眉页脚；残余位置用 JSON 坐标遮罩。
全空白正文页单独判失败。附件、参考文献连续处和章节末页按约定审批取舍。

从冻结主稿克隆 SI，保留可用模板、关系、文献和公式对象，按分流清单迁移。
核对图、表、节与方程的新旧编号，检查主文式与附件式都能回源。
先按内容结构压页，调整横图、段距与对象组；每轮复验字号、实际页场、书签和版面，最后用同一候选哈希冻结交付。


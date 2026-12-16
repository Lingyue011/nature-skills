# 图件物理尺寸、字号及四层 QA

## 按实际置入宽制图

1. 从主文版心与栏目确定每幅图允许的实际置入宽、高及环绕方式。
2. 以毫米设定源画布、子图轴框、外边距与图例位置。导出 PNG、可读文本 SVG 和同源 QA PDF。
3. PNG 默认 600 dpi，像素数为 `round(width_mm * dpi / 25.4)`。复核 DPI 与像素量化差，SVG/QA PDF 用于核验物理尺寸。
4. Word DrawingML `wp:extent/@cx,@cy` 使用 EMU，毫米为 EMU 除以 36000。逐图读取实际值、裁切、原比例及嵌入哈希。旧版 VML 按其 point、inch 或物理单位读取。
5. 物理 1:1 以同一源画布和 Word 置入范围为准。需要缩放时按 `有效字号 = 源字号 × 置入宽 / 源画布宽` 复算，检查水平与垂直缩放一致。裁切、非等比拉伸、Word 嵌套变换需复核有效绘制范围。
6. 各类别单独设下限。数学上下标、独立标注、颜色条、地图标尺和图内段落逐项确认。阈值例外记录图号、原因、最终实测值和批准人。

| 文本角色 | 1:1 默认设计点数 |
| --- | ---: |
| 分图题 | 10.5 |
| 轴题 | 10 |
| 刻度 | 9 |
| 共用图例 | 9.5 |
| 独立标注 | 至少 8.5 |

以版式清单中的阈值验收，可按期刊与稿型调整。
避免 `bbox_inches='tight'` 等自动导出裁片改变承诺的尺寸。
例如 10 pt 的文字随 160 mm 画布缩到 128 mm 后为 8.0 pt，即使位图 DPI 不变。

## 物理压页与面板顺序

维护 `panel_id → letter → data_key`。先试横排、共享图例、短题、简化刻度与盘活图内空区。
行优先检查左到右、上到下顺序，再检查分图标注和正文引用。不同单位、响应方向、时间基准使用独立轴标。
保留照片、云图和扫描图的比例及色标。确定是否拆分主文/补充材料后，再更新整图编号和跨文件引用。

## Dual-End Per-Box Quantitative Aspect-Ratio Hard Gate

滞回、时程、包络、散点、定量剖面和误差对比等坐标图按 `H_box / W_box = 0.850` 设计。以坐标框线之间的尺寸为准，排除轴题、刻度、图例及画布留白。源图和 Word 置入端都须通过闭区间 `0.85 ± 0.03`（`[0.82, 0.88]`）。混合图逐框独立判定，禁止按排或全图取平均。

非定量元素逐项登记 `category` 和非空 `exemption_reason`。允许类别为 `photo`、`spatial_field`、`schematic`、`colorbar`、`scale_bar` 和 `table_graphic`。豁免只适用于比例，图源、置入哈希和变换仍须核验。需要控高时收窄坐标框并按设计比例重算框高，或调整留白、间距与排布。禁止在固定框宽下独立压低框高。

在 `figures[]` 为每处置入登记以下字段。同一源图有多处置入时，每处使用独立的 `figure_id` 和位置。

| 字段 | 定义 |
| --- | --- |
| `figure_id` | 文档内唯一、非空的图件置入标识 |
| `word_image_index`、`word_part` | 置入顺序从 1 开始，各 Word 部件独立编号。`word_part` 默认 `word/document.xml`，页眉、页脚、脚注、尾注或批注中的图使用实际部件名。OLE 预览及兼容回退不计入 |
| `source_png`、`source_svg` | 同源导出的 PNG 和 SVG，路径相对清单。按部件、置入顺序和实际 `word/media/*` 哈希匹配 |
| `sha256` | 对象 `{"png": "...", "svg": "..."}`，取两份源文件原始字节的 SHA-256。置入项及其 SVG 备用资源均须匹配对应格式的哈希 |
| `canvas_mm` | SVG 画布的 `[宽, 高]`，单位 mm |
| `panels[].panel_id`、`category` | 图内唯一面板标识，以及 `quantitative` 或上述豁免类别 |
| `panels[].svg_axes_id`、`box_mm` | 定量面板填写 SVG 轴组 ID 和源画布左上角坐标 `[x, y, 宽, 高]`，单位 mm。豁免面板有轴组时也登记其 ID，其他情况可填 `null`。定量框位置和尺寸及画布尺寸逐项按 0.01 mm 复核 |
| `panels[].exemption_reason` | 豁免面板必填非空理由，定量面板可填 `null` |

SVG 用 `width`、`height` 和 `viewBox` 还原物理坐标。每个轴组用 `axes_<数字>` 命名，或者在有 ID 的 `<g>` 上加 `data-figure-axes`，便于查出遗漏登记。每个定量轴组的裁切证据为实际引用、使用 `userSpaceOnUse` 的单矩形 `clipPath`，并用组内轴背景的闭合矩形路径或 `rect` 交叉校验。以首个绘制子元素（含 Matplotlib `patch_<数字>` 包装）或一个带 `data-axes-background` 的直接子元素标识背景。SVG 支持可还原的平移、沿坐标轴缩放和对角矩阵。

Word 从 `wp:extent` 取实际置入宽高。无裁切且可还原时，以画布缩放分量复算各框。

```text
R_src    = H_box / W_box
R_placed = (H_box / W_box) * (H_placed / H_src) / (W_placed / W_src)
```

未登记图片或轴组、未分类、缺框、哈希不符、非零 `a:srcRect`、以及无法忠实还原的裁切或变换均判 FAIL。常见例子包括没有对应物理范围的组图、斜切和旋转。Python 工具用结构化结果列出 `figure_id`、`panel_id`、`src_box_mm`、`R_src`、`placed_box_mm`、`R_placed` 和失败原因。无法量得的值记为 `null`，可量得的框为 `[x, y, 宽, 高]`。任一硬门失败退出 1。

```powershell
$env:PYTHONDONTWRITEBYTECODE = '1'
python -B scripts/audit_docx_health.py inputs/draft.docx --figure-manifest assets.json --json
```

`--figure-manifest` 启用比例门。`--assets` 继续用于原字号与置入尺寸检查，可与比例门同时传入同一份清单。如已按期刊要求确定其他比例带，可传 `--box-ratio-min` 和 `--box-ratio-max`。

## 四层 QA

| 层 | 证据 |
| --- | --- |
| 1 · 资产和锚点 | 图号、部件关系、嵌入 SHA-256、源图、生成脚本与输入哈希，按最终 Word 顺序回读 |
| 2 · 几何和排版 | PNG 像素包围盒、SVG/PDF 字框和描边、图例、轴框、分图题基线、边界与实际字号；允许的曲线重叠经语义核验 |
| 3 · 数据和坐标 | 冻结数组哈希或逐元素值，按系列做点数、端点和标记比对；需要时去 SVG 变换逆映射坐标，按线性或对数轴回算；照片用图像回归 |
| 4 · 目视 | 全图按置入宽与原比例检查，包含观测符号、遮挡、裁剪、图例、色标和留白，再看 Word 全页和局部 |

归一化坐标误差可用 `1e-7` 作起点，数据精度、物理单位和出图坐标量化决定实际容差。
每次重排重验图号、面板序列、数据和最终页布局。
静态体检负责 OOXML 尺寸和全图最小有效字号，源曲线逆映射和分类字号门由项目绘图程序与审阅记录提供。

## 资产清单与工具

`word_image_index` 按主文图形置入顺序从 1 开始。同一图文件出现多次时每处都设索引。
`svg` 相对资产清单文件解析。简单文本属性、可继承字号以及常见矩阵、旋转和平移可读回。
用 CSS 类、文字路径、符号引用或特殊字体变换时，取源 QA 量到的 `source_min_pt` 和 `source_width_mm`。
对裁切、非等比、嵌套变换提供复核后的 `placement_font_scale`。
只对确实无任何文字的图设 `no_text: true`。
设置 `--require-figure-typography` 将没有量化证据的图作为未通过。


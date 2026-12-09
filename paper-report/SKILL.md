---
name: paper-report
description: 把一篇论文 PDF、全文或已有精读材料制成可用于组会、课程或研究笔记的中文图文文献阅读报告，以可下载的单文件 HTML 交付。适用于文献阅读报告、论文阅读报告、论文读书报告、单篇论文汇报材料。采用“Python 脚本拆解解析 + 分模块填结构化 JSON + 模板确定性渲染”流水线，围绕研究问题、方法、实验结果、结论边界与复现展开，自动内嵌高清原图并保留可回查的原文定位；内置原图裁剪目视校验与无边框表格兜底读取流程。
---

# 文献阅读报告（脚本骨架 + 模型填血肉 · 单文件 HTML 图文精读版）

将用户上传的论文 PDF、TXT 或 Markdown 材料，通过本 Skill 内置的 **Python 解析脚本 + 精美离线 HTML 模板**，生成一份**可直接用于组会汇报、课程报告或科研笔记的单文件 HTML 中文图文精读报告**。

## 铁律（必须严格遵守）

1. **严禁手写 HTML / CSS / JavaScript**：页面布局、深浅色主题、目录导航、字号缩放、关键词搜索、图片 Lightbox 放大与打印样式均已固化在 `templates/report_template.html` 中，**必须**由 `scripts/render_report.py` 合成最终 HTML。
2. **严禁跳过提取脚本**：必须先运行 `scripts/extract_pdf.py` 将 PDF 拆成纯文本分块与原图 PNG，绝不靠肉眼猜测全文或手写临时截图标脚本。
3. **严禁偷懒或占位**：所有章节内容、数据指标、对比表格、图表解读必须来自原文分块；禁止出现 `TODO`、`待补充`、`此处省略` 等占位字样。
4. **分模块写入 JSON（防长输出截断）**：不要试图在一次工具调用里输出上千行巨型 JSON，务必拆成 5–7 个小 JSON 文件写入 `<workdir>/parts/`，由渲染脚本自动按文件名顺序合并。
5. **原图裁剪必须目视校验**：自动裁剪框经常吞进相邻表格或正文，必须用联系表逐张确认后再写 `figure` 块（见第 1.1 步）。
6. **表格提取为空不等于没有表格**：无边框矢量表格 `find_tables()` 会返回空，必须改用页面渲染后目视读取（见第 1.2 步），不得在报告里省略表格。
7. **数据必须逐条核对**：报告中的对比表、指标数值要对照原文页面图片核实，避免转写错误。

> **纯文本模型兼容说明（如 DeepSeek 等无识图能力环境）**：若当前模型不支持直接读图，生成联系表或渲染原页后，请**提示用户本地快速扫一眼联系表确认图片裁剪是否完整**（遇到无边框表格时可请用户核对原页或跳过该表并标注原因），确认后即可继续生成报告，不要因无法看图而卡住流程。

---

## 标准 4 步执行流水线

设本 Skill 所在目录为 `<SKILL_DIR>`，工作目录为 `<WORKDIR>`（例如 `./baogao_work`）。

### 第 1 步：运行解析脚本拆解 PDF 与提取原图

```bash
python "<SKILL_DIR>/scripts/extract_pdf.py" "<论文PDF路径>" --out "<WORKDIR>"
```

脚本会自动完成：
- 按学术论文单/双栏正确阅读顺序提取全文，切分为每块 ≤ 3400 字符的 `<WORKDIR>/chunks/chunk_001.txt` … 并附带 `[PDF p.X]` 页码标签；
- 自动检测所有 `Fig.` / `Figure` 图注并裁剪高清原图至 `<WORKDIR>/figures/fig_*.png`，生成 `<WORKDIR>/figures/figures_manifest.json`；
- 输出 `<WORKDIR>/manifest.json`（含页数、检测到的章节目录、分块清单、图表与表格清单）。

> 如环境缺少 PDF 解析库，先执行 `python -m pip install pymupdf pillow` 后重试（注意用 `python -m pip`，避免 `pip` 与 `python` 指向不同解释器）。

#### 1.1 原图裁剪目视校验（必做）

```bash
python "<SKILL_DIR>/scripts/contact_sheet.py" --dir "<WORKDIR>/figures" --out "<WORKDIR>/figures_contact.png"
```

打开联系表逐个缩略图确认：**只含目标图本身、边缘未被裁断、没有混入相邻表格或正文**。发现问题用下面的命令重裁后重新生成联系表复核：

```bash
python "<SKILL_DIR>/scripts/crop_figure.py" --pdf "<论文PDF路径>" --page <页码> --box <x0,y0,x1,y1> --out "<WORKDIR>/figures/fig_N.png"
```

（`--box` 为页面归一化坐标 `x0,y0,x1,y1`；若某条目其实是提取脚本误抓的正文块，直接在 `figures_manifest.json` 中删除。）

#### 1.2 表格与关键数据的兜底读取

部分 PDF 的表格是**无边框矢量绘制**，自动提取会返回空；关键指标也可能只在图里。此时渲染页面后目视读取：

```bash
python "<SKILL_DIR>/scripts/render_page.py" --pdf "<论文PDF路径>" --pages 3,8,12,13 --dpi 200 --out "<WORKDIR>/tmp_pages"
```

需要局部放大时加 `--clip x0,y0,x1,y1`（页面归一化坐标）与更高 `--dpi`。

### 第 2 步：分批精读文本分块（每次读 2–3 块）

1. 先读取 `<WORKDIR>/manifest.json`，掌握论文总页数、章节结构、图表列表（`fig_id` 与英文图注）和检测到的表格。
2. 按顺序分批读取 `<WORKDIR>/chunks/chunk_001.txt` …（**每次只读 2–3 个分块**，避免上下文过载遗漏细节），重点记录：
   - 论文元数据（期刊/会议、卷期页码、DOI、全部作者与单位、研究边界 Scope）；
   - 定量数据、数据集清单、核心方法对比、实验指标、消融/评述结论；
   - 每一节对应的 `Sec. X / PDF p. Y` 定位信息；
   - 每张原图（`fig_1`, `fig_2`, …）的图内坐标轴/模块要素与核心科学结论。

### 第 3 步：按模块填写 JSON（写入 `<WORKDIR>/parts/`）

先查看 `<SKILL_DIR>/references/schema_example.json` 确认字段格式，然后**逐文件写入** `<WORKDIR>/parts/`（每个文件仅 40–100 行，小步稳跑）：

1. **`00_hero.json`**（顶部论文速览卡片）：
   - 必须包含 `hero` 对象：`page_title`、`topbar_badge`、`topbar_title`、`kicker`、`title_zh`、`title_en`、`tldr`（一句话核心贡献，支持 `**加粗**`）、`kpis`（**4 张核心指标卡**）、`meta_lines`（作者与单位、论文类型与定位、明确的研究边界 Scope）。
2. **`01_bg.json`**（1. 研究背景、领域格局 / 数据集汇总）：
   - 包含 `card`（双轮驱动/核心痛点）、背景要点、重要引言图表（`figure_grid` 双图并排或 `figure` 单图）、开源/实验数据集汇总 `table`。
3. **`02_framework.json`**（2. 核心框架 / 总体架构 / 分类体系）：
   - 拆解论文总纲结构、问题定义、核心架构图或分类树 `figure`（配 `read` 图内要素导读 + `takeaway` 精读批注）。
4. **`03_methods.json`**（3. 核心方法与实验结果深度剖析）：
   - 按论文主体章节拆分为若干 `subheading`（`toc_l2` 自动入目录）；
   - 综合使用 `table`（方法/子任务/代表文献/优缺点或主实验对比表）、`mini_cards`（`columns: 2` 或 `3` 对比多路线/多发现）、`figure` / `figure_grid`（嵌入核心结果图与机制图）。
5. **`04_limits.json`**（4. 结论边界与开放性挑战）：
   - 使用 `callout`（`style: "warn"`）给出客观的结论边界与方法论反思；
   - 嵌入相关展望原图（如有），并用 `card`（`ordered` 列表）系统梳理局限性与未来趋势。
6. **`05_repro.json`**（5. 复现切入点与组会讨论启发）：
   - 使用 `callout`（`style: "ok"`）总领，再以 `mini_cards`（`columns: 2`，4 张卡片）给出可落地的基准数据集、核心模块复现、指标/损失函数切入点与工程扩展建议。
7. **`06_locator.json`**（6. 可回查的原文章节与页码定位表）：
   - `id` 设为 `"sec-locator"`，用 `table` 列出 `["报告主题", "对应原文章节", "原文页码（PDF 页 / 期刊页）", "关键图表与表格"]`，覆盖从摘要到参考文献全部主要章节。

> **支持的全部 `blocks` 类型**：`subheading`、`paragraph`、`card`（支持 `title`/`paragraphs`/`bullets`/`ordered`）、`callout`（`style: "warn" | "ok"`）、`mini_cards`（`columns: 2 | 3`）、`figure`、`figure_grid`（`columns: 2`）、`table`。所有文本字段均支持 `**加粗**`、`*斜体*`、`` `行内代码` `` 和 `\n` 换行。

### 第 4 步：校验并合成最终单文件 HTML

```bash
python "<SKILL_DIR>/scripts/render_report.py" \
  --parts-dir "<WORKDIR>/parts" \
  --figures "<WORKDIR>/figures/figures_manifest.json" \
  --out "<第一作者>_<年份>_<简称>_Reading_Report.html"
```

- 渲染脚本会自动执行**质量门禁校验**：检查元数据完整性、占位符偷懒检测、页码定位表、以及是否有提取出的原图被遗漏。
- 如出现 `[FAIL]`，必须修复对应 JSON 文件后重新运行直到返回 `[OK]`（退出码 0）。
- 渲染后建议用浏览器自动化截图抽查：图片是否全部内嵌（无 `fig-placeholder`）、表格是否溢出、目录锚点是否可跳转。

### 交付给用户

向用户提供最终生成的单文件 `.html` 路径，并简要汇报：
- 报告涵盖的核心章节、嵌入的高清原图数量与核心表格；
- 论文最值得组会讨论的 2–3 条核心洞察。

---

## 常见坑速查

| 现象 | 原因 | 处理 |
|---|---|---|
| 图片里混进表格或正文 | 自动裁剪框过大 | `contact_sheet.py` 定位 + `crop_figure.py` 重裁 |
| 图片下半部分被裁掉 | 裁剪框下边界过小 | 重裁时放宽 `y1`，并重新生成联系表复核 |
| 表格内容全空 | 表格为无边框矢量绘制 | `render_page.py` 渲染页面后目视读取 |
| 渲染报“原图未找到” | manifest 条目与文件名不一致 | 核对 `figures_manifest.json` 的 `file` 字段，删除误抓条目 |
| `pip install` 装上了却 import 失败 | `pip` 与 `python` 指向不同解释器 | 一律用 `python -m pip install ...` |

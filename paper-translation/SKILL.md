---
name: paper-translation
description: 文献翻译（单文件 HTML 双语对照版）。采用“Python 脚本拆解全文/原图/参考文献 + 分块逐段精准翻译 + 防偷懒质检 + 模板确定性渲染”流水线，将英文论文 PDF 制成逐段英中对照、原图表随文内嵌、含中文图注导读、双语表格、四模式阅读切换与参考文献双向跳转的可下载单文件 HTML。适用于中英版文献对照报告、双语对照版、全文图文对照翻译。
---

# 文献翻译（脚本骨架 + 分块填译 · 单文件 HTML 双语对照版）

将用户上传的英文学术论文 PDF，通过本 Skill 内置的 **Python 拆解脚本 + 防偷懒质检脚本 + 精美离线双语模板**，制作成一份**逐段无遗漏、原图随文内嵌、带参考文献双向跳转与四种阅读模式的单文件 HTML 英中双语精读版**。

## 铁律（必须严格遵守）

1. **严禁手写 HTML / CSS / JavaScript**：四阅读模式切换（左右对照 / 上下对照 / 仅中文 / 仅英文）、深浅色主题、字号缩放、左侧目录、全文搜索、图片 Lightbox 放大、正文 `[编号]` 点击跳转与右下角 `↩ 返回原文位置` 悬浮按钮全部由 `templates/bilingual_template.html` 与 `scripts/render_bilingual.py` 自动生成。
2. **严禁跳段、概括或偷懒**：必须逐个打开并填完 `<WORKDIR>/chunks/chunk_001.json` … 中**每一条**的 `"zh"` 字段，严禁删除条目、合并段落或写入“此处省略”“同上”等字样；正文中的 `[1]`、`[2], [3]` 等引用编号必须在中文译文中原样保留，渲染脚本会自动将它们转为双向跳转超链接。
3. **严禁人工搬运参考文献**：`scripts/extract_pdf.py` 已自动提取全部参考文献至 `references.json`，无需模型浪费任何 Token 去抄写或翻译参考文献列表。
4. **每次只翻 1 个分块文件**：每个 `chunk_XXX.json` 仅约 5–8 段（~1800 英文字符），逐个文件读取并写回 `"zh"`，绝不试图把多块拼在一次超长输出中。

---

## 标准 4 步执行流水线

设本 Skill 所在目录为 `<SKILL_DIR>`，工作目录为 `<WORKDIR>`（例如 `./fanyi_work`）。

### 第 1 步：运行解析脚本拆解 PDF、原图、表格与参考文献

```bash
python "<SKILL_DIR>/scripts/extract_pdf.py" "<论文PDF路径>" --out "<WORKDIR>"
```

脚本会自动生成：
- `<WORKDIR>/manifest.json`：论文总览与分块清单；
- `<WORKDIR>/paper_meta.json`：标题、期刊信息、作者/单位、摘要、关键词的英文原文及待填中文槽位；
- `<WORKDIR>/outline.json`：全文章节与子节大纲（`title_en` 已填，`title_zh` 待填）；
- `<WORKDIR>/chunks/chunk_001.json` … `chunk_0NN.json`：按阅读顺序切好的小批量正文段落/列表块（每块 5–8 条，仅需填 `"zh"`，参考 `<SKILL_DIR>/references/chunk_example.json`）；
- `<WORKDIR>/figures/fig_*.png` 与 `<WORKDIR>/figures/figures_manifest.json`：自动裁剪好的高清原图及位置锚点（待填 `caption_zh` 与 `note_zh` 图内要素导读）；
- `<WORKDIR>/tables/tables_data.json`：检测到的表格及预提取单元格（待补全/译为双语表头与中文内容）；
- `<WORKDIR>/bios.json`（如有作者简介，待填 `"zh"`）与 `<WORKDIR>/references.json`（已自动提取完毕，无需编辑）。

> 如环境缺少 PDF 解析库，先执行 `pip install pymupdf pillow` 后重试。

### 第 2 步：分块精准翻译（小步快跑，零遗漏）

按顺序逐文件完成以下填空（只修改对应的中文/结构字段，**不要改动 `id`、`section_id`、`after_item_id` 与原始英文 `en`**）：

1. **填元数据与大纲**（2 个极小文件）：
   - `paper_meta.json`：补全 `page_title`、`topbar_badge`（如 `IEEE TSG 2019 · 双语精读`）、`topbar_title`、`journal_line`、`title_zh`、`authors_en`、`affiliations_zh`、`timeline_zh`、`abstract_zh`、`keywords_zh`（可参考 `front_matter_raw_preview`）。
   - `outline.json`：为每个章节填写准确的学术中文标题 `title_zh`（如 `一、引言`、`A. 文献计量分析`）。
2. **填图注导读与双语表格**（2 个小文件）：
   - `figures/figures_manifest.json`：为每张图填 `caption_zh`（中文图注）与 `note_zh`（中文图内信息导读：解释横纵轴、图例、核心模块含义）。如某图挂载位置不准确，可微调其 `section_id` / `after_item_id`。
   - `tables/tables_data.json`：如有表格，补全 `caption_zh`、双语表头 `headers`（如 `["数据集名称 (Name)", "简要描述 (Brief Description)", ...]`）与整理好的 `rows`（保留 `[n]` 文献编号）。
3. **逐块翻译正文与作者简介**：
   - 依次打开 `chunks/chunk_001.json`、`chunk_002.json` … 直至最后一个分块；
   - **每次处理 1 个分块文件**，逐条高质量直译并写回 `"zh"` 字段，保持专业术语前后统一、保留原文中的 `[n]` 引用编号与公式符号；
   - 如 `bios.json` 非空，同样逐条填完 `"zh"`。

### 第 3 步：运行防偷懒质检脚本（必须通过）

```bash
python "<SKILL_DIR>/scripts/check_progress.py" "<WORKDIR>"
```

- 脚本会自动扫描全部元数据、大纲、每一个正文分块条目、每一张图注导读、表格和作者简介，拦截**空译文、漏译、省略号偷懒、把长段敷衍成一句话总结**等问题。
- 若返回 `[INCOMPLETE]`，按输出清单逐条补齐后重跑，**直到输出 `[PASS]`（退出码 0）**。

### 第 4 步：确定性合成最终单文件 HTML

```bash
python "<SKILL_DIR>/scripts/render_bilingual.py" \
  --workdir "<WORKDIR>" \
  --out "<第一作者>_<年份>_<简称>_Bilingual.html"
```

- 如需微调某张原图的裁剪框，运行单行命令重裁后重新执行 `render_bilingual.py` 即可：
  ```bash
  python "<SKILL_DIR>/scripts/crop_figure.py" --pdf "<论文PDF路径>" --page <页码> --box <x0,y0,x1,y1> --out "<WORKDIR>/figures/fig_1.png"
  ```

### 交付给用户

向用户提供最终生成的单文件 `.html` 路径，并简要汇报：
- 已完成的章节数、英中对照段落总数、随文内嵌的原图与双语表格数量，以及自动关联双向跳转的参考文献条数；
- 提醒用户顶部支持一键切换 **左右对照 / 上下对照 / 仅中文 / 仅英文**、深浅色主题、字号调节与搜索高亮。

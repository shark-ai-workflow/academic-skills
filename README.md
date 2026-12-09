# Academic Skills (`shark-ai-workflow`)

面向科研与学术文献精读的 Agent Skills 合集，采用 **「Python 脚本确定性解析与渲染 + 模型分块结构化填表 + 质量门禁校验」** 架构，兼容 Claude Code、Codex、Antigravity、WorkBuddy 等主流支持 `SKILL.md` 的 AI Agent 工具。

## 收录技能

| Skill | 适用场景 | 核心产出 |
| --- | --- | --- |
| [`paper-translation`](./paper-translation/SKILL.md) | 英文学术论文 PDF 全文精读与逐段英中对照翻译 | **单文件离线 HTML**：支持左右对照 / 上下对照 / 仅中文 / 仅英文四模式切换、高清原图随文内嵌与图注导读、双语表格、参考文献 `[n]` 双向跳转、目录与全文检索 |
| [`paper-report`](./paper-report/SKILL.md) | 组会汇报、课程论文报告、科研笔记整理 | **单文件离线 HTML 图文阅读报告**：含论文速览卡片、核心框架拆解、方法与实验对比表、高清原图与图内要素导读、结论边界、复现切入点与原文章节页码定位表 |

---

## 环境要求

两个 Skill 均依赖本地 Python 环境与 PDF 解析库（脚本内部仅使用以下两个第三方库）：

- Python 3.9+
- `pymupdf`（`fitz`）与 `pillow`

```bash
pip install pymupdf pillow
```

---

## 安装方式

### 方式一：使用 Skills CLI 一键安装（推荐）

```bash
# 安装全部技能
npx skills add shark-ai-workflow/academic-skills

# 或按需指定单个技能
npx skills add shark-ai-workflow/academic-skills --skill paper-translation
npx skills add shark-ai-workflow/academic-skills --skill paper-report
```

### 方式二：手动克隆到本地 Skills 目录

```bash
git clone https://github.com/shark-ai-workflow/academic-skills.git
```

将 `paper-translation/` 和 `paper-report/` 复制到你的 Agent 全局或项目 Skills 目录中即可（例如 `~/.agents/skills/`、`~/.claude/skills/` 等）。

---

## 设计思路

1. **脚本骨架 + 模型填内容**：PDF 文本按单/双栏阅读顺序提取、高清原图裁剪、参考文献解析、HTML/CSS/JS 模板渲染全部由确定性 Python 脚本完成，避免模型手写前端代码或漏段、幻觉。
2. **分块防偷懒与质量门禁**：
   - `paper-translation` 内置 `check_progress.py`，自动拦截空译文、漏译、省略号敷衍与长段压缩总结。
   - `paper-report` 内置渲染门禁，校验元数据完整性、占位符残留、页码定位表以及提取原图是否全部引用。
3. **单文件交付**：最终产物均为零外部依赖的独立 `.html` 文件，支持离线阅读、浏览器直接打开与打印导出。

---

## License

[MIT](./LICENSE)

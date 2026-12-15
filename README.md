# 文件净化器 · File Cleanroom

本地优先、低 token、宁可不改也不误改的批量文件清理工具，同时是 DeepSeek Harness 的 `file-cleanroom` skill。

**当前版本 1.1.0 的默认策略已由用户确认更新：直接原位修改原文件原路径，不留备份、不另存清理副本。** 遇到真正不确定、会影响原意的项，仍先只读暂停并发选择题；答完后才原位写回。

---

## 1. 当前默认工作流：`clean`

### 获取与安装

```powershell
git clone https://github.com/9zqzh/file-cleanroom-skill.git "$env:USERPROFILE\.dsh\skills\file-cleanroom"
cd "$env:USERPROFILE\.dsh\skills\file-cleanroom"
python -m venv --system-site-packages .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

```powershell
# 已安装位置
cd "$env:USERPROFILE\.dsh\skills\file-cleanroom"

# 默认：直接处理原路径；高置信项校验通过后就地写回，不留备份
.\.venv\Scripts\python.exe -m cleanroom clean `
  -i "D:\资料\待清理目录A" `
  -i "E:\资料\待清理目录B" --quiet
```

### 情况 A：没有不确定项

运行后你会看到 `已直接原位写回，无备份`。此时：

- **原路径文件就是清理后的文件**；没有 `.bak`、没有桌面清理副本、没有旧版本备份。
- 脚本先在系统临时位置生成候选，完成全部保真复验后，把候选复制为**原目录旁的短命临时文件**并再次校验，随后 `os.replace` 原子替换原件；成功即删临时文件与私有运行区的候选。只保留轻量报告和缩略图。
- 报告默认在：`<skill 目录>\runs\<RUN_ID>\清理报告.html`（如 `%USERPROFILE%\.dsh\skills\file-cleanroom\runs\...`）。stdout 和 `_report/run.json` 里都有 `run_id`、实际写回数量、校验结果。

### 情况 B：存在需要你决策的模糊项

为保护不可逆原件，`clean` 会进入 `in_place_pending`：

- **这一批原文件全部暂不修改**（不只是待决那一页），不创建备份；候选项停在 skill 的私有 `runs\<RUN_ID>` 中供预览。
- 输出待决题单 `runs\<RUN_ID>\待我确认.html`：每题有脱敏缩略图、原因、A/B 选项；或由 agent 直接把题用选择题发给你。默认“保留”，不会自动删。
- 你答完后提供答案 JSON，运行：

```powershell
.\.venv\Scripts\python.exe -m cleanroom clean `
  --resume "<RUN_ID>" `
  --answers "C:\path\to\decisions.json" --quiet
```

  答案格式：`{"answers":{"q_xxxxxxxxxxxx":"delete","q_yyyyyyyyyyyy":"keep"}}`（网页导出的 `decisions.json` 也可以）。答完后脚本**再次从原文件重算 → 复验 → 一次性原位写回 → 不留备份**。漏答的题保持待决，原文件仍不改。`answers.template.json` 默认全是 `keep`，不要不看题就全改 `delete`。

> 重要：授权“直接改原件”不等于授权猜。只要该批有一个待决题，脚本不会先动高置信文件；这保证你在决策前不会失去已改写的原稿。

## 2. 已用样例证明的效果（1.0 预览验收）

开发验收时使用了用户提供的一组只读 PDF 样例（14 个文件，4 + 10 两个资料目录，共 104 页，约 6.9 MB；私有样例文件不随仓库发布）。1.0 先出副本、用户逐题确认后得到：

| 项目 | 实测结果 |
|---|---:|
| 输入 | 14 个 PDF，104 页 |
| 有效清理文件 | 13 个；1 个无自动项，原样保留 |
| 水印叠加层移除 | 95 处（两类文字水印，含 1 份扫描页上的独立橙/灰水印层） |
| 整页扫码广告删除 | 7 页（7 个文件各自的第 2 页） |
| 疑似空页（去水印后完全空白） | 3 页；用户三题均选“删除整页”后删除 |
| 最终页数 | 104 → 94 |
| 保存后保真校验 | 14/14 通过 |
| 在线 AI / 上传 | 0 次调用 / 不联网，不上传 |
| 备份 | 预览阶段原件只读；最终未覆盖原件（那批是验收副本） |

验收后用户明确要求：**以后默认直接改原文件原路径，不用另外备份。** 1.1.0 已写入 `policy.json`、默认 `clean` 命令和 SKILL 指令。**这次改 skill 没有对原始两个目录或已生成预览做任何写入**；新逻辑写回测试仅在临时复制的样例上进行。

扫描型样例 `2022-2023学年期末考试试卷.pdf`：可见水印是独立半透明文字对象，正文是一张低分辨率整页扫描图；1.0 只移除 Watermark 对象，扫描图原始字节摘要一致，不用 OCR 重画字。1.1 的写回复用同一引擎与验收。

## 3. 自动逻辑与保护边界

- **原件修改方式**：默认 `clean` 通过后直接原位写回，没有持久备份。写入前要核对原文件和分析时 SHA-256 一致、候选与验证后哈希一致、全部复验项通过；任一项异常该批原文件不改，报告标出。不是取证级擦除。
- **水印**：只自动删除完整、明确标记为 `/Artifact ... /Subtype /Watermark ... BDC ... EMC` 的叠加层。块外字节保留；标记块不完整/异常则不自动改。
- **整页广告**：仅当页面非空白文本很少（≤80 非空白字符）、包含“扫码/二维码 + 获取真题/资料/领取”等 CTA、还有大尺寸嵌入图（面积≥页面 8%）才认定。**整页删除，不留空页**。不命中广告变体的原样保留，不冒险误删。
- **非整页广告**：不采用盖白块/抹区域/重绘；对象级去水印只移除 Watermark 叠层，不遮住题目文字。当前不自动做像素级局部擦除。
- **空白页**：去水印后无文字、无可见图、96 dpi 渲染无有效墨迹（≤24 像素且比例≤0.005%）才作为候选；**绝不自动删**，必须用户逐题 `delete`。删页会改页数，所以不猜。
- **必须保护**：公章、签名、手写批注、编号、页眉页脚页码、标题日期、正文二维码/链接/来源说明、机构标识等均不自动删。规则不认识的内容不会因为“像广告词”被从正文抽掉。
- **暂不自动改**：加密需密码、含签名/签名域、结构被修复重建、标记块异常、非 PDF 文件等。保留并标 `needs_review` / `unsupported` / `not_processed_copy`。输出校验失败则不会写回原路径。

### 怎么复验

保存候选后重新打开实际落盘的候选 PDF，逐保留页比较：

1. 内容流逐字节与“原流只去掉 Watermark 标记块”的期望一致；
2. 文本抽取结果一致、72 dpi 渲染像素 SHA-256 一致；
3. MediaBox/CropBox/旋转/页框一致；所有嵌入栅格图的原始字节摘要一致（扫描正文像素不改）；
4. 元数据、目录/书签目标一致；`pypdf` 严格模式能重开。渲染哈希在隔离的独立 worker 进程中计算（分别只看原稿去水印内存态 / 重开实际候选），避免 MuPDF 全局字体缓存的误报；原稿已有的 MuPDF 诊断仅记录为参考信息。

部分 PDF 带“所有者限制加密”：用空用户密码能打开，但原有权限位禁止编辑。清理会解除该加密，因此默认不自动写回，状态为 `needs_review`；只有在用户明确同意后，带 `--allow-remove-encryption` 运行 `clean`/`clean --resume` 才允许。需要打开密码的文件始终不处理。

然后才允许原位写回。`_report/run.json` 的 `verification.checks` 与 `_report/in_place_commit.json` 有记录。边界：为可见内容保真，未再绘制的水印资源如旧 Form/Font 可能留作不可见内部对象；这不是反取证工具。PDF 书签/跨页链接目标若因删页偏移，复验不通过则不写；样例只含指向安全页的目录项，均通过。

## 4. 报告、状态与文件

默认一次 `clean` 的私有运行目录：`<skill>\runs\<RUN_ID>\`（不放在用户源目录中，不作为备份）：

```
runs/<RUN_ID>/
  清理报告.html                  ← 最终：已原位写回 / 待决：只读分析候选说明
  待我确认.html                  ← 仅待决时出现：缩略图选择题 + 导出 decisions.json
  _report/
    run.json                     ← 全量可审计记录（summary、mode、records、questions）
    questions.json               ← 题目及状态
    answers.template.json        ← 默认 keep 的答案模板
    inventory.csv                ← 逐文件清单
    in_place_commit.json         ← 成功写回后的提交日志（before/after 哈希，无备份）
    previews/                    ← 报告用前后缩略图
    history/                     ← resume 前旧 manifest 快照
```

关键状态：`mode="in_place"` 表示已直接写回；`mode="in_place_pending"` 表示只读分析、**原件全部未动**，`summary.files_written_in_place=0`、`summary.applied=false`，候选预计值在 `proposed_summary`。`records[].in_place_committed=true` 的记录已写回；`output` 指向原路径，`original_sha256_before` 与 `output_sha256` 可审计。成功写回后 `runs/<RUN_ID>` 里不应再有候选 PDF。

## 5. 旧的可选副本模式（不是默认）

1.0 的 `preview` / `apply` / `commit` 保留做显式回退：只有用户明确说“先不要动原件，给我副本/预览”时才用。

```powershell
# 显式只读副本预览（会另存副本，仅用户明确要求时）
.\.venv\Scripts\python.exe -m cleanroom preview -i "<目录>" -o "<全新输出目录>" --quiet
# 旧副本模式导入答案后，才可显式 commit 覆盖原件
.\.venv\Scripts\python.exe -m cleanroom commit --run-dir "<旧预览>" --confirm-original --dry-run
.\.venv\Scripts\python.exe -m cleanroom commit --run-dir "<旧预览>" --confirm-original
```

不要把旧 `commit` 当作新 `clean` 的后续步骤：`clean` 成功时已经原位写完，没有待提交副本；`clean --resume` 用于待决 run。

## 6. 为什么省 token / 适合大批量

- **每页 0 token**：内容流标记、文本/对象结构、低文本+图像广告门控、96 dpi 像素空白检查都是本机规则。只有少量模糊页生成缩略图与选择题，由用户决策；模型只需读写短字段。
- **不把文件/页全文发到在线模型**，默认无 OCR。只有无文字候选页渲染做空白统计。
- **题单分批**：`--question-batch-size 40`（默认 40）；多批各出一份 HTML，可分别导出、分别 `clean --resume ... --answers ...`，漏答继续待决。
- **无备份不占额外磁盘**：成功时临时候选立即清除；待决时只有私有 runs 候选停在原文件未动状态，不生成桌面副本/备份。相比 1.0 少一份持久副本。
- **失败安全**：待决期间任何原件不改；源文件被外部改动会拒绝旧答案；成功候选写回前再次哈希并核对，`os.replace` 原子；若写回前的暂存失败，原件未动。相同输入/决定输出字节可复现（保留原 PDF `/ID`）。

## 7. 格式覆盖边界与后续

| 类型 | 当前行为 |
|---|---|
| PDF，独立对象/标记式水印叠层（含扫描正文图+独立文字水印） | 已实测自动清除并逐页复验，默认直接原位写回 |
| PDF，插入式整页扫码广告 | 已实测自动整页删除 |
| PDF，去水印后的近空白页 | 已实测识别、出选择题；用户 delete 后才删，默认保留 |
| PDF 稀疏正常内容/无自动项 | 不改，保持原样 |
| 图片 JPG/PNG/WebP/TIFF、Office DOCX/PPTX/XLSX 等 | 当前不自动处理，原样保留并在清单标记 `not_processed_copy`；不要声称已清理 |

实际这批用户样例**全部是 PDF**。用户最初勾选“混合都有”不代表本版本已支持图片/Office 清洗；以后若要扩展，先取各格式代表性样例并写对象级 handler，再重新做独立复验。对压进扫描像素的水印或纯截图，优先考虑本地 OCR/二维码检测 + 人工复核，不用 inpainting 冒险改正文。

## 8. 开源模块与许可

| 模块 | 用途 | 说明 |
|---|---|---|
| [PyMuPDF (MuPDF)](https://github.com/pymupdf/PyMuPDF) | PDF 解析、内容流/资源读写、渲染、删页、保存 | 快、对象级能力成熟；AGPL-3.0 或商业双许可，个人本机自用合适，闭源分发需审许可。 |
| [pypdf](https://github.com/py-pdf/pypdf) | 第二解析器严格模式重开复验 | 不只依赖一种实现，BSD 风格许可。 |
| [Pillow](https://github.com/python-pillow/Pillow) + [NumPy](https://numpy.org/) | 缩略图、空白像素统计 | 轻量成熟，无需 GPU/大模型。 |
| OpenCV `QRCodeDetector`（可选，未装也可运行） | 疑似广告图 QR 辅助确认 | Apache-2.0；未安装自动跳过，不影响核心。 |

未采用逐页视觉大模型重画/OCR 重排/生成式 inpainting：费用与 token 高、不可复现，且有改字、改像素原意的风险。

## 9. 测试与实测版本

- 本机 Python 3.9.13；PyMuPDF 1.26.5（MuPDF 1.26.10）、pypdf 6.18.0、Pillow 11.3.0、NumPy 1.23.5（`requirements.txt`）。
- `python -m unittest discover -s tests -v`：10 个测试全部通过。包括流解析/端到端、原位策略、所有者限制加密的显式授权门控，以及深色横线笔记页不被误判为空页。
- 另用样例的临时副本验证了真实批量 `clean`：pending run 的 3 个原件哈希未变；delete 答复 resume 后只修改原件，候选副本清空；无待决样例一条命令即写回。
- 完整中文说明即本文件；机器可读策略 `policy.json`；agent 操作入口 `SKILL.md`；核心实现 `cleanroom/inplace.py`、`pdfops.py`、`pdf_engine.py`、`runner.py`、`report.py`、`cli.py`。

## 10. 已知限制

- 只自动处理明确标记的 PDF 对象水印；压入像素的水印、截图式 QR、Office 图形水印目前不改。
- 广告变体可能漏检（原样保留，不会误删）；不含文字/CTA 的纯二维码页不会自动认定广告。
- 带独立目录/链接且删页会偏移目标的 PDF：复验不通过则不写回，必要时需扩展目标重映射后再支持。
- 直接原位且无备份是用户明确授权；如需回滚只能靠用户自己的历史版本/文件系统快照。本工具不会悄悄另存备份，也不会替用户保留已改前的旧文件内容。
- 本工具不是取证擦除；旧不可见内部资源可能保留，不能保证逆向后不可恢复。

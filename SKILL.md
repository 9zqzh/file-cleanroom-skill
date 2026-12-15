---
name: file-cleanroom
description: |
  File Cleanroom (文件净化器): conservatively clean documents in place by default. Directly, atomically rewrites original files at their original paths with no backups, removing only high-confidence PDF watermark overlay objects and inserted full-page QR ads. Ambiguous blank pages or other meaning-affecting choices are never guessed: the run pauses read-only and asks the user thumbnail-backed multiple-choice questions, then resumes to write in place after the user answers. Use for batch cleaning/removing watermarks, QR codes, ads, or meaningless blank pages from documents.
  Triggers: "文件净化器" / "file-cleanroom" / "批量去水印" / "清理文档水印二维码广告空页" / "直接改原文件清理".
  Do NOT use for ordinary OCR, rewriting documents, summarizing, or forensic redaction.
user-invocable: true
---

# 文件净化器 · File Cleanroom

本目录就是可运行 skill，通常放在 `$env:USERPROFILE\.dsh\skills\file-cleanroom`；下文用 `$env:USERPROFILE\.dsh\skills\file-cleanroom` 指代技能目录。
入口：`.venv\Scripts\python.exe -m cleanroom`（或 `run.cmd`）。当前 `policy.json` 与默认子命令均为 **原地修改、无备份**。公开仓库：`https://github.com/9zqzh/file-cleanroom-skill`。

## 最高优先级：用户已更新的长期授权（2026-12-15）

用户看过清理效果后明确指示：

> 以后可以直接在原文件原路径上进行修改，不用另外备份。

因此从 1.1.0 起：

1. **默认用 `clean`，直接原位修改用户指定的原文件。** 不要先复制到桌面预览，不要让用户再确认“是否覆盖原件”，不要调用旧的 `commit` 作为额外关卡。高置信项校验通过后自动原子写回原路径。
2. **不创建独立备份、不保留旧版本副本、不把清理副本当交付物。** 成功写回后，私有运行目录里的临时候选副本全部删除，只保留轻量报告与缩略图。
3. **仍然先问真正的模糊项。** “可以直接改”只授权高置信动作，不授权替用户猜。若某批出现待决题，`clean` 会进入 `in_place_pending`：**该批原文件一律暂不修改**；先只读分析、出选择题。用户答完后再 `clean --resume <RUN_ID> --answers <答案>`，从原件重算、复验、一次性原位写回且不留备份。
4. **绝不改成破坏性乱删。** 原意/字符/版式保护、公章签名等保护清单继续生效；不确定时宁可不命中、不写，也不误伤。

## 不可妥协的内容边界

- **不改字符、不改原意、不重排。** 仅做对象级删除：完整 `/Artifact ... /Subtype /Watermark ... BDC ... EMC` 叠加层；整页低文本扫码广告才删页面；你的决定才删空页。不重打印 PDF、不 OCR 重写、不 inpainting、不把扫描正文压成像素图。
- 用户保护清单：公章、签名、手写批注、编号、页眉页脚页码、标题日期、正文二维码/链接/来源说明、明确重复的机构标识等不自动删。
- 不确定就出选择题，默认保留。空白页绝不自动删；题单先给原页/去水印后的缩略图、风险说明与选项。不要把选择题伪装成已确认，也不要替用户填 `delete`。
- 整页广告整页删除不留空页；非整页广告不自动做像素擦除，当前只做对象级去水印，其他留待验证 handler。
- 数字签名/加密/异常修复结构/异常标记块/非 PDF 当前不自动改写，原样保留并在报告标记。不能对用户宣称图片、压平到扫描像素里的水印、Office 文件已经自动清理。
- 可空用户密码打开、但带所有者限制加密的 PDF：清理必然解除该加密，属于额外决策。默认不写回（`needs_review`、`needs_encryption_decision=true`）；必须单独问用户，只有用户明确同意才在 `clean` / `clean --resume` 加 `--allow-remove-encryption`。需打开密码的 PDF 始终不处理。

## 默认工作流（一条命令为主）

PowerShell：

```powershell
$py = "$env:USERPROFILE\.dsh\skills\file-cleanroom\.venv\Scripts\python.exe"
& $py -m cleanroom clean -i "<目录1>" [-i "<目录2>"] --quiet
```

- 运行记录/报告保存在 `<skill 目录>\runs\<RUN_ID>\`（打印在 stdout），不在源目录里放备份或副本，也不在桌面生成清理副本目录。
- 若 stdout 是 `=== 文件净化完成（已直接原位写回，无备份...）===`：完成。可读该 run 的 `_report/run.json` 的 `summary` 向用户汇报：输入/原位写回数、水印层、整页广告、空页、校验、`backup_created:false`。报告链接 `runs\<RUN_ID>\清理报告.html`，可给用户打开。
- 若 stdout 是 `=== 只读分析完成：原文件暂未改动，等待你拍板 ===`：记下 `RUN_ID`，读取 `runs\<RUN_ID>\_report\run.json` 的 `summary`、`proposed_summary`、`questions`。`mode == "in_place_pending"`；`summary.cleaned_files == 0`、`summary.files_written_in_place == 0`，原件确实未改。不要把 `proposed_summary` 的候选计数当成已应用。

## 有选择题时：问用户 → resume

1. 只读问题的短字段：`id`、`relative_path`、`page`、`title`、`finding`、`why_uncertain`、`options`。可以用 ask_user_question 在对话里逐题问；也可让用户打开 `runs\<RUN_ID>\待我确认.html`（带缩略图，可导出 `decisions.json`）。大题量时 `preview/clean` 支持 `--question-batch-size 40` 分多批题单。
2. 收到用户明确答复后，写小 JSON（推荐 `runs\<RUN_ID>\_report\decisions_received.json`）：
   ```json
   {"answers":{"q_xxx":"delete","q_yyy":"keep"}}
   ```
   `delete` 仅能用于用户明确选“删除整页”的题；不要默认全删。漏答保持待决，不会删。
3. 执行恢复（会再次从原件计算；全部题有答案时直接原位写回）：
   ```powershell
   & $py -m cleanroom clean --resume "<RUN_ID>" --answers "<decisions.json>" --quiet
   ```
   完成后 `mode == "in_place"`、`summary.questions_open == 0`、`summary.files_written_in_place > 0`、`summary.all_verified == true`、`summary.backup_created == false`。报告自动重写为“已原位写回”。如果还有漏答，保持 `in_place_pending`，原文件仍不改，继续问。
4. 只汇总最少的数字与待决项给用户，不把整个 run.json/HTML 塞上下文。

## 旧命令（仅显式要求副本预览时用）

- `preview` / `apply` / `commit` 是 1.0 的可选副本流程，保留作“先别动原件、给我副本/dry-run”的显式回退；**不是默认，也不要自动调用 `commit --confirm-original` 去完成 clean**。`clean` 的运行已原位写完，不存在待提交副本。
- `commit` 仅适用于旧的 `preview`/`apply` 运行。用户未明确要求“先保留副本”时，不要用 preview 生成桌面备份。

## 大批量 / 成本控制

- 不逐页读文档到上下文；不用 OCR 当默认步骤；不调用在线 AI。常用路径每页 0 token，确定性强、可复现；只有真正需要用户决定时才有少量选择题。
- `clean` 对每个成功提交文件原子写回；任何待决题会阻止整批写入（事务门），避免拿走一半原件后再问。候选只存在于 skill 私有 runs 目录，写回成功即删；没有备份。
- 大目录可按子目录分多个 run 便于定位；重跑已清理文件不会再误删内容。源文件在待决期间被外部修改会拒绝套用旧答案，需重新 `clean`。
- 当前自动路径只覆盖 PDF 的对象级场景；其他后缀原样保留并在清单标 `not_processed_copy`。要扩展先拿代表性样例做 handler + 复验，不要夸口已支持。

## 关键字段与排错

- `mode="in_place_pending"`：原文件未改，候选项在 `working_dir`，待你回答；`proposed_summary` 是候选预计值。
- `mode="in_place"`：已直接原位写回，无备份；`summary.files_written_in_place`、`backup_created:false`、`committed_at`。每个成功记录 `in_place_committed:true`、`output` 指向原路径、`original_sha256_before`/`output_sha256` 可审计。
- `_report/in_place_commit.json`：原位提交日志；`_report/run.json` 完整记录；`清理报告.html` 给人看；成功写回后 `runs\<id>` 里不应再有候选 PDF。
- 写回前验证：候选流字节/文本/像素渲染哈希/页面几何/栅格原字节/元数据/目录目标/pypdf 严格重开；像素哈希由独立 `render_worker` 进程计算，避免字体缓存误报，原稿已有 MuPDF 诊断仅记录。写回前重算原件与候选哈希，候选先复制成原目录旁临时文件再校验一次，随后 `os.replace`；失败或加密待授权不写回。
- 代码：`cleanroom/inplace.py`（默认 clean/resume）、`pdfops.py`（Watermark 流过滤）、`pdf_engine.py`（清理+复验）、`runner.py`、`report.py`、`cli.py`；完整说明与限制见 `README.md`/`policy.json`。
- 修改代码后测试：
  ```powershell
  cd "$env:USERPROFILE\.dsh\skills\file-cleanroom"
  $env:PYTHONPATH=(Get-Location).Path; $env:PYTHONUTF8="1"
  .\.venv\Scripts\python.exe -m unittest discover -s tests -v
  ```
- question id 稳定由原 SHA-256+类型+原页码生成；不要改算法，否则答案会错位。测试请只用临时副本，绝不要拿真实用户原件做写回测试。

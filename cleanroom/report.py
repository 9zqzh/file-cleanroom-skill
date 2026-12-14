"""Static, dependency-free Chinese HTML reports for human review."""
from __future__ import annotations

import html
import json
from pathlib import Path, PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple
from urllib.parse import quote


def _e(x: Any) -> str:
    return html.escape(str(x), quote=True)


def _href_rel(rel: str) -> str:
    return quote(rel.replace("\\", "/"), safe="/")


_STATUS = {
    "cleaned": ("已清理", "ok"),
    "cleaned_with_pending": ("已清理 · 有待决", "mixed"),
    "unchanged": ("无高置信自动项 · 原样保留", "idle"),
    "needs_review": ("需复核 · 未改写", "warn"),
    "verification_failed": ("校验未过 · 已回退", "bad"),
    "error": ("出错 · 请检查", "bad"),
    "unsupported": ("暂不支持 · 原样保留", "idle"),
    "not_processed_copy": ("非 PDF · 原样复制", "idle"),
    "source_changed_during_run": ("源文件运行中被改", "bad"),
}

_BASE_CSS = """
:root{--ink:#1d2a2a;--muted:#607170;--paper:#fbfaf6;--card:#ffffff;--line:#dde5df;--teal:#0f6b61;--teal-bg:#eaf5f0;--amber:#9a5b09;--amber-bg:#fff4de;--red:#a33636;--red-bg:#fdecec;--shadow:0 8px 28px rgba(35,60,55,.07)}
*{box-sizing:border-box} html{scroll-behavior:smooth}
body{margin:0;background:var(--paper);color:var(--ink);font-family:"Microsoft YaHei UI","Microsoft YaHei","PingFang SC","Noto Sans CJK SC",system-ui,sans-serif;line-height:1.65;font-size:15px}
a{color:var(--teal);text-decoration:none;border-bottom:1px solid rgba(15,107,97,.28)} a:hover{color:#074c45}
.wrap{max-width:1180px;margin:0 auto;padding:34px 22px 64px}
.eyebrow{letter-spacing:.14em;font-size:12px;font-weight:700;color:var(--teal);text-transform:uppercase;margin-bottom:10px}
h1{font-size:clamp(26px,4vw,42px);line-height:1.22;margin:0 0 12px;font-weight:750;letter-spacing:-.02em}
h2{font-size:22px;margin:36px 0 14px;display:flex;align-items:center;gap:10px}
h2::before{content:"";width:5px;height:22px;background:var(--teal);border-radius:3px;display:inline-block}
h3{font-size:16px;margin:0 0 6px}
.lede{font-size:17px;color:var(--muted);max-width:850px;margin:0 0 18px}
.actions{display:flex;gap:10px;flex-wrap:wrap;margin:18px 0 22px}
.btn{display:inline-block;border:1px solid var(--teal);border-radius:999px;padding:9px 18px;font-weight:700;font-size:14px;cursor:pointer;background:var(--teal);color:#fff;border-bottom:1px solid var(--teal)}
.btn:hover{background:#0a554d;color:#fff}.btn.ghost{background:#fff;color:var(--teal)}
.notice{background:#f0f7f3;border:1px solid #cfe5d9;border-left:4px solid var(--teal);border-radius:10px;padding:13px 16px;margin:16px 0}
.notice.warn{background:var(--amber-bg);border-color:#f0d9ab;border-left-color:#d58a19}
.notice.bad{background:var(--red-bg);border-color:#f1c9c9;border-left-color:var(--red)}
.cards{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:22px 0}
.stat{background:var(--card);border:1px solid var(--line);border-radius:15px;padding:16px 16px 13px;box-shadow:var(--shadow)}
.stat .n{font-size:30px;line-height:1.15;font-weight:750;font-variant-numeric:tabular-nums}
.stat .l{font-size:13px;color:var(--muted);margin-top:4px}
.stat.amber .n{color:var(--amber)}.stat.teal .n{color:var(--teal)}
.panel{background:var(--card);border:1px solid var(--line);border-radius:16px;overflow:hidden;box-shadow:var(--shadow)}
table{width:100%;border-collapse:collapse;font-size:13.5px}
th{background:#eef3ef;text-align:left;padding:11px 12px;font-weight:700;color:#324642;white-space:nowrap}
td{padding:13px 12px;border-top:1px solid var(--line);vertical-align:top}
td.path{font-weight:650;word-break:anywhere;min-width:230px}
td.actions{min-width:280px;color:#405755}
.pill{display:inline-block;padding:2px 9px;border-radius:999px;font-size:12px;font-weight:700;white-space:nowrap}
.ok{background:var(--teal-bg);color:var(--teal)}.mixed{background:var(--amber-bg);color:var(--amber)}.idle{background:#edf0ee;color:#53615f}.warn{background:var(--amber-bg);color:var(--amber)}.bad{background:var(--red-bg);color:var(--red)}
.muted{color:var(--muted)} .small{font-size:12.5px}
.checks{margin:5px 0 0;padding-left:19px;color:var(--muted);font-size:13px}
.checks li{margin:3px 0}
.gallery{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:16px}
.doc-card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:14px;box-shadow:var(--shadow)}
.doc-card .pdoc{font-weight:700;font-size:13px;margin-bottom:10px;word-break:anywhere;color:#354a46}
.pair{display:grid;grid-template-columns:1fr 1fr;gap:10px}
figure{margin:0} figure img{display:block;width:100%;height:auto;border:1px solid var(--line);border-radius:8px;background:#fff}
figcaption{text-align:center;font-size:12px;color:var(--muted);margin-top:5px}
details{margin-top:18px;background:#fff;border:1px solid var(--line);border-radius:12px;padding:11px 15px}
summary{cursor:pointer;font-weight:650;color:#38524d}
code{background:#edf3ef;border-radius:5px;padding:1px 5px;font-family:Consolas,"SFMono-Regular",monospace;font-size:.92em}
pre{overflow:auto;background:#172626;color:#e6f1eb;border-radius:10px;padding:12px 14px;font-size:12px;line-height:1.6}
footer{margin-top:34px;color:var(--muted);font-size:12.5px;border-top:1px solid var(--line);padding-top:14px}
/* Question sheet */
.qwrap{max-width:980px}
.qhead{position:sticky;top:0;z-index:5;background:rgba(251,250,246,.96);backdrop-filter:blur(8px);border-bottom:1px solid var(--line);padding:12px 22px;display:flex;gap:12px;align-items:center;justify-content:space-between}
.qhead .brand{font-size:13px;font-weight:750;color:var(--teal);letter-spacing:.03em}
.qhead .tools{display:flex;gap:9px;align-items:center;flex-wrap:wrap}
.qhead .btn{padding:8px 18px} .qhead .count{font-size:12.5px;color:var(--muted)}
.qcard{background:var(--card);border:1px solid var(--line);border-radius:17px;padding:18px 20px;margin:16px 0;box-shadow:var(--shadow)}
.qmeta{display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:5px}
.qno{font-size:12px;color:#fff;background:var(--teal);border-radius:6px;padding:1px 8px;font-weight:700}
.qfile{font-size:12.5px;color:var(--muted);word-break:anywhere}
.qtitle{font-size:18px;font-weight:750;margin:3px 0 8px}
.qtext{background:#f3f7f4;border-radius:9px;padding:10px 13px;margin:8px 0;font-size:14px}
.qtext b{color:#314e47}
.qthumbs{display:grid;grid-template-columns:1fr 1fr;gap:12px;margin:11px 0}
.qthumbs figure{background:#f6f7f4;border:1px solid var(--line);border-radius:10px;padding:8px}
.qthumbs img{max-height:360px;object-fit:contain}
.opts{display:grid;gap:8px;margin-top:12px}
.opt{display:flex;gap:10px;align-items:flex-start;border:1px solid var(--line);border-radius:11px;padding:10px 12px;cursor:pointer;background:#fff;transition:background .12s,border-color .12s}
.opt:hover{background:#f6faf7;border-color:#a8cdbd}
.opt:has(input:checked){background:#eaf5f0;border-color:var(--teal);box-shadow:inset 0 0 0 1px var(--teal)}
.opt input{margin-top:4px;accent-color:var(--teal);width:16px;height:16px;flex:none}
.opt .otext{display:block}.opt .olabel{font-weight:750}.opt .odetail{display:block;color:var(--muted);font-size:13px;margin-top:2px}
.qfoot{font-size:12px;color:var(--muted);margin-top:8px}
.toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%) translateY(120%);background:#173e38;color:#fff;padding:11px 18px;border-radius:999px;font-size:13.5px;box-shadow:0 8px 28px rgba(0,0,0,.2);transition:transform .2s;max-width:90vw;text-align:center;z-index:20}
.toast.show{transform:translateX(-50%) translateY(0)}
@media(max-width:820px){.cards{grid-template-columns:repeat(2,1fr)} thead{display:none} table,tbody,tr,td{display:block;width:100%} tr{border-top:1px solid var(--line);padding:8px 0} td{border:none;padding:5px 13px} td.actions,td.path{min-width:0}.gallery{grid-template-columns:1fr}.wrap{padding:24px 14px 50px}.qthumbs{grid-template-columns:1fr}}
@media print{.qhead{position:static}.btn{display:none}body{background:#fff}.qcard{break-inside:avoid;box-shadow:none}}
"""


def _status_pill(status: str) -> str:
    label, cls = _STATUS.get(status, (status, "idle"))
    return '<span class="pill %s">%s</span>' % (cls, _e(label))


def _action_text(rec: Dict[str, Any], proposed: bool = False) -> str:
    parts: List[str] = []
    wm = int(rec.get("watermark_blocks_removed", 0) or 0)
    if wm:
        labels = rec.get("watermark_text_samples") or []
        lab = "、".join("“%s”" % x for x in labels[:3])
        if len(labels) > 3:
            lab += " 等"
        parts.append("移除 %d 处水印叠加层%s" % (wm, ("：" + lab) if lab else ""))
    ads = rec.get("removed_ad_pages") or []
    if ads:
        parts.append("整页删除扫码广告：原第 %s 页" % "、".join(str(x) for x in ads))
    deleted = rec.get("removed_blank_pages") or []
    if deleted:
        parts.append("按你的决定删除疑似空页：原第 %s 页" % "、".join(str(x) for x in deleted))
    pending = rec.get("pending_blank_pages") or []
    if pending:
        parts.append("<b>待你选择</b>：原第 %s 页疑似空页，目前保留" % "、".join(str(x) for x in pending))
    if not parts and rec.get("kind") == "pdf":
        if rec.get("status") == "unchanged":
            parts.append("未发现可高置信自动处理项，未改写文件")
        elif rec.get("review_reason"):
            parts.append(_e(rec["review_reason"]))
    if rec.get("error"):
        parts.append("错误：%s" % _e(rec["error"]))
    body = "<br>".join(parts) if parts else '<span class="muted">—</span>'
    if proposed:
        return '<span class="muted">候选方案（尚未写回）：</span><br>' + body
    return body


def build_report_html(run: Dict[str, Any]) -> str:
    s = run.get("summary", {})
    mode = run.get("mode", "copy_preview")
    in_place = mode in ("in_place", "in_place_pending")
    proposed_mode = mode == "in_place_pending"
    proposal = run.get("proposed_summary") if proposed_mode else None
    shown_s = proposal or s
    records = run.get("records", [])
    qs = run.get("questions", [])
    open_qs = [q for q in qs if q.get("status") == "open"]
    pending = len(open_qs)
    created = run.get("created_at", "")
    all_ok = bool(shown_s.get("all_verified"))
    if proposed_mode:
        hero = "已只读分析 %d 个文件，原文件暂未改写" % s.get("files_total", 0)
        if pending:
            hero += "，%d 项等你拍板" % pending
    else:
        hero = "已清理 %d 个文件" % s.get("cleaned_files", 0)
        if pending:
            hero += "，%d 项等你拍板" % pending
        elif s.get("unchanged_pdf_files", 0):
            hero += "，%d 个无需自动改写" % s.get("unchanged_pdf_files", 0)

    tops: List[str] = []
    eyebrow = "原位清理报告" if mode == "in_place" else ("只读分析报告 · 等待你的选择" if proposed_mode else "本机预览报告")
    tops.append('<div class="eyebrow">FILE CLEANROOM · %s</div>' % _e(eyebrow))
    tops.append("<h1>%s</h1>" % _e(hero))
    if proposed_mode:
        lede = (
            "本轮是<b>只读分析</b>：为遵守“不确定先问你”，尚未改写任何原文件。"
            "下面显示候选清理方案及缩略图；请先回答 <b>%d</b> 个待决选择题，答完后脚本会重新从原件校验，并直接原位写回，不留备份。" % pending
        )
    elif mode == "in_place":
        lede = (
            "这是<b>原位清理报告</b>：高置信动作已按你的授权直接写回原文件原路径，<b>没有另存副本或备份</b>。"
            "已处理的内容仅限高置信的水印叠加层、整页扫码广告及你明确确认的疑似空页。"
        )
    else:
        lede = (
            "这是只读清理后的副本报告：原始目录未被改写。"
            "已移除的内容仅限高置信的水印叠加层、整页扫码广告；"
            + ("仍有 <b>%d</b> 个模糊项保持原样，等你作答后再应用。" % pending if pending else "本次没有待你确认的模糊项。")
        )
    tops.append('<p class="lede">' + lede + "</p>")
    act = []
    if pending:
        act.append('<a class="btn" href="%s">查看待决题单（%d）</a>' % (_href_rel("待我确认.html"), pending))
    act.append('<a class="btn ghost" href="%s">查看逐项校验清单</a>' % _href_rel("_report/inventory.csv"))
    tops.append('<div class="actions">' + "".join(act) + "</div>")
    if proposed_mode:
        tops.append(
            '<div class="notice warn"><b>先看结论：</b>本轮没有写入任何原文件；所有“候选项”都在临时工作区，尚未生效。'
            "回答完所有问题后，脚本会从原件重算、再次校验，然后一次性原子写回原路径；不会创建备份。</div>"
        )
    elif mode == "in_place":
        tops.append(
            '<div class="notice"><b>先看结论：</b>已按长期授权直接原位修改，<b>未生成备份、未保留旧版本副本</b>。'
            "自动处理只动“叠在上面的水印对象”和“完整广告页”，不重排、不重写、不重新 OCR、不修改扫描页像素。"
            "每个写回文件都由临时候选校验通过后原子替换；临时副本写回后即删除。</div>"
        )
    else:
        tops.append(
            '<div class="notice"><b>先看结论：</b>自动处理只动“叠在上面的水印对象”和“完整广告页”。'
            "不重排、不重写、不重新 OCR、不修改扫描页的像素、不动目录中其余文件；每个改写后的 PDF 保存后都重新打开做了保真校验。</div>"
        )
    if not all_ok:
        tops.append('<div class="notice bad"><b>注意：</b>并非全部文件通过校验，未通过的改写没有发布，请查看下方状态与校验列。</div>')
    if proposed_mode:
        cards = [
            ("teal", s.get("files_total", 0), "输入文件"),
            ("teal", shown_s.get("verified_files", 0), "候选副本校验通过"),
            ("teal", shown_s.get("watermark_blocks_removed", 0), "候选中计划移除的水印叠加层"),
            ("teal", shown_s.get("full_page_ads_removed", 0), "候选中计划整页删除的广告"),
            ("amber", shown_s.get("blank_pages_deleted", 0), "候选中将按决定删除的空页"),
            ("amber", pending, "待你拍板后才能写回"),
            ("", "%d → %d" % (shown_s.get("original_pages", 0), shown_s.get("output_pages", 0)), "页数：原稿 → 候选"),
            ("", s.get("files_written_in_place", 0), "已实际改写的原文件"),
        ]
    elif mode == "in_place":
        cards = [
            ("teal", s.get("files_total", 0), "输入文件"),
            ("teal", s.get("verified_files", 0), "写回前通过完整性校验"),
            ("teal", s.get("watermark_blocks_removed", 0), "移除的水印叠加层"),
            ("teal", s.get("full_page_ads_removed", 0), "整页删除的扫码广告"),
            ("amber", s.get("blank_pages_deleted", 0), "按你的决定删除的空页"),
            ("amber", pending, "仍待你拍板的空页"),
            ("", "%d → %d" % (s.get("original_pages", 0), s.get("output_pages", 0)), "页数：原稿 → 当前原文件"),
            ("", s.get("files_written_in_place", 0), "已直接原位写回（无备份）"),
        ]
    else:
        cards = [
            ("teal", s.get("files_total", 0), "输入文件"),
            ("teal", s.get("verified_files", 0), "通过完整性校验"),
            ("teal", s.get("watermark_blocks_removed", 0), "移除的水印叠加层"),
            ("teal", s.get("full_page_ads_removed", 0), "整页删除的扫码广告"),
            ("amber", s.get("blank_pages_deleted", 0), "按决定删除的空页"),
            ("amber", pending, "待你拍板的空页"),
            ("", "%d → %d" % (s.get("original_pages", 0), s.get("output_pages", 0)), "页数：原稿 → 当前副本"),
            ("", s.get("cleaned_files", 0), "已生成清理副本"),
        ]
    tops.append('<div class="cards">' + "".join(
        '<div class="stat %s"><div class="n">%s</div><div class="l">%s</div></div>' % (c, _e(n), _e(l))
        for c, n, l in cards
    ) + "</div>")

    # Per-file table
    rows: List[str] = []
    for r in records:
        rel = r.get("relative_path", "")
        if mode == "in_place":
            link = Path(str(r.get("output") or r.get("source"))).as_uri()
        else:
            link = _href_rel(rel)
        if r.get("kind") == "pdf":
            pages = "%s → %s" % (r.get("pages_before", "—"), r.get("pages_after", "—"))
            if proposed_mode:
                proof = "候选通过（尚未写回）" if r.get("verified") else "候选未通过 / 待查"
            else:
                proof = "通过" if r.get("verified") else "未通过 / 待查"
        else:
            pages = "—"
            proof = "原样复制一致" if r.get("verified") else "待查"
        if proposed_mode and r.get("kind") == "pdf":
            raw_st = r.get("status")
            if raw_st == "cleaned":
                pill = '<span class="pill idle">候选就绪 · 尚未写回</span>'
            elif raw_st == "cleaned_with_pending":
                pill = '<span class="pill mixed">候选就绪 · 待你拍板</span>'
            elif raw_st == "unchanged":
                pill = '<span class="pill idle">未发现自动项 · 原样保留</span>'
            else:
                pill = _status_pill(raw_st or "")
        else:
            pill = _status_pill(r.get("status", ""))
        rows.append(
            "<tr><td class=\"path\"><a href=\"%s\">%s</a>%s</td><td>%s</td><td>%s</td><td class=\"actions\">%s</td><td>%s</td></tr>"
            % (
                link, _e(rel), ('<div class="muted small">' + _e(r.get("review_reason")) + "</div>") if r.get("kind") != "pdf" else "",
                pill, pages, _action_text(r, proposed=proposed_mode),
                '<span class="pill %s">%s</span>' % ("ok" if r.get("verified") else "bad", _e(proof)),
            )
        )
    if proposed_mode:
        file_col = "文件（点击查看候选副本）"
        page_col = "页数 原→候选"
    elif mode == "in_place":
        file_col = "原路径文件（已原位写回）"
        page_col = "页数 原→现文件"
    else:
        file_col = "文件（点击打开副本）"
        page_col = "页数 原→副本"
    table = (
        '<div class="panel"><table><thead><tr><th>' + file_col + '</th><th>结果</th><th>' + page_col + '</th>'
        "<th>做了什么 / 为什么没动</th><th>校验</th></tr></thead><tbody>"
        + "".join(rows)
        + "</tbody></table></div>"
    )

    # Before/after gallery
    gallery: List[str] = []
    for r in records:
        pv = r.get("preview")
        if not pv:
            continue
        rel = r.get("relative_path", "")
        if pv.get("kind") == "watermark_pair":
            figs = (
                '<figure><img loading="lazy" src="%s" alt="清理前"><figcaption>清理前 · 原第 %s 页（含半透明水印）</figcaption></figure>'
                '<figure><img loading="lazy" src="%s" alt="清理后"><figcaption>清理后 · 同一页（水印对象已移除）</figcaption></figure>'
                % (_e(pv["before"]["path"]), _e(pv["original_page"]), _e(pv["after"]["path"]))
            )
        else:
            figs = (
                '<figure><img loading="lazy" src="%s" alt="已删除的原广告页"><figcaption>原第 %s 页 · 整页扫码广告已删除，不留空页</figcaption></figure>'
                % (_e(pv["before"]["path"]), _e(pv["original_page"]))
            )
        gallery.append(
            '<div class="doc-card"><div class="pdoc">%s</div><div class="pair">%s</div></div>' % (_e(rel), figs)
        )
    gallery_html = ""
    if gallery:
        gallery_tip = (
            "每份有改动的原文件展示一组清理前后对照；完整结果就是表中原路径下的文件。"
            if mode == "in_place"
            else ("这些是候选前后对照，原文件尚未改写。" if proposed_mode else "每份有改动的文档展示一组清洁前后对照；完整结果请直接打开表中的副本。")
        )
        gallery_html = (
            "<h2>真实样例：改了什么</h2>"
            '<p class="muted" style="margin-top:-4px">' + gallery_tip + "</p>"
            '<div class="gallery">' + "".join(gallery) + "</div>"
        )

    # Pending section
    if pending:
        pend_items = "".join(
            '<li><b>%s</b>：%s（原第 %s 页）</li>'
            % (_e(q.get("relative_path", "")), _e(q.get("title", "")), _e(q.get("page", "")))
            for q in open_qs
        )
        pending_intro = (
            "<b>为什么停下来：</b>去掉水印后，下列页面没有任何可提取文字、可见图片或有效图形。"
            "它们像多余空页，但删页会改变页数，也可能是有意留白，所以暂不删除。"
        )
        if proposed_mode:
            pending_intro += "<br><b>本轮整个批次的原文件都没有改动</b>；答完所有题后才会统一校验并原位写回。"
        pending_tail = (
            "<code>delete</code> 或 <code>keep</code> 后运行第二轮；从网页导出的是 <code>decisions.json</code>。</p></div>"
        )
        if proposed_mode:
            pending_tail = (
                "<code>delete</code> 或 <code>keep</code>，然后运行 <code>clean --resume RUN_ID --answers decisions.json</code>；"
                "从网页导出的是 <code>decisions.json</code>。</p></div>"
            )
        pending_html = (
            '<h2>等你拍板（不自动猜）</h2>'
            '<div class="notice warn"><p style="margin-top:0">' + pending_intro + "</p>"
            "<ul>" + pend_items + "</ul>"
            '<p><a class="btn" href="' + _href_rel("待我确认.html") + '">逐题看前后缩略图并选择 →</a></p>'
            '<p class="small muted" style="margin-bottom:0">也可以在 <code>_report/answers.template.json</code> 的副本里把选择改为 '
            + pending_tail
        )
    else:
        pending_html = "<h2>待决项</h2><div class=\"notice\">没有未决问题。所有已确认的动作均已应用并通过校验。</div>"

    # Checks legend
    if proposed_mode:
        origin_note = (
            "<li><b>原件：</b>本轮只读；尚未写回。原件逐文件核对仍在分析前状态；候选复验均在临时工作区完成。</li>"
        )
    elif mode == "in_place":
        origin_note = (
            "<li><b>原件与写回：</b>写回前核对原路径 SHA-256 防止并发改动；把已验证候选复制为同目录临时文件并再次核对哈希，"
            "然后 atomic os.replace 原位替换。写回后立即删除临时文件/候选副本，不留备份；本报告是原路径文件的审计记录。</li>"
        )
    else:
        origin_note = (
            "<li><b>原件：</b>运行前后逐文件核对原路径 SHA-256；本报告只对应输出目录里的副本。</li>"
        )
    legend = (
        '<details><summary>校验到底在验什么？点开看技术细节</summary>'
        '<ul class="checks">'
        "<li><b>内容流逐字节相同：</b>对每个保留页，重新打开输出 PDF 后与“原内容流只移除 Watermark 标记块”的期望字节串比较。</li>"
        "<li><b>文字与渲染哈希：</b>保存后重新打开，逐页比较文本抽取结果、72 dpi 渲染像素 SHA-256，期望值取自清理后的内存副本。</li>"
        "<li><b>页面几何：</b>逐页比较 MediaBox、CropBox、旋转、宽高；<b>位图：</b>逐页比较所有嵌入栅格图的原始字节摘要（扫描页的正文图像原样保留）。</li>"
        "<li><b>结构：</b>比较元数据、目录/书签目标；用 pypdf 严格模式重新打开；记录 MuPDF 警告。任一项异常都会回退为原稿副本，不发布“半清理”文件。</li>"
        + origin_note +
        "</ul>"
        "<p class=\"small muted\">说明：本工具的保护目标是“可见内容与文字含义”。为降低误改风险，PDF 中不再被绘制的旧水印资源对象可能仍作为不可见内部对象保留；这不是取证级擦除工具。</p>"
        "</details>"
    )
    policy_note = (
        "已按用户长期授权直接原位写回；未创建备份。" if mode == "in_place"
        else ("尚未写回任何原件；等待用户选择。" if proposed_mode else "本次为只读副本预览，原件未改。")
    )
    footer = (
        "<footer>文件净化器 · cleanroom %s · 生成时间 %s · %s 本机确定性处理，未调用在线 AI，未上传文档内容。"
        "自动动作只覆盖已实测的高置信规则；不确定项一律保留并询问。</footer>"
        % (_e(run.get("engine_version", "")), _e(created), _e(policy_note))
    )
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>" + ("文件净化报告（已原位写回）" if mode == "in_place" else ("文件净化分析报告（待决）" if proposed_mode else "文件净化预览报告")) + "</title><style>" + _BASE_CSS + "</style></head><body><main class=\"wrap\">"
        + "".join(tops) + "<h2>逐文件结果</h2>" + table + gallery_html + pending_html + legend + footer
        + "</main></body></html>"
    )


_QUESTION_JS = r"""
<script>
(function(){
  var cards = Array.prototype.slice.call(document.querySelectorAll('.qcard'));
  var counter = document.getElementById('answeredCount');
  function readAnswers(){
    var answers = {};
    cards.forEach(function(card){
      var checked = card.querySelector('input[type=radio]:checked');
      if (checked) answers[card.getAttribute('data-qid')] = checked.value;
    });
    return answers;
  }
  function refresh(){
    var n = Object.keys(readAnswers()).length;
    if (counter) counter.textContent = '本批 ' + n + ' / ' + cards.length + ' 题已选（未选的保持保留，不会自动删除任何页）';
  }
  document.addEventListener('change', refresh);
  refresh();
  var btn = document.getElementById('exportDecisions');
  var toast = document.getElementById('toast');
  function showToast(msg){
    if (!toast) return;
    toast.textContent = msg;
    toast.classList.add('show');
    clearTimeout(window.__cleanroomToastTimer);
    window.__cleanroomToastTimer = setTimeout(function(){toast.classList.remove('show');}, 6500);
  }
  if (btn) btn.addEventListener('click', function(){
    var answers = readAnswers();
    var payload = {
      _format: 'cleanroom.answers.v1',
      exported_at: new Date().toISOString(),
      answers: answers
    };
    var blob = new Blob([JSON.stringify(payload, null, 2)], {type:'application/json'});
    var a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'decisions.json';
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(function(){URL.revokeObjectURL(a.href);}, 2000);
    showToast('已尝试下载 decisions.json：共 ' + Object.keys(answers).length + ' 题。请把它交给下一轮应用命令。');
  });
})();
</script>
"""


def build_question_html(run: Dict[str, Any], questions_batch: Optional[List[Dict[str, Any]]] = None) -> str:
    qs = questions_batch if questions_batch is not None else [q for q in run.get("questions", []) if q.get("status") == "open"]
    cards: List[str] = []
    for i, q in enumerate(qs, 1):
        thumbs = []
        if q.get("preview_before"):
            thumbs.append(
                '<figure><img loading="lazy" src="%s" alt="原页缩小预览"><figcaption>原页 · 含待清理的水印层（仅供定位）</figcaption></figure>'
                % _e(q["preview_before"]["path"])
            )
        if q.get("preview_after"):
            thumbs.append(
                '<figure><img loading="lazy" src="%s" alt="去水印后暂未删页"><figcaption>去掉水印后 · 这一页当前仍保留</figcaption></figure>'
                % _e(q["preview_after"]["path"])
            )
        options = []
        for o in q.get("options", []):
            checked = " checked" if o["id"] == q.get("default", "keep") else ""
            options.append(
                '<label class="opt"><input type="radio" name="%s" value="%s"%s>'
                '<span class="otext"><span class="olabel">%s</span><span class="odetail">%s</span></span></label>'
                % (_e(q["id"]), _e(o["id"]), checked, _e(o.get("label", o["id"])), _e(o.get("detail", "")))
            )
        cards.append(
            '<article class="qcard" data-qid="%s">'
            '<div class="qmeta"><span class="qno">%02d</span><span class="qfile">%s</span></div>'
            '<div class="qtitle">%s</div>'
            '<div class="qtext"><b>我看到了什么：</b>%s</div>'
            '<div class="qtext"><b>为什么不能替你决定：</b>%s</div>'
            '<div class="qthumbs">%s</div>'
            '<div class="opts" role="radiogroup" aria-label="%s">%s</div>'
            '<div class="qfoot">问题编号 <code>%s</code> · 原页水印层计数 %s · 当前默认保留</div>'
            "</article>"
            % (
                _e(q["id"]), i, _e(q.get("relative_path", "")), _e(q.get("title", "")),
                _e(q.get("finding", "")), _e(q.get("why_uncertain", "")), "".join(thumbs),
                _e(q.get("title", "")), "".join(options), _e(q["id"]),
                _e(q.get("watermark_blocks_removed_on_page", 0)),
            )
        )
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>待我拍板 · 文件净化器</title><style>" + _BASE_CSS + "</style></head><body>"
        '<div class="qhead"><div class="brand">文件净化器 · 待决题单</div><div class="tools"><span class="count" id="answeredCount"></span>'
        '<button class="btn" id="exportDecisions" type="button">导出我的选择 decisions.json</button></div></div>'
        '<main class="wrap qwrap"><div class="eyebrow">YOUR CALL · 只问真正模糊的地方</div>'
        "<h1>有 " + str(len(qs)) + " 个选择题，需要你拍板</h1>"
        '<p class="lede">你只需看缩略图和选项，不用读整份文档。现在选“删除”也不会立即生效：请先导出 <code>decisions.json</code>，交给下一轮 '
        "<code>apply --answers</code> 才会应用。未作答的项保持原样，绝不会自动删页。</p>"
        '<div class="notice"><b>已自动处理的部分不需要你确认：</b>明确标记为 Watermark 的半透明叠加层、整页扫码引导广告。'
        "这里的题只涉及整页删除（会改变页数）的边界情况。</div>"
        + "".join(cards) +
        '<div class="toast" id="toast" role="status"></div>'
        '<footer>每题默认选中“保留”。答题会写入你本机下载的 decisions.json；本页不会联网上传任何内容。</footer>'
        "</main>" + _QUESTION_JS + "</body></html>"
    )


def build_questions_index_html(
    run: Dict[str, Any], batches: List[Tuple[str, List[Dict[str, Any]]]], batch_size: int
) -> str:
    """Index when a large run has more open questions than one comfortable sheet."""
    s = run.get("summary", {})
    items = []
    no = 0
    for fname, subset in batches:
        no += 1
        first, last = subset[0], subset[-1]
        items.append(
            '<div class="doc-card" style="margin:12px 0"><h3><a href="%s">第 %02d 批 · %d 题</a></h3>'
            '<div class="muted small">%s（原第 %s 页） → %s（原第 %s 页）</div></div>'
            % (
                _href_rel(fname), no, len(subset), _e(first.get("relative_path", "")), _e(first.get("page", "")),
                _e(last.get("relative_path", "")), _e(last.get("page", "")),
            )
        )
    return (
        '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        "<title>待我拍板 · 文件净化器</title><style>" + _BASE_CSS + "</style></head><body><main class=\"wrap qwrap\">"
        '<div class="eyebrow">YOUR CALL · 分批题单</div>'
        "<h1>共有 " + str(s.get("questions_open", 0)) + " 个待决项，已按每批约 " + str(batch_size) + " 题拆开</h1>"
        '<p class="lede">每批可单独作答、单独导出 decisions.json，然后分别应用；其余批次保持待决，不会被默认删除。</p>'
        '<div class="notice warn">请从第 01 批开始。每批的导出文件只包含本批选择；未答题的页保持原样。</div>' + "".join(items) +
        '<p><a class="btn ghost" href="' + _href_rel("清理报告.html") + '">返回总报告</a></p></main></body></html>'
    )

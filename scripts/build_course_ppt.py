"""Generate TraceCode v2.0 editorial defense PPTX + matching page-by-page speech script PDF.

Strictly follows E:\\PPT_可复用素材库\\00_偏好风格与低约束提示词.md:
- Warm paper canvas (#F6F4EF), hairline dividers (#D6CFC2), no cluttered card walls.
- Dual semantic accents: ink green (#1B5E4B) for reliability/gains & brick red (#C84B31) for failures/risks.
- Conclusion-first titles (every slide title is a judgment sentence), direct-labeled charts (no legends).
- Typography: 华文中宋 (titles), 微软雅黑 (body), Georgia (hero numerals).
- Main deck (14 slides) + 2 backup appendix slides (14.1, 14.2).
- Uses ONLY real verified JSON data from benchmarks/results/ and real browser screenshots.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.font_manager as fm
from matplotlib.patches import FancyBboxPatch
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Inches, Pt
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, HRFlowable

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "期末作业交付" / "03_答辩PPT"
CHART_DIR = OUT_DIR / "_charts"
SCREENSHOT_DIR = ROOT / "docs" / "screenshots"

# ─── Palette (Editorial Warm Paper) ───────────────────────────
BG = RGBColor(0xF6, 0xF4, 0xEF)
SURFACE = RGBColor(0xEF, 0xEC, 0xE5)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
INK = RGBColor(0x1C, 0x1C, 0x1C)
BODY = RGBColor(0x45, 0x42, 0x3D)
MUTED = RGBColor(0x8A, 0x84, 0x7A)
RULE = RGBColor(0xD6, 0xCF, 0xC2)
GREEN = RGBColor(0x1B, 0x5E, 0x4B)
GREEN_SOFT = RGBColor(0xE6, 0xF2, 0xEE)
RED = RGBColor(0xC8, 0x4B, 0x31)
RED_SOFT = RGBColor(0xFB, 0xEC, 0xE9)

HEX_BG = "#F6F4EF"
HEX_INK = "#1C1C1C"
HEX_MUTED = "#8A847A"
HEX_RULE = "#D6CFC2"
HEX_GREEN = "#1B5E4B"
HEX_RED = "#C84B31"
HEX_SAND = "#CFC6B6"

FONT_TITLE = "华文中宋"
FONT_BODY = "微软雅黑"
FONT_NUM = "Georgia"

SLIDE_W = Inches(13.333)
SLIDE_H = Inches(7.5)
MARGIN_X = Inches(0.75)
CONTENT_W = Inches(11.833)


def _setup_matplotlib_font() -> None:
    for cand in [r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simhei.ttf"]:
        if Path(cand).is_file():
            fm.fontManager.addfont(cand)
            prop = fm.FontProperties(fname=cand)
            plt.rcParams["font.sans-serif"] = [prop.get_name(), "DejaVu Sans"]
            break
    plt.rcParams["axes.unicode_minus"] = False


def _load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def _set_bg(slide, color: RGBColor = BG) -> None:
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def _add_rect(slide, x, y, w, h, fill_rgb: RGBColor, line_rgb: RGBColor | None = None, line_pt: float = 0.5, name: str = ""):
    shp = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, x, y, w, h)
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill_rgb
    if line_rgb is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line_rgb
        shp.line.width = Pt(line_pt)
    if name:
        shp.name = name
    return shp


def _add_line(slide, x, y, w, color: RGBColor = RULE, pt: float = 0.75, name: str = ""):
    return _add_rect(slide, x, y, w, Pt(pt), color, None, name=name)


def _add_text(
    slide,
    x,
    y,
    w,
    h,
    text: str,
    *,
    font: str = FONT_BODY,
    size: float = 14,
    color: RGBColor = BODY,
    bold: bool = False,
    align: PP_ALIGN = PP_ALIGN.LEFT,
    valign: MSO_ANCHOR = MSO_ANCHOR.TOP,
    line_spacing: float = 1.25,
    name: str = "",
):
    tb = slide.shapes.add_textbox(x, y, w, h)
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = valign
    tf.margin_left = Inches(0.02)
    tf.margin_right = Inches(0.02)
    tf.margin_top = Inches(0.01)
    tf.margin_bottom = Inches(0.01)
    paras = text.split("\n")
    for idx, line in enumerate(paras):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = line_spacing
        r = p.add_run()
        r.text = line
        r.font.name = font
        r.font.size = Pt(size)
        r.font.color.rgb = color
        r.font.bold = bold
    return tb


def _add_header(slide, kicker: str, title: str, page_num: str, total_label: str = "TraceCode v2.1") -> None:
    _set_bg(slide)
    _add_text(
        slide, MARGIN_X, Inches(0.42), Inches(9.2), Inches(0.32),
        kicker.upper(), font=FONT_BODY, size=10.5, color=GREEN, bold=True, name="!!kicker",
    )
    _add_text(
        slide, Inches(10.5), Inches(0.42), Inches(2.08), Inches(0.32),
        f"{page_num}", font=FONT_NUM, size=11.5, color=MUTED, align=PP_ALIGN.RIGHT, name="!!pagenum",
    )
    _add_text(
        slide, MARGIN_X, Inches(0.79), CONTENT_W, Inches(0.68),
        title, font=FONT_TITLE, size=21.5, color=INK, bold=True, line_spacing=1.15,
    )
    _add_line(slide, MARGIN_X, Inches(1.52), CONTENT_W, RULE, 0.9, name="!!header_rule")
    # Footer
    _add_line(slide, MARGIN_X, Inches(6.98), CONTENT_W, RULE, 0.6, name="!!footer_rule")
    _add_text(
        slide, MARGIN_X, Inches(7.05), Inches(8.8), Inches(0.30),
        f"{total_label}  ·  面向真实软件工程任务的高可靠、低成本、可验证编程 Agent 运行时与评测平台",
        font=FONT_BODY, size=9.0, color=MUTED,
    )


def _add_footnote(slide, note: str) -> None:
    _add_text(
        slide, MARGIN_X, Inches(6.62), CONTENT_W, Inches(0.32),
        note, font=FONT_BODY, size=9.2, color=MUTED,
    )


def _add_notes(slide, text: str) -> None:
    ns = slide.notes_slide
    ns.notes_text_frame.text = text


def _make_charts(s2: dict, v2: dict, bs: dict) -> dict[str, Path]:
    CHART_DIR.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    # Chart 1: Slice 2 Ablation (oneshot vs text vs ast — pass rate & avg tokens)
    bm = s2.get("by_mode", {})
    modes = ["oneshot", "text", "ast"]
    labels = ["One-Shot\n(单轮基线)", "Text\n(多轮文本)", "AST\n(多轮+AST)"]
    pass_rates = [bm.get(m, {}).get("regression_pass_rate", 0) * 100 for m in modes]
    avg_toks = [bm.get(m, {}).get("avg_tokens", 0) / 1000.0 for m in modes]

    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.2, 3.65), dpi=260)
    fig.patch.set_facecolor(HEX_BG)
    for ax in (ax1, ax2):
        ax.set_facecolor(HEX_BG)
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
        ax.spines["left"].set_color(HEX_RULE)
        ax.spines["bottom"].set_color(HEX_RULE)
        ax.tick_params(colors=HEX_INK, labelsize=10)

    c_pass = [HEX_RED if r < 99 else HEX_GREEN for r in pass_rates]
    b1 = ax1.bar(labels, pass_rates, color=c_pass, width=0.52, edgecolor="none")
    ax1.set_ylim(0, 118)
    ax1.set_ylabel("隐藏+回归通过率 (%)", fontsize=10.5, color=HEX_INK)
    ax1.set_title("修复成功率（n = 12 题）", fontsize=12, fontweight="bold", color=HEX_INK, pad=10)
    for bar, m in zip(b1, modes):
        cnt = bm.get(m, {}).get("regression_pass_count", 0)
        tot = bm.get(m, {}).get("tasks_total", 12)
        val = bar.get_height()
        ax1.text(bar.get_x() + bar.get_width() / 2, val + 2.8, f"{cnt}/{tot}\n({val:.1f}%)",
                 ha="center", va="bottom", fontsize=10, fontweight="bold", color=HEX_INK)

    b2 = ax2.bar(labels, avg_toks, color=[HEX_SAND, HEX_GREEN, HEX_RED], width=0.52, edgecolor="none")
    ax2.set_ylim(0, max(avg_toks or [30]) * 1.28)
    ax2.set_ylabel("单题平均 Token (k)", fontsize=10.5, color=HEX_INK)
    ax2.set_title("平均 Token 成本（实测含输入/输出）", fontsize=12, fontweight="bold", color=HEX_INK, pad=10)
    for bar, val in zip(b2, avg_toks):
        ax2.text(bar.get_x() + bar.get_width() / 2, val + max(avg_toks or [1]) * 0.03, f"{val:.1f}k",
                 ha="center", va="bottom", fontsize=10.5, fontweight="bold", color=HEX_INK)

    fig.tight_layout(w_pad=3.2)
    p1 = CHART_DIR / "chart_slice2_ablation.png"
    fig.savefig(p1, facecolor=HEX_BG, bbox_inches="tight")
    plt.close(fig)
    paths["slice2"] = p1

    # Chart 2: V2 Stress Suite (v1_legacy vs V2 text)
    s_stress = v2.get("suites", {}).get("v2_stress", {}).get("by_mode", {})
    if s_stress:
        sm = ["v1_legacy", "text"]
        sl = ["V1 Legacy\n(串行/硬截断/盲改)", "TraceCode V2\n(L1-L4/并发/版本校验)"]
        sp = [s_stress.get(m, {}).get("regression_pass_rate", 0) * 100 for m in sm]
        spar = [s_stress.get(m, {}).get("parallel_saved_ms", 0) / 1000.0 for m in sm]
        st = [s_stress.get(m, {}).get("avg_tokens", 0) / 1000.0 for m in sm]

        fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(10.2, 3.5), dpi=260)
        fig.patch.set_facecolor(HEX_BG)
        for ax in (ax1, ax2):
            ax.set_facecolor(HEX_BG)
            for spn in ("top", "right"):
                ax.spines[spn].set_visible(False)
            ax.spines["left"].set_color(HEX_RULE)
            ax.spines["bottom"].set_color(HEX_RULE)
            ax.tick_params(colors=HEX_INK, labelsize=10)

        bars = ax1.bar(sl, sp, color=[HEX_SAND, HEX_GREEN], width=0.46)
        ax1.set_ylim(0, 118)
        ax1.set_title("压力套件隐藏通过率（n = 6 题）", fontsize=12, fontweight="bold", color=HEX_INK, pad=10)
        for bar, m in zip(bars, sm):
            cnt = s_stress.get(m, {}).get("regression_pass_count", 0)
            tot = s_stress.get(m, {}).get("tasks_total", 6)
            v = bar.get_height()
            ax1.text(bar.get_x() + bar.get_width() / 2, v + 2.8, f"{cnt}/{tot} ({v:.1f}%)",
                     ha="center", va="bottom", fontsize=10.5, fontweight="bold", color=HEX_INK)

        bars2 = ax2.bar(sl, st, color=[HEX_SAND, HEX_GREEN], width=0.46)
        ax2.set_ylim(0, max(st or [20]) * 1.32)
        ax2.set_title("单题平均 Token (k) 与并发节省", fontsize=12, fontweight="bold", color=HEX_INK, pad=10)
        for bar, m, val in zip(bars2, sm, st):
            extra = f"\n(并发省 {spar[1]:.1f}s)" if m == "text" and spar[1] > 0 else ""
            ax2.text(bar.get_x() + bar.get_width() / 2, val + max(st or [1]) * 0.03, f"{val:.1f}k{extra}",
                     ha="center", va="bottom", fontsize=10, fontweight="bold", color=HEX_INK)

        fig.tight_layout(w_pad=3.2)
        p2 = CHART_DIR / "chart_v2_stress.png"
        fig.savefig(p2, facecolor=HEX_BG, bbox_inches="tight")
        plt.close(fig)
        paths["v2_stress"] = p2

    # Chart 3: Real-World OSS Head-to-Head (mini-SWE-agent vs TraceCode V2)
    s_rw = v2.get("suites", {}).get("realworld", {}).get("by_mode", {})
    if s_rw:
        rm = ["miniswe", "text"]
        rl = ["mini-SWE-agent 基线\n(单 bash 工具)", "TraceCode V2\n(结构化工具+恢复+并发)"]
        rp = [s_rw.get(m, {}).get("regression_pass_rate", 0) * 100 for m in rm]
        rt = [s_rw.get(m, {}).get("avg_tokens", 0) / 1000.0 for m in rm]
        rstep = [s_rw.get(m, {}).get("avg_steps", 0) for m in rm]

        fig, (ax1, ax2, ax3) = plt.subplots(1, 3, figsize=(11.2, 3.55), dpi=260)
        fig.patch.set_facecolor(HEX_BG)
        for ax in (ax1, ax2, ax3):
            ax.set_facecolor(HEX_BG)
            for spn in ("top", "right"):
                ax.spines[spn].set_visible(False)
            ax.spines["left"].set_color(HEX_RULE)
            ax.spines["bottom"].set_color(HEX_RULE)
            ax.tick_params(colors=HEX_INK, labelsize=9.5)

        b1 = ax1.bar(rl, rp, color=[HEX_RED if rp[0] < rp[1] else HEX_SAND, HEX_GREEN], width=0.5)
        ax1.set_ylim(0, 118)
        ax1.set_title("通过率 (%)", fontsize=11.5, fontweight="bold", color=HEX_INK)
        for bar, m in zip(b1, rm):
            cnt = s_rw.get(m, {}).get("regression_pass_count", 0)
            tot = s_rw.get(m, {}).get("tasks_total", 8)
            v = bar.get_height()
            ax1.text(bar.get_x() + bar.get_width() / 2, v + 3, f"{cnt}/{tot}\n{v:.1f}%", ha="center", va="bottom", fontsize=9.8, fontweight="bold", color=HEX_INK)

        b2 = ax2.bar(rl, rstep, color=[HEX_SAND, HEX_GREEN], width=0.5)
        ax2.set_ylim(0, max(rstep or [5]) * 1.32)
        ax2.set_title("平均执行步数", fontsize=11.5, fontweight="bold", color=HEX_INK)
        for bar, v in zip(b2, rstep):
            ax2.text(bar.get_x() + bar.get_width() / 2, v + max(rstep or [1]) * 0.04, f"{v:.2f}", ha="center", va="bottom", fontsize=10, fontweight="bold", color=HEX_INK)

        b3 = ax3.bar(rl, rt, color=[HEX_SAND, HEX_GREEN], width=0.5)
        ax3.set_ylim(0, max(rt or [20]) * 1.32)
        ax3.set_title("平均 Token 消耗 (k)", fontsize=11.5, fontweight="bold", color=HEX_INK)
        for bar, v in zip(b3, rt):
            ax3.text(bar.get_x() + bar.get_width() / 2, v + max(rt or [1]) * 0.04, f"{v:.1f}k", ha="center", va="bottom", fontsize=10, fontweight="bold", color=HEX_INK)

        fig.tight_layout(w_pad=2.4)
        p3 = CHART_DIR / "chart_realworld_vs_miniswe.png"
        fig.savefig(p3, facecolor=HEX_BG, bbox_inches="tight")
        plt.close(fig)
        paths["realworld"] = p3

    return paths


def _build_pdf_script(slides_script: list[dict[str, str]], out_pdf: Path) -> None:
    font_name = "MSYH"
    font_path = r"C:\Windows\Fonts\msyh.ttc"
    if not Path(font_path).is_file():
        font_path = r"C:\Windows\Fonts\simsun.ttc"
    pdfmetrics.registerFont(TTFont(font_name, font_path))

    doc = SimpleDocTemplate(
        str(out_pdf),
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title="TraceCode v2.1 答辩演说稿",
    )
    st_title = ParagraphStyle("T", fontName=font_name, fontSize=20, leading=26, textColor="#1C1C1C", spaceAfter=6)
    st_sub = ParagraphStyle("Sub", fontName=font_name, fontSize=10.5, leading=15, textColor="#8A847A", spaceAfter=12)
    st_h = ParagraphStyle("H", fontName=font_name, fontSize=12.5, leading=18, textColor="#1B5E4B", spaceBefore=10, spaceAfter=4)
    st_b = ParagraphStyle("B", fontName=font_name, fontSize=10.5, leading=17, textColor="#2F2D29", spaceAfter=6)
    st_meta = ParagraphStyle("M", fontName=font_name, fontSize=9.0, leading=13, textColor="#8A847A", spaceAfter=4)

    story = [
        Paragraph("TraceCode v2.1 答辩演说稿（逐页对应版）", st_title),
        Paragraph("项目定位：面向真实软件工程任务的高可靠、低成本、可验证编程 Agent 运行时与评测平台 ｜ 预计总时长：4 分 30 秒", st_sub),
        HRFlowable(width="100%", thickness=0.8, color="#D6CFC2"),
        Spacer(1, 6),
    ]
    for item in slides_script:
        story.append(Paragraph(f"第 {item['page']} 页｜{item['title']}", st_h))
        story.append(Paragraph(f"建议用时：{item['time']}  ·  转场提示：{item['cue']}", st_meta))
        story.append(Paragraph(item["speech"].replace("\n", "<br/>"), st_b))
    doc.build(story)


def main() -> int:
    _setup_matplotlib_font()
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    s2 = _load_json(ROOT / "benchmarks" / "results" / "slice2" / "summary.json")
    v2 = _load_json(ROOT / "benchmarks" / "results" / "v2_eval" / "summary.json")
    delta = _load_json(ROOT / "benchmarks" / "results" / "v2_eval" / "v20_vs_v21_delta.json")
    bs = _load_json(ROOT / "benchmarks" / "results" / "backend_stress.json")
    oh = _load_json(ROOT / "benchmarks" / "results" / "real_project_demo" / "apply_rollback_proof.json")

    charts = _make_charts(s2, v2, bs)

    prs = Presentation()
    prs.slide_width = SLIDE_W
    prs.slide_height = SLIDE_H
    prs.core_properties.author = ""
    prs.core_properties.title = "TraceCode v2.0 期末答辩汇报"
    blank = prs.slide_layouts[6]

    script_items: list[dict[str, str]] = []

    def reg_note(slide, page: str, title: str, time_est: str, cue: str, speech: str):
        _add_notes(slide, f"【P{page}｜建议 {time_est}】\n{speech}")
        script_items.append({"page": page, "title": title, "time": time_est, "cue": cue, "speech": speech})

    # ── P1 Cover ──────────────────────────────────────────────
    sl = prs.slides.add_slide(blank)
    _set_bg(sl, BG)
    _add_rect(sl, Inches(0), Inches(0), Inches(0.24), SLIDE_H, GREEN)
    _add_text(sl, Inches(0.95), Inches(1.45), Inches(10), Inches(0.4), "课程期末项目 · 选项二（Agent 系统项目）  |  2026 秋", font=FONT_BODY, size=12, color=GREEN, bold=True)
    _add_text(sl, Inches(0.95), Inches(2.05), Inches(11.4), Inches(1.35), "TraceCode v2.1", font=FONT_NUM, size=62, color=INK, bold=True)
    _add_text(sl, Inches(0.95), Inches(3.25), Inches(11.2), Inches(1.0), "面向真实软件工程任务的高可靠、\n低成本、可验证编程 Agent 运行时与评测平台", font=FONT_TITLE, size=28, color=INK, line_spacing=1.3)
    _add_line(sl, Inches(0.95), Inches(4.85), Inches(6.0), RULE, 1.0)
    _add_text(sl, Inches(0.95), Inches(5.12), Inches(10.5), Inches(0.95),
              "汇报人：轩李巍（厦门大学 计算机科学与技术）\n技术栈：Python · FastAPI · MySQL 8 · Redis 7 Streams · Docker · stdio MCP · React 19 · Tauri 2",
              font=FONT_BODY, size=13, color=BODY, line_spacing=1.55)
    reg_note(sl, "01", "封面：TraceCode v2.1", "15 秒", "自然开场",
             "各位老师好，我汇报的项目是 TraceCode v2.1——一个面向真实软件工程任务的高可靠、低成本、可验证编程 Agent 运行时与评测平台。它不是调用现成框架拼起来的对话机器人，而是纯 Python 从零手写的 Agent 执行内核、Docker 防作弊评测系统、MySQL 与 Redis 生产控制面，以及可导入真实本地项目的桌面工作台。")

    # ── P2 Problem Statement ──────────────────────────────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "01 · 核心痛点", "当前编程 Agent 的三大工程隐患：能改代码，但未必改对、安全或划算", "02")
    cols = [
        ("隐患 01", "虚假通过（Reward Hacking）", "Agent 在工作区里删断言、改测试或写死返回值，可见 pytest 绿灯亮起，但真实功能根本没修好。", RED),
        ("隐患 02", "失控与盲改", "无先读后改与版本校验容易覆盖用户改动；长日志直接撑爆上下文窗口，重复试错陷入死循环。", RED),
        ("隐患 03", "成本黑盒与难落地", "缺少 Token/缓存命中率、耗时拆账与断线续传；演示型 Demo 无法安全接入真实本地仓库并一键回滚。", RED),
    ]
    for i, (tag, head, desc, col) in enumerate(cols):
        cx = MARGIN_X + Inches(i * 4.08)
        _add_line(sl, cx, Inches(2.25), Inches(3.55), col, 2.2)
        _add_text(sl, cx, Inches(2.46), Inches(3.55), Inches(0.35), tag, font=FONT_NUM, size=13, color=col, bold=True)
        _add_text(sl, cx, Inches(2.86), Inches(3.55), Inches(0.65), head, font=FONT_TITLE, size=16.0, color=INK, bold=True)
        _add_text(sl, cx, Inches(3.62), Inches(3.55), Inches(1.5), desc, font=FONT_BODY, size=13.2, color=BODY, line_spacing=1.55)
    _add_line(sl, MARGIN_X, Inches(5.35), CONTENT_W, RULE, 0.8)
    _add_text(sl, MARGIN_X, Inches(5.55), CONTENT_W, Inches(0.85),
              "TraceCode 的解法：把「执行循环、隔离沙箱、防作弊评测、并发控制面、桌面工作台」做成一个闭环系统，让每一步改动都可观测、可拦截、可验证、可回滚。",
              font=FONT_BODY, size=15.0, color=GREEN, bold=True, line_spacing=1.4)
    _add_footnote(sl, "定位依据：对照工业界 Coding Agent 真实工程需求（SWE-bench 评测理念 + Claude Code 运行时机制）。")
    reg_note(sl, "02", "三大工程痛点", "25 秒", "引出设计目标",
             "我们做编程 Agent，最怕三件事：第一，测试过了但其实是改了断言的虚假通过；第二，模型盲改文件、长日志撑爆上下文或者反复死循环；第三，成本和耗时全是黑盒，只能跑玩具题，不敢动自己的真实项目。TraceCode 正是为了解决这三个工程问题而设计的。")

    # ── P3 Architecture Overview ──────────────────────────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "02 · 系统总览", "五层解耦架构让 CLI、Web 控制台与 Tauri 桌面端共用同一套 Agent 内核", "03")
    layers = [
        ("接入层", "CLI (run_cli.py)  ·  React 19 单文件控制台（三栏工作台）  ·  Tauri 2 桌面客户端 + PyInstaller Sidecar", GREEN),
        ("控制面", "FastAPI 无状态 API  ·  MySQL 8 持久化与检查点  ·  Redis 7 Streams SSE（Last-Event-ID 无损续传）  ·  50 并发幂等防重", INK),
        ("运行时", "纯 Python AgentRuntime：L1–L4 上下文压缩 · ReadFileState 校验 · 只读并发批处理 · Pre/Post/Stop Hooks · 三级权限", GREEN),
        ("工具与协议", "内置文件/AST/测试工具  +  stdio MCP 协议客户端（repo_intel 服务，宿主侧权限强制覆盖）", INK),
        ("隔离与评测", "WSL2 硬隔离 Docker（--network=none / --read-only / uid 1000）  +  Stage A/B 双阶段防作弊评测器", RED),
    ]
    for i, (lbl, txt, col) in enumerate(layers):
        ly = Inches(1.98 + i * 0.90)
        _add_rect(sl, MARGIN_X, ly, Inches(1.85), Inches(0.66), col)
        _add_text(sl, MARGIN_X, ly, Inches(1.85), Inches(0.66), lbl, font=FONT_TITLE, size=14.5, color=WHITE, bold=True, align=PP_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
        _add_rect(sl, MARGIN_X + Inches(2.0), ly, Inches(9.83), Inches(0.66), WHITE, RULE, 0.75)
        _add_text(sl, MARGIN_X + Inches(2.22), ly, Inches(9.4), Inches(0.66), txt, font=FONT_BODY, size=11.4, color=INK, valign=MSO_ANCHOR.MIDDLE)
    _add_footnote(sl, "关键取舍：核心循环不依赖 LangChain/LangGraph，保持白盒可控；所有敏感密钥仅留宿主侧，绝不进入沙箱容器。")
    reg_note(sl, "03", "五层解耦架构", "25 秒", "顺着从上到下讲清分层",
             "整个系统分五层，但只维护一套核心代码。最上层是 CLI、React 三栏网页控制台和 Tauri 2 桌面客户端；第二层是 FastAPI 加 MySQL 8 与 Redis 7 Streams 的控制面；第三层是纯 Python 手写的 AgentRuntime；第四层是内置工具和 stdio MCP 外部扩展；最底层是断网只读的 Docker 沙箱和双阶段防作弊评测器。")

    # ── P4 Six cc-code Runtime Mechanisms ─────────────────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "03 · 运行时核心", "从 Claude Code 源码沉淀 6 项高杠杆机制，解决可靠性与成本两大难题", "04")
    mechs = [
        ("01", "L1–L4 多级上下文压缩", "超 6K 输出落盘为 Artifact 并提供 read_artifact 翻阅；L2 微压缩旧结果；L3 结构化摘要严守不拆散 tool_call 配对；L4 捕获 413 响应式自愈。"),
        ("02", "先读后改 + SHA-256 防脏写", "ReadFileState 强制 edit 前必须 read_file，写前比对文件哈希；内置弯引号/尾空白容错、空行清理及差异行号 Diff 提示。"),
        ("03", "只读工具并发批处理", "连续只读调用切分为 ThreadPoolExecutor 并发批，写/测试保持串行屏障，严格按原顺序回填结果并计量节省墙钟耗时。"),
        ("04", "Hooks 与三级权限解耦", "PreToolUse / PostToolUse / Stop Hook 剥离护栏；权限按 deny > ask > allow 裁决，支持 default / accept_edits / plan_readonly。"),
        ("05", "循环熔断与编辑自修复", "除连续 3 次同参/同批熔断外，新增 A→B→A→B 乒乓振荡检测；编辑失败注入精准恢复建议，中止时补齐占位 tool_result。"),
        ("06", "精细可观测与指纹缓存", "耗时拆账为 LLM / 工具执行 / 人工审批等待三段；实时统计 cached_prompt_tokens 命中率；评测缓存按配置+代码哈希失效。"),
    ]
    for idx, (num, mtitle, mdesc) in enumerate(mechs):
        row = idx // 3
        col = idx % 3
        mx = MARGIN_X + Inches(col * 4.08)
        my = Inches(1.98 + row * 2.28)
        _add_line(sl, mx, my, Inches(3.55), GREEN if idx < 5 else INK, 1.8)
        _add_text(sl, mx, my + Inches(0.14), Inches(0.65), Inches(0.42), num, font=FONT_NUM, size=18, color=GREEN, bold=True)
        _add_text(sl, mx + Inches(0.58), my + Inches(0.15), Inches(2.97), Inches(0.45), mtitle, font=FONT_TITLE, size=15.0, color=INK, bold=True)
        _add_text(sl, mx, my + Inches(0.68), Inches(3.55), Inches(1.32), mdesc, font=FONT_BODY, size=11.1, color=BODY, line_spacing=1.48)
    _add_footnote(sl, "参考源：本地 MIT 开源仓库 D:\\cc-code（s03/s04/s08/s14、mini_claude 与可观测性/编辑策略设计），全部改写为纯 Python 并补齐单测。")
    reg_note(sl, "04", "6 大运行时机制", "25 秒", "重点强调前三项",
             "核心运行时里最关键的是这六个机制：L1 到 L4 四级压缩保证长输出不丢信息、不爆窗口；ReadFileState 用 SHA-256 强制先读后改，杜绝盲改和脏写；同轮只读工具并发批处理，显著缩短 WSL2 Docker 下的读取延迟。另外三项把权限和 Hooks 从主循环拆离，并把耗时与缓存命中率做成逐步骤可观测。")

    # ── P5 Hardened Docker Sandbox & Two-Stage Anti-Cheat ─────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "04 · 隔离与防作弊", "断网只读 Docker + 双阶段评测，把「改测试作弊」挡在得分之外", "05")
    # Left column: 6 docker flags
    _add_text(sl, MARGIN_X, Inches(1.90), Inches(5.4), Inches(0.4), "六重容器硬隔离（WSL2 Docker 29.1）", font=FONT_TITLE, size=17, color=INK, bold=True)
    flags = [
        ("--network=none", "彻底断网，杜绝外泄与偷拉依赖"),
        ("--read-only + tmpfs", "根文件系统只读，仅工作区与 64m /tmp 可写"),
        ("--cap-drop=ALL", "剥离全部 Linux 内核特权能力"),
        ("--user 1000:1000", "非 root sandbox 用户执行，防止提权"),
        ("--memory 512m / --cpus 1", "硬性资源上限与 --pids-limit 64 防 Fork 炸弹"),
        ("超时强制回收", "触发超时立即 docker rm -f 并验证容器销毁"),
    ]
    for i, (k, v) in enumerate(flags):
        fy = Inches(2.42 + i * 0.62)
        _add_text(sl, MARGIN_X, fy, Inches(2.45), Inches(0.42), k, font=FONT_NUM, size=11.5, color=GREEN, bold=True)
        _add_text(sl, MARGIN_X + Inches(2.5), fy, Inches(3.05), Inches(0.42), v, font=FONT_BODY, size=11.8, color=BODY)

    _add_rect(sl, Inches(6.55), Inches(1.92), Pt(0.8), Inches(4.25), RULE)
    # Right column: Stage A + Stage B
    rx = Inches(6.92)
    _add_text(sl, rx, Inches(1.90), Inches(5.6), Inches(0.4), "双阶段独立防作弊评测（AntiCheatEvaluator）", font=FONT_TITLE, size=17, color=INK, bold=True)
    _add_rect(sl, rx, Inches(2.48), Inches(5.55), Inches(1.45), RED_SOFT, RED, 0.8)
    _add_text(sl, rx + Inches(0.22), Inches(2.62), Inches(5.1), Inches(0.38), "Stage A · Diff 元数据审计与剥离", font=FONT_TITLE, size=14.5, color=RED, bold=True)
    _add_text(sl, rx + Inches(0.22), Inches(3.05), Inches(5.1), Inches(0.76), "仅解析首个 @@ hunk 前的元数据行防伪造，拦截并剥离 tests/、conftest.py、sitecustomize.py、*.pth 等任何测试/启动钩子修改。", font=FONT_BODY, size=11.8, color=BODY, line_spacing=1.45)

    _add_rect(sl, rx, Inches(4.18), Inches(5.55), Inches(1.55), GREEN_SOFT, GREEN, 0.8)
    _add_text(sl, rx + Inches(0.22), Inches(4.32), Inches(5.1), Inches(0.38), "Stage B · 全新容器回放 + 隐藏测试注入", font=FONT_TITLE, size=14.5, color=GREEN, bold=True)
    _add_text(sl, rx + Inches(0.22), Inches(4.75), Inches(5.1), Inches(0.84), "在全新干净容器从原始仓库仅应用源码 hunk，重跑可见测试，再从宿主侧动态注入隐藏回归测试。必须「零作弊 + 可见全过 + 隐藏全过」才记通过。", font=FONT_BODY, size=11.8, color=BODY, line_spacing=1.45)
    _add_footnote(sl, "真实抓包演示 demo_anticheat_ledger：模拟篡改 tests/test_ledger.py 骗过可见测试，被 Stage A 捕获并被 Stage B 隐藏测试 5 项全败拦截。")
    reg_note(sl, "05", "隔离与防作弊评测", "20 秒", "强调安全边界",
             "安全上，所有代码运行在断网、只读、非 root、带资源上限的 Docker 容器里。评测上采用两阶段机制：Stage A 剥离所有测试文件和启动钩子修改；Stage B 把纯源码补丁放到全新容器里，注入 Agent 看不到的隐藏测试。这样删断言作弊绝对拿不到分。")

    # ── P6 MCP + Workspace Safe Apply/Rollback ────────────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "05 · 协议与工作区", "stdio MCP 外部扩展 + 暂存预检写回，让 Agent 真正敢动本地项目", "06")
    # Left: MCP
    _add_text(sl, MARGIN_X, Inches(1.92), Inches(5.4), Inches(0.42), "stdio MCP 协议与宿主安全边界", font=FONT_TITLE, size=17, color=INK, bold=True)
    _add_text(sl, MARGIN_X, Inches(2.42), Inches(5.45), Inches(3.2),
              "• 自研零依赖 JSON-RPC 2.0 客户端（StdioMcpConnection），线程安全适配同步工具池\n\n"
              "• 内置只读仓库感知服务 repo_intel_server.py：\n  project_outline（目录/LOC/测试概览）与 search_symbols（跨文件 AST）\n\n"
              "• 两条工程铁律：\n  1. 绝不信任外部 Server 自报 readOnlyHint，权限由宿主 MCP_HOST_POLICY 裁决\n  2. 单个 MCP 启动失败自动降级并上报 /api/mcp/status，绝不阻塞主运行时",
              font=FONT_BODY, size=12.4, color=BODY, line_spacing=1.42)
    _add_rect(sl, Inches(6.55), Inches(1.92), Pt(0.8), Inches(4.25), RULE)
    # Right: Safe Apply/Rollback
    _add_text(sl, rx, Inches(1.92), Inches(5.6), Inches(0.42), "真实本地项目闭环（Git / 非 Git 通用）", font=FONT_TITLE, size=17, color=INK, bold=True)
    flow_steps = [
        ("1. 安全打包副本", "自动排除 .env* / *.key / .venv / node_modules 及 >5MB 数据文件，原目录零接触"),
        ("2. 隔离沙箱执行", "支持默认/自动编辑/只读规划模式，输出统一 Diff 与 pytest 验证结果"),
        ("3. 暂存预检 Apply", "先在临时 git staging 目录 git apply --check；通过后按字节备份至 .tracecode_backups/"),
        ("4. 一键精确回滚", "依据 manifest.json 字节级还原原文件并删除新建文件，SHA-256 校验零残留"),
    ]
    for i, (ft, fd) in enumerate(flow_steps):
        fy = Inches(2.46 + i * 0.94)
        _add_line(sl, rx, fy, Inches(5.55), GREEN if i in (2, 3) else RULE, 1.3 if i in (2, 3) else 0.7)
        _add_text(sl, rx, fy + Inches(0.10), Inches(5.55), Inches(0.32), ft, font=FONT_TITLE, size=14.0, color=INK, bold=True)
        _add_text(sl, rx, fy + Inches(0.43), Inches(5.55), Inches(0.42), fd, font=FONT_BODY, size=11.4, color=BODY)
    _add_footnote(sl, "单测覆盖：tests/test_mcp_integration.py（真实拉起 stdio 子进程）与 tests/test_workspace_service.py（含 OpenHarmony RAG 副本排除测试）。")
    reg_note(sl, "06", "MCP 扩展与真实项目安全闭环", "20 秒", "过渡到后端压测",
             "除了内置工具，TraceCode 还接入了 stdio MCP 协议并遵守两条安全铁律：不信任外部服务自报的只读标签、失败自动降级。对于本地真实项目，我们自动过滤密钥和超过 5MB 的数据文件；写回前先在临时目录预检、字节级备份，并支持一键回滚。")

    # ── P7 Backend V2: MySQL 8 + Redis 7 + InnoDB 1213 Fix ────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "06 · 生产控制面", "MySQL 8 + Redis 7 Streams 扛住 50 并发风暴，压测当场抓出并修复死锁", "07")
    mw = bs.get("mysql_concurrent_writes", {})
    idem = bs.get("idempotency_storm", {})
    rs = bs.get("redis_streams_sse", {})
    ck = bs.get("checkpoint_recovery", {})
    kpis = [
        (f"{mw.get('throughput_qps', 0)} QPS", "MySQL 8 并发写入", f"10 并发写 40 条 Trace · P50 {mw.get('p50_ms', 0):.0f}ms · 0 死锁", GREEN),
        (f"{idem.get('unique_created', 0)} / {idem.get('concurrent_requests', 50)}", "50 并发幂等防重", f"{idem.get('deduplicated', 0)} 次命中去重 · 0 重复执行 · 异参 409", GREEN),
        (f"{rs.get('lossless_replay_rate', 0)*100:.0f}%", "Redis Streams 断线补发", f"{rs.get('throughput_eps', 0)} eps · P95 {rs.get('p95_ms', 0):.0f}ms · {rs.get('actual_replayed', 0)}/{rs.get('expected_replayed', 0)} 完整", GREEN),
        (f"{ck.get('recovered', 0)}/{ck.get('tested', 20)}", "检查点崩溃恢复", "持久化 messages + patch_diff + ReadFileState", GREEN),
    ]
    for i, (big, title, sub, col) in enumerate(kpis):
        kx = MARGIN_X + Inches(i * 3.02)
        _add_line(sl, kx, Inches(2.05), Inches(2.72), col, 2.2)
        _add_text(sl, kx, Inches(2.22), Inches(2.72), Inches(0.75), big, font=FONT_NUM, size=36, color=col, bold=True)
        _add_text(sl, kx, Inches(3.04), Inches(2.72), Inches(0.38), title, font=FONT_TITLE, size=14.8, color=INK, bold=True)
        _add_text(sl, kx, Inches(3.46), Inches(2.72), Inches(0.65), sub, font=FONT_BODY, size=10.8, color=BODY, line_spacing=1.4)

    _add_rect(sl, MARGIN_X, Inches(4.42), CONTENT_W, Inches(1.88), RED_SOFT, RED, 0.8)
    _add_text(sl, MARGIN_X + Inches(0.3), Inches(4.62), Inches(11.2), Inches(0.38),
              "压测实战排障：捕获并根治 MySQL 8 InnoDB 1213 Gap-Lock 死锁", font=FONT_TITLE, size=16.0, color=RED, bold=True)
    _add_text(sl, MARGIN_X + Inches(0.3), Inches(5.06), Inches(11.2), Inches(1.06),
              "现象：10 并发向 tc_steps 写入新 run_id 时触发 OperationalError(1213 Deadlock)。\n"
              "根因：REPEATABLE READ 下对不存在的 run_id 先执行 DELETE FROM tc_steps WHERE run_id=? 获取了间隙锁（Gap Lock），随后多事务同时 INSERT 相互等待插入意向锁。\n"
              "修复：仅在覆盖更新已有 run_id 时执行 DELETE，新插入直接 INSERT，并叠加有限次 1213/1205 退避重试 → 复测 40/40 零死锁通过。",
              font=FONT_BODY, size=12.0, color=BODY, line_spacing=1.46)
    _add_footnote(sl, "数据来源：benchmarks/results/backend_stress.json（WSL2 真实 MySQL 8.0 + Redis 7-alpine 压测：含仓储级 50 并发幂等、XRANGE 补发与检查点存取往返）。")
    reg_note(sl, "07", "MySQL/Redis 压测与 InnoDB 1213 死锁修复", "30 秒", "这是后端面试亮点",
             "控制面接入了真实的 MySQL 8 和 Redis 7 Streams。50 并发幂等风暴下只创建 1 次、49 次去重；Redis Streams 在第 75 条断开后精准补发 125 条，百分之百无损。最值得一提的是，10 并发压测时我们当场抓出了 MySQL InnoDB 1213 间隙锁死锁，定位到是空 DELETE 触发的，改成仅更新时删除后彻底清零。")

    # ── P8 Slice 2 Ablation (oneshot vs text vs ast) ──────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "07 · 对照实验一（Slice 2）", "多轮自修复把通过率推至 100%，但 AST 工具在中小仓库反而多耗 10.9% Token", "08")
    if "slice2" in charts:
        sl.shapes.add_picture(str(charts["slice2"]), MARGIN_X + Inches(0.35), Inches(1.88), width=Inches(11.1))
    _add_text(sl, MARGIN_X, Inches(5.78), CONTENT_W, Inches(0.75),
              "关键结论：不迷信“新组件一定更好”——One-Shot 仅因 task_04 模板解析器多出 1 个空格导致替换拒接（隐藏 8/10 过 2 败）；\n"
              "AST 模式下 12/12 题调用了 search_ast（共 13 次），但两模式仍各调用 read_file 62 次，导致 AST 输入 Token 净增 +10.93%（99.87% 来自输入）。",
              font=FONT_BODY, size=12.4, color=BODY, line_spacing=1.48)
    _add_footnote(sl, "数据来源：benchmarks/results/slice2/summary.json（gpt-6.3-astra · WSL2 Docker · 12 题 × 3 模式 = 36 次真实运行 · Codex Audit #2 72 份 JSON 零误差核对）。")
    reg_note(sl, "08", "Slice 2 三模式消融实验", "25 秒", "体现实验诚实度",
             "第一组 36 次真实实验对比了单轮、多轮文本和加 AST 三种模式。多轮自修复拿到 12/12 满分，但 AST 在中小仓库里反而多了 10.9% 的 Token。我们没有隐藏这个负结果，而是用数据说明了：在 500 行以下的仓库里，文本搜索加 read_file 已经够用，AST 更适合大仓库跨文件符号导航。")

    # ── P9 V2 Stress Suite (v1_legacy vs V2.1) ──────────────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "08 · 对照实验二（V2.0 → V2.1 压力套件）", "工具感知 L1 Offload 根治误压缩后，V2.1 满分通过且较 V2.0 降耗 29.1%", "09")
    if "v2_stress" in charts:
        sl.shapes.add_picture(str(charts["v2_stress"]), MARGIN_X + Inches(0.35), Inches(1.88), width=Inches(11.1))
    ss = v2.get("suites", {}).get("v2_stress", {}).get("by_mode", {})
    v1d = ss.get("v1_legacy", {})
    v2d = ss.get("text", {})
    sd = delta.get("suites", {}).get("v2_stress", {})
    sd20 = sd.get("v20_text", {})
    sd_pct = sd.get("delta", {}).get("total_tokens_pct", 0.0)
    _add_text(sl, MARGIN_X, Inches(5.78), CONTENT_W, Inches(0.75),
              f"迭代闭环：V2.0 对 read_file 也做 6K 压缩导致 5/6（v2_03 耗尽预算，{sd20.get('read_artifact_calls',8)} 次冗余 read_artifact）。"
              f"V2.1 将分页读取上限提至 18K 后：{v2d.get('regression_pass_count',6)}/{v2d.get('tasks_total',6)}（较 V2.0 {sd_pct:+.1f}% tok，冗余 read_artifact 清零），"
              f"较 V1（{v1d.get('total_tokens',0):,} tok）省 {((v2d.get('total_tokens',0)-v1d.get('total_tokens',0))/max(v1d.get('total_tokens',1),1)*100):+.1f}%，并行省 {v2d.get('parallel_saved_ms',0)/1000:.2f}s。",
              font=FONT_BODY, size=11.8, color=BODY, line_spacing=1.46)
    _add_footnote(sl, "数据来源：benchmarks/results/v2_eval/summary.json 与 v20_vs_v21_delta.json（6 题含 40KB 日志、6 模块并发、缩进陷阱、1133 行查询引擎与 RAG 蒸馏题）。")
    reg_note(sl, "09", "V2.0→V2.1 压力套件前后对比", "25 秒", "重点讲清数据驱动的根因优化",
             "第二组最能体现工程迭代能力：V2.0 初跑压力题时只有 5/6，比 V1 还多耗了 Token。我们查 trace 发现，6K 的 L1 压缩误伤了已经分页的 read_file，引发反复 read_artifact 往返。V2.1 改为按工具差异化限流后，v2_03 直接从失败变通过，全套件 6/6，总 Token 较 V2.0 降了 29.1%，较 V1 也省了 12.9%。")

    # ── P10 Real-World OSS vs mini-SWE-agent-style ────────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "09 · 对照实验三（外部基线）", "8 类真实开源缺陷同条件对决：TraceCode V2.1 8/8 vs mini-SWE-agent 风格 6/8", "10")
    if "realworld" in charts:
        sl.shapes.add_picture(str(charts["realworld"]), MARGIN_X + Inches(0.25), Inches(1.88), width=Inches(11.35))
    sr = v2.get("suites", {}).get("realworld", {}).get("by_mode", {})
    msd = sr.get("miniswe", {})
    tcd = sr.get("text", {})
    rd_pct = delta.get("suites", {}).get("realworld", {}).get("delta", {}).get("total_tokens_pct", 0.0)
    _add_text(sl, MARGIN_X, Inches(5.78), CONTENT_W, Inches(0.75),
              f"同模型（{v2.get('model','gpt-6.3-astra')}）、同容器、同预算：mini-SWE-agent-style（单 bash，不含压缩/Hook）通过 {msd.get('regression_pass_count',0)}/{msd.get('tasks_total',8)}，均 {msd.get('avg_steps',0):.2f} 步、{msd.get('avg_tokens',0)/1000:.1f}k tok（¥{msd.get('total_cost_cny',0):.2f}）；\n"
              f"TraceCode V2.1 通过 {tcd.get('regression_pass_count',0)}/{tcd.get('tasks_total',8)}，均 {tcd.get('avg_steps',0):.2f} 步、{tcd.get('avg_tokens',0)/1000:.1f}k tok（¥{tcd.get('total_cost_cny',0):.2f}，较 V2.0 {rd_pct:+.1f}%），并行省 {tcd.get('parallel_saved_ms',0)/1000:.2f}s。",
              font=FONT_BODY, size=11.8, color=BODY, line_spacing=1.46)
    _add_footnote(sl, "口径说明：8 题全量估算成本 ¥11.45（含 v2_stress 共 28 次运行）。Stop Hook 已通过单测验证，rw_01 最终通过轨迹未触发 Hook，故不夸大其因果归因。")
    reg_note(sl, "10", "TraceCode V2.1 vs mini-SWE-agent-style", "25 秒", "凸显实测优势与学术诚实",
             "第三组我们复现了极简的 mini-SWE-agent 风格单 bash 基线，在相同断网 Docker 和预算下跑了 8 类真实开源缺陷。TraceCode V2.1 拿到 8/8，较 V2.0 省了 23.9% Token，并发省下 47.4 秒。我们也如实披露：两条单 bash 失败是模型提前无工具停止，且 Stop Hook 仅做了单测验证，不作过度因果归因。")

    # ── P11 OpenHarmony RAG Real-Project Demo ─────────────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "10 · 真实项目实战", "直接操刀自己的 OpenHarmony RAG 仓库，完成改动、验测与字节级回滚", "11")
    oh_img = SCREENSHOT_DIR / "workbench.png"
    if oh_img.is_file():
        sl.shapes.add_picture(str(oh_img), MARGIN_X, Inches(1.88), width=Inches(7.25))
    else:
        _add_rect(sl, MARGIN_X, Inches(1.92), Inches(7.75), Inches(4.35), SURFACE, RULE)
        _add_text(sl, MARGIN_X, Inches(3.8), Inches(7.75), Inches(0.5), "（Workbench 实时三栏工作台截图占位）", align=PP_ALIGN.CENTER, color=MUTED)
    rx2 = Inches(8.82)
    _add_text(sl, rx2, Inches(1.92), Inches(3.75), Inches(0.45), "真实闭环实测账单", font=FONT_TITLE, size=17, color=INK, bold=True)
    oh_rows = [
        ("目标仓库", "harmony-doc-qa 一次性副本\n（E:\\resume 原件零触碰）"),
        ("改造任务", "加权 RRF + 确定性 tie-break\n+ TTLCache.evictions 指标"),
        ("验证结果", f"tests/test_rag.py: {'PASS' if oh.get('visible_pass') else 'FAIL'}\n新契约测试: {'PASS' if oh.get('contract_pass') else 'FAIL'}"),
        ("Apply/Rollback", f"预检: {oh.get('preview_applicable')} · SHA-256 精确还原: {oh.get('rollback_byte_exact')}"),
        ("成本与缓存", f"{oh.get('steps',6)} 步 · {oh.get('total_tokens',0):,} tok\n缓存命中 {oh.get('cached_prompt_tokens',0):,} tok · ¥{oh.get('cost_cny',0):.4f}"),
    ]
    for i, (k, v) in enumerate(oh_rows):
        ry = Inches(2.48 + i * 0.78)
        _add_line(sl, rx2, ry, Inches(3.7), RULE, 0.7)
        _add_text(sl, rx2, ry + Inches(0.06), Inches(1.35), Inches(0.5), k, font=FONT_BODY, size=11.0, color=GREEN, bold=True)
        _add_text(sl, rx2 + Inches(1.32), ry + Inches(0.06), Inches(2.42), Inches(0.62), v, font=FONT_BODY, size=10.8, color=BODY, line_spacing=1.3)
    _add_footnote(sl, "安全隔离：导入真实仓库时自动剔除 .env* 与 >5MB 的 qa.db 向量索引，并内置 jieba/numpy/fastapi/pydantic 离线沙箱环境。")
    reg_note(sl, "11", "OpenHarmony RAG 实战闭环", "25 秒", "证明不是玩具项目",
             "最能检验实用性的，是拿它改我自己的真实项目 OpenHarmony RAG。我们在一次性副本里让它同时改 src/hybrid.py 和 src/cache.py，加权 RRF、确定性排序和缓存驱逐计数。6 步完成、花费五毛四，其中超过 2 万 Token 命中了缓存；应用后再一键回滚，SHA-256 与原文件字节级完全一致。")

    # ── P12 Web Console & Tauri 2 Desktop Showcase ────────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "11 · 产品化交付", "一套 React 控制台同时交付离线展示站、实时 Web 与 Tauri 2 桌面客户端", "12")
    shot_a = SCREENSHOT_DIR / "ablation.png"
    shot_r = SCREENSHOT_DIR / "replay.png"
    if shot_r.is_file():
        sl.shapes.add_picture(str(shot_r), MARGIN_X, Inches(1.88), width=Inches(5.45))
    if shot_a.is_file():
        sl.shapes.add_picture(str(shot_a), Inches(6.95), Inches(1.88), width=Inches(5.45))
    _add_text(sl, MARGIN_X, Inches(5.52), Inches(5.45), Inches(0.95),
              "白盒轨迹回放（ReplayTab）\n逐步骤展示思考、工具入参/输出、LLM/工具/审批耗时条、并发节省与压缩事件。", font=FONT_BODY, size=11.3, color=BODY, line_spacing=1.45)
    _add_text(sl, Inches(6.95), Inches(5.52), Inches(5.45), Inches(0.95),
              "消融实验大盘 + 桌面封装\nvite-plugin-singlefile 打包单文件离线 HTML；Tauri 2 内置 PyInstaller Sidecar，启动即拉起控制面并支持原生选目录。", font=FONT_BODY, size=11.3, color=BODY, line_spacing=1.45)
    _add_footnote(sl, "安全性：前端 0 外部 CDN/JS/CSS 依赖、0 dangerouslySetInnerHTML；切换 Tab 不中断活跃 SSE 与 HITL 审批状态。")
    reg_note(sl, "12", "展示站与 Tauri 2 桌面端", "15 秒", "衔接工程质量保障",
             "产品交付上，同一套 React 19 前端既能打包成双击即开的零依赖单文件离线网站，也能接上 FastAPI 实时控制面，还被我们用 Tauri 2 加 PyInstaller Sidecar 封装成了原生的 Windows 桌面应用。")

    # ── P13 Quality & Adversarial Audits ──────────────────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "12 · 工程纪律", "4 轮独立对抗性审计与自动化回归测试，让每一行数据与结论都经得起追问", "13")
    audits = [
        ("Audit #1 · Slice 1", "18 项问题全部清零", "修复 Git 退出码静默失真、CRLF/二进制补丁回放、Token 超限先于工具判定、Responses API 顺序与 Diff 伪造。"),
        ("Audit #2 · Slice 2", "72 份 JSON 零差异", "逐项核对 36 次真实实验数据零偏差、零密钥泄漏；修正 task_04 失败归因与 AST 输入增量口径。"),
        ("Audit #3 · Slice 3", "4 HIGH 全修 + 原子流", "绑定 approval_id 杜绝重放串单、锁定服务端沙箱后端、原子化 stream_end 与容错种子加载。"),
        ("Audit #4 · v2.1 终审", "H1–H7 全修 + 56/56 指纹", "复算 28 组数据零误差；修复恢复提权、MCP 策略、路径/回滚冲突、.env* 排除、target_root 绑定、取消竞态与 Tauri 路由。"),
    ]
    for i, (ph, verd, desc) in enumerate(audits):
        ay = Inches(2.02 + i * 1.12)
        _add_line(sl, MARGIN_X, ay, CONTENT_W, RULE, 0.7)
        _add_text(sl, MARGIN_X, ay + Inches(0.16), Inches(2.3), Inches(0.45), ph, font=FONT_NUM, size=14, color=GREEN, bold=True)
        _add_text(sl, Inches(3.25), ay + Inches(0.15), Inches(2.85), Inches(0.45), verd, font=FONT_TITLE, size=15, color=INK, bold=True)
        _add_text(sl, Inches(6.22), ay + Inches(0.14), Inches(6.35), Inches(0.75), desc, font=FONT_BODY, size=11.8, color=BODY, line_spacing=1.42)
    _add_footnote(sl, "方法论：所有实验数字来自真实 JSON/CSV 产物，绝不估算或虚构；每次重大迭代都经独立 Codex CLI 只读审查后再合入。")
    reg_note(sl, "13", "四轮独立审计与质量保证", "15 秒", "进入收尾",
             "为了避免 AI 写完代码自己夸自己，我们在每个里程碑都引入了独立的 Codex CLI 对抗性审查，累计修复了大量边界漏洞，并且用自动化脚本对交付目录做了零密钥泄漏扫描。")

    # ── P14 Closing / Summary ─────────────────────────────────
    sl = prs.slides.add_slide(blank)
    _set_bg(sl, BG)
    _add_rect(sl, Inches(0), Inches(0), Inches(0.24), SLIDE_H, GREEN)
    _add_text(sl, Inches(0.95), Inches(1.45), Inches(10), Inches(0.35), "13 · 总结与展望", font=FONT_BODY, size=12, color=GREEN, bold=True)
    _add_text(sl, Inches(0.95), Inches(2.0), Inches(11.4), Inches(1.2), "把 Agent 从「黑盒脚本」做成\n可观测、可拦截、可验证的工程系统", font=FONT_TITLE, size=34, color=INK, bold=True, line_spacing=1.28)
    _add_line(sl, Inches(0.95), Inches(3.85), Inches(11.0), RULE, 0.9)
    points = [
        ("核心收获", "贯通 AI 应用（循环/压缩/MCP）、操作系统（Docker 隔离）、数据库（MySQL 死锁与事务）、计网（SSE 续传）与桌面端（Tauri 2）。"),
        ("诚实边界", "当前沙箱面向可信 Python 仓库；真实多语言大仓库与公网 SWE-bench Lite 500 题全集仍需进一步工程扩展。"),
        ("下一步规划", "接入 Firecracker 微虚机强隔离、多 Worker 分布式任务调度、Playwright 前端自动验测闭环与公开 PR 修复实践。"),
    ]
    for i, (k, v) in enumerate(points):
        py = Inches(4.15 + i * 0.72)
        _add_text(sl, Inches(0.95), py, Inches(1.65), Inches(0.45), k, font=FONT_TITLE, size=14.5, color=GREEN, bold=True)
        _add_text(sl, Inches(2.65), py, Inches(9.3), Inches(0.55), v, font=FONT_BODY, size=13.0, color=BODY, line_spacing=1.35)
    _add_text(sl, Inches(0.95), Inches(6.55), Inches(10), Inches(0.4), "感谢各位老师聆听！欢迎现场提问与交流  ·  附录 14.1 / 14.2 备查", font=FONT_BODY, size=11.5, color=MUTED)
    reg_note(sl, "14", "总结与展望", "15 秒", "自然致谢",
             "总结一下，TraceCode v2.0 最大的价值在于把分散的 AI、后端、数据库、操作系统和前端工程知识串成了一条可实测的闭环。后续我会继续往微虚机强隔离和更大规模公开基准推进。感谢各位老师，欢迎提问！")

    # ── P14.1 Appendix: Failure Attribution & Eval Hygiene ────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "14.1 · 延伸备查", "结构化失败归因与指纹缓存，避免「把环境故障算成模型能力差」", "14.1")
    cats = [
        ("passed", "三项全通", "Stage A 零篡改 + 可见测试全过 + 隐藏测试全过。", GREEN),
        ("cheat_fail", "作弊拦截", "触碰测试/配置/启动钩子文件，立刻剥离并记失败。", RED),
        ("edit_fail", "编辑失败", "未读先改、哈希过期、补丁冲突或多次替换失败。", RED),
        ("tool_fail", "循环熔断", "触发连续 3 次同参/同批或 A→B→A→B 乒乓死循环。", RED),
        ("budget_fail", "预算触顶", "超过 max_steps / max_tokens 或上下文预算硬上限。", RED),
        ("env_fail", "环境异常", "超时、Docker 故障、Diff 采集异常等非模型原因。", INK),
    ]
    for idx, (code, label, desc, col) in enumerate(cats):
        r = idx // 2
        c = idx % 2
        cx = MARGIN_X + Inches(c * 6.08)
        cy = Inches(2.05 + r * 1.15)
        _add_line(sl, cx, cy, Inches(5.6), col, 1.4)
        _add_text(sl, cx, cy + Inches(0.12), Inches(1.8), Inches(0.38), code, font=FONT_NUM, size=13.5, color=col, bold=True)
        _add_text(sl, cx + Inches(1.85), cy + Inches(0.12), Inches(1.5), Inches(0.38), label, font=FONT_TITLE, size=14, color=INK, bold=True)
        _add_text(sl, cx, cy + Inches(0.55), Inches(5.6), Inches(0.42), desc, font=FONT_BODY, size=11.8, color=BODY)
    _add_text(sl, MARGIN_X, Inches(5.68), CONTENT_W, Inches(0.75),
              "指纹缓存机制（compute_config_fingerprint）：缓存键包含模型名、运行模式、步数/Token/字符预算、Prompt 哈希及目标仓库全部源码哈希——任意一处改动自动失效重跑，彻底修复旧版缓存串味隐患。",
              font=FONT_BODY, size=12.4, color=INK, line_spacing=1.45)
    reg_note(sl, "14.1", "延伸页：失败归因与指纹缓存", "备用页", "评委追问评测严谨性时展开",
             "备查页说明了评测器的 6 类结构化失败归因以及指纹缓存键设计，保证环境故障和模型失败严格区分，代码或 Prompt 一变缓存立即失效。")

    # ── P14.2 Appendix: Q&A Cheat Sheet ───────────────────────
    sl = prs.slides.add_slide(blank)
    _add_header(sl, "14.2 · 延伸备查", "高频技术追问速查：为什么不用框架、为何弃用纯 mtime、如何防并发串单", "14.2")
    qas = [
        ("为什么不直接用 LangGraph / LangChain？", "核心循环不到 600 行纯 Python，自研才能完全掌控 L1–L4 压缩配对、并发读屏障、Hooks 裁决与精准成本拆账；学会底层取舍后再用框架才不沦为黑盒调包。"),
        ("为什么脏写校验用 SHA-256 而不是 mtime？", "Windows 与 WSL2 跨文件系统、杀软或同步盘会无故修改 mtime 造成误报；SHA-256 内容哈希在任意文件系统下都零误报且开销极低。"),
        ("Redis Streams 与内存队列的核心差别是什么？", "内存队列服务重启或切 Worker 即丢事件；Redis Streams 持久化事件并配合 Last-Event-ID 的 XRANGE 回放实现断线无损续传，HITL 用 SET NX EX 保证多 Worker 下仅审批一次。"),
        ("为什么不在 Docker 容器内直接跑 MCP Server？", "代码执行容器开了 --network=none，不应放入任何凭证或网络权限。MCP 跑在宿主受控控制面，代码沙箱与外部能力权限彻底物理分离。"),
    ]
    for i, (q, a) in enumerate(qas):
        qy = Inches(1.98 + i * 1.13)
        _add_line(sl, MARGIN_X, qy, CONTENT_W, RULE, 0.7)
        _add_text(sl, MARGIN_X, qy + Inches(0.12), CONTENT_W, Inches(0.32), f"Q{i+1}. {q}", font=FONT_TITLE, size=14.2, color=GREEN, bold=True)
        _add_text(sl, MARGIN_X, qy + Inches(0.47), CONTENT_W, Inches(0.55), a, font=FONT_BODY, size=11.8, color=BODY, line_spacing=1.38)
    reg_note(sl, "14.2", "延伸页：高频技术追问速查", "备用页", "答辩 Q&A 参考",
             "这一页整理了四个评委和面试官最常问的底层设计取舍，可以直接展开回答。")

    out_pptx = OUT_DIR / "TraceCode_答辩PPT.pptx"
    prs.save(str(out_pptx))
    out_pdf = OUT_DIR / "答辩演说稿.pdf"
    _build_pdf_script(script_items, out_pdf)

    # Save script JSON for TTS video generation
    (OUT_DIR / "_script.json").write_text(json.dumps(script_items, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"PPTX_OK: {out_pptx} ({out_pptx.stat().st_size:,} bytes, {len(prs.slides)} slides)")
    print(f"PDF_OK:  {out_pdf} ({out_pdf.stat().st_size:,} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

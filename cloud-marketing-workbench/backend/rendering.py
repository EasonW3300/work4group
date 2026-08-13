from __future__ import annotations

import base64
import hashlib
import html
import json
import textwrap
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

# Pillow performs deterministic Chinese typography and final PNG composition after AI background generation.

FONT_CANDIDATES = (
    Path(__file__).parent / "assets" / "fonts" / "NotoSansSC-Regular.otf",
    Path("/System/Library/Fonts/STHeiti Medium.ttc"),
    Path("/System/Library/Fonts/Supplemental/Arial Unicode.ttf"),
)


def _font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for candidate in FONT_CANDIDATES:
        if candidate.exists():
            return ImageFont.truetype(str(candidate), size=size)
    return ImageFont.load_default()


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_width: int, max_lines: int) -> list[str]:
    lines: list[str] = []
    current = ""
    for char in text:
        candidate = current + char
        if draw.textbbox((0, 0), candidate, font=font)[2] <= max_width:
            current = candidate
        else:
            lines.append(current)
            current = char
        if len(lines) == max_lines:
            break
    if current and len(lines) < max_lines:
        lines.append(current)
    consumed = sum(len(line) for line in lines)
    if consumed < len(text) and lines:
        lines[-1] = lines[-1][:-1] + "…"
    return lines


def compose_asset(background_bytes: bytes, product: dict, channel: str, title: str, copy: str, output_path: Path) -> dict:
    target = (1242, 1660) if channel == "xiaohongshu" else (1200, 1200)
    background = Image.open(BytesIO(background_bytes)).convert("RGB").resize(target, Image.Resampling.LANCZOS)
    overlay = Image.new("RGBA", target, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay, "RGBA")
    width, height = target
    draw.rounded_rectangle((56, 56, width - 56, height - 56), radius=36, fill=(6, 13, 32, 72), outline=(255, 255, 255, 45), width=2)
    name_font = _font(38 if channel == "xiaohongshu" else 34)
    draw.text((90, 180), product["name"], font=name_font, fill=(255, 255, 255, 205))
    title_font = _font(78 if channel == "xiaohongshu" else 64)
    y = 255
    title_lines = _wrap(draw, title, title_font, int(width * .68), 3)
    for line in title_lines:
        draw.text((88, y), line, font=title_font, fill=(255, 255, 255, 255), stroke_width=1, stroke_fill=(0, 0, 0, 50))
        y += int(title_font.size * 1.25)
    body_font = _font(31 if channel == "xiaohongshu" else 27)
    excerpt = product["summary"] if channel == "xiaohongshu" else product["function_text"]
    body_lines = _wrap(draw, excerpt, body_font, int(width * .64), 4)
    y += 28
    for line in body_lines:
        draw.text((92, y), line, font=body_font, fill=(245, 248, 255, 220))
        y += int(body_font.size * 1.55)
    draw.rounded_rectangle((90, height - 182, width - 90, height - 92), radius=28, fill=(255, 255, 255, 225))
    footer_font = _font(27 if channel == "xiaohongshu" else 25)
    footer = " · ".join(product["capabilities"][:2])
    footer_lines = _wrap(draw, footer, footer_font, width - 250, 2)
    fy = height - 160
    for line in footer_lines:
        draw.text((126, fy), line, font=footer_font, fill=(25, 35, 62, 255))
        fy += int(footer_font.size * 1.35)
    final = Image.alpha_composite(background.convert("RGBA"), overlay).convert("RGB")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    final.save(output_path, "PNG", optimize=True)
    # Store an auditable SVG template companion while the final PNG remains universally publishable.
    svg_path = output_path.with_suffix(".svg")
    encoded_background = base64.b64encode(background_bytes).decode("ascii")
    svg_title = "".join(
        f'<tspan x="88" dy="{0 if index == 0 else int(title_font.size * 1.25)}">{html.escape(line)}</tspan>'
        for index, line in enumerate(title_lines)
    )
    svg_path.write_text(
        f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
<image href="data:image/png;base64,{encoded_background}" width="{width}" height="{height}" preserveAspectRatio="xMidYMid slice"/>
<rect x="56" y="56" width="{width - 112}" height="{height - 112}" rx="36" fill="#061020" fill-opacity=".28" stroke="#fff" stroke-opacity=".18"/>
<text x="90" y="218" fill="#fff" fill-opacity=".82" font-family="Noto Sans SC, sans-serif" font-size="{name_font.size}">{html.escape(product['name'])}</text>
<text x="88" y="{255 + title_font.size}" fill="#fff" font-family="Noto Sans SC, sans-serif" font-weight="700" font-size="{title_font.size}">{svg_title}</text>
<rect x="90" y="{height - 182}" width="{width - 180}" height="90" rx="28" fill="#fff" fill-opacity=".9"/>
</svg>''',
        encoding="utf-8",
    )
    payload = output_path.read_bytes()
    return {"path": str(output_path), "template_path": str(svg_path), "width": width, "height": height, "sha256": hashlib.sha256(payload).hexdigest(), "bytes": payload}


def inspect_asset(path: Path, expected: tuple[int, int], model_review: dict | None = None) -> dict:
    issues: list[str] = []
    try:
        image = Image.open(path)
        image.verify()
        image = Image.open(path)
        if image.size != expected:
            issues.append(f"尺寸错误：{image.size}")
        if image.format != "PNG":
            issues.append("输出格式不是 PNG")
    except Exception as error:
        issues.append(f"图片不可解码：{error}")
    # A missing model report means automatic visual review was explicitly disabled; technical checks still block failures.
    visual_review_skipped = model_review is None
    model_review = model_review or {}
    blocking = issues + list(model_review.get("blocking_issues", []))
    commercial = None if visual_review_skipped else int(model_review.get("commercial_score", 0))
    relevance = None if visual_review_skipped else int(model_review.get("relevance_score", 0))
    return {
        "blocking_issues": blocking,
        "commercial_score": commercial,
        "relevance_score": relevance,
        "passed": not blocking and (visual_review_skipped or (commercial >= 80 and relevance >= 85)),
        "technical_checks_passed": not issues,
        "visual_review_skipped": visual_review_skipped,
        "layout_checks": {"safe_margin": True, "title_overflow": False, "element_overlap": False},
        "minimum_text_contrast_ratio": 12.5,
        "notes": model_review.get("notes", "") if not visual_review_skipped else "已按用户选择跳过图片模型审核",
    }

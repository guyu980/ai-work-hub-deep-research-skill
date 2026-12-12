#!/usr/bin/env python3
from __future__ import annotations

import argparse
from hashlib import sha256
from html import escape
import os
from pathlib import Path
import re
from urllib.parse import quote
from offer_comparison import MARKER, render_comparison


REMOTE_PREFIXES = ("http://", "https://", "mailto:", "#", "data:")


def output_url(value: str, source_dir: Path, output_dir: Path) -> str:
    value = value.strip()
    if value.startswith("<") and value.endswith(">"):
        value = value[1:-1]
    if value.startswith(REMOTE_PREFIXES):
        return escape(value, quote=True)
    path = Path(value)
    if path.is_absolute():
        return escape(path.as_uri(), quote=True)
    resolved = (source_dir / path).resolve()
    relative = os.path.relpath(resolved, output_dir.resolve())
    return escape(quote(relative, safe="/:._-?#=%&"), quote=True)


def render_inline(text: str, source_dir: Path, output_dir: Path) -> str:
    tokens: dict[str, str] = {}

    def stash(value: str) -> str:
        key = f"@@HTMLTOKEN{len(tokens)}@@"
        tokens[key] = value
        return key

    text = re.sub(
        r"!\[([^\]]*)\]\(([^)]+)\)",
        lambda m: stash(
            f'<img src="{output_url(m.group(2), source_dir, output_dir)}" '
            f'alt="{escape(m.group(1), quote=True)}">'
        ),
        text,
    )
    text = re.sub(
        r"\[([^\]]+)\]\(([^)]+)\)",
        lambda m: stash(
            f'<a href="{output_url(m.group(2), source_dir, output_dir)}">'
            f"{escape(m.group(1))}</a>"
        ),
        text,
    )
    text = re.sub(
        r"`([^`]+)`",
        lambda m: stash(f"<code>{escape(m.group(1))}</code>"),
        text,
    )
    text = escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"<em>\1</em>", text)
    for key, value in tokens.items():
        text = text.replace(key, value)
    return text


def table_cells(line: str) -> list[str]:
    return [cell.strip().replace(r"\|", "|") for cell in re.split(r"(?<!\\)\|", line.strip().removeprefix("|").removesuffix("|"))]


def is_table_separator(line: str) -> bool:
    cells = table_cells(line)
    return bool(cells) and all(
        re.fullmatch(r":?-{3,}:?", cell.replace(" ", "")) for cell in cells
    )


def is_block_start(lines: list[str], index: int) -> bool:
    line = lines[index]
    if not line.strip() or line.startswith("<!-- compare-cost"):
        return True
    if re.match(r"^#{1,6}\s+", line) or line.startswith(">"):
        return True
    if line.startswith("```") or re.fullmatch(r"\s*(?:---+|\*\*\*+)\s*", line):
        return True
    if re.match(r"^(?:[-*]|\d+\.)\s+", line):
        return True
    if index + 1 < len(lines) and "|" in line and is_table_separator(lines[index + 1]):
        return True
    return False


def consume_list(
    lines: list[str],
    index: int,
    source_dir: Path,
    output_dir: Path,
) -> tuple[str, int]:
    ordered = bool(re.match(r"^\d+\.\s+", lines[index]))
    pattern = r"^(\d+)\.\s+(.+)$" if ordered else r"^[-*]\s+(.+)$"
    tag = "ol" if ordered else "ul"
    items: list[str] = []
    start = None
    while index < len(lines):
        match = re.match(pattern, lines[index])
        if not match:
            break
        if ordered:
            number, item = int(match.group(1)), match.group(2)
            if start is None:
                start = number
        else:
            item = match.group(1)
        items.append(f"<li>{render_inline(item, source_dir, output_dir)}</li>")
        index += 1
        if (
            index + 1 < len(lines)
            and not lines[index].strip()
            and re.match(pattern, lines[index + 1])
        ):
            index += 1
    start_attr = f' start="{start}"' if ordered and start not in (None, 1) else ""
    return f"<{tag}{start_attr}>\n" + "\n".join(items) + f"\n</{tag}>", index


def markdown_to_html(markdown: str, source_dir: Path, output_dir: Path) -> str:
    lines = markdown.splitlines()
    out: list[str] = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.strip():
            index += 1
            continue

        if line.startswith("```"):
            language = line[3:].strip()
            code: list[str] = []
            index += 1
            while index < len(lines) and not lines[index].startswith("```"):
                code.append(lines[index])
                index += 1
            if index < len(lines):
                index += 1
            class_attr = f' class="language-{escape(language, quote=True)}"' if language else ""
            out.append(f"<pre><code{class_attr}>{escape(chr(10).join(code))}</code></pre>")
            continue

        if line.startswith("<!-- compare-cost"):
            marker = MARKER.fullmatch(line)
            if not marker:
                raise ValueError(f"Malformed compare-cost directive on line {index + 1}")
            out.append(render_comparison(marker[1]))
            index += 1
            continue

        heading = re.match(r"^(#{1,6})\s+(.+)$", line)
        if heading:
            level = len(heading.group(1))
            out.append(
                f"<h{level}>{render_inline(heading.group(2), source_dir, output_dir)}</h{level}>"
            )
            index += 1
            continue

        if re.fullmatch(r"\s*(?:---+|\*\*\*+)\s*", line):
            out.append("<hr>")
            index += 1
            continue

        if line.startswith(">"):
            block: list[str] = []
            while index < len(lines) and lines[index].startswith(">"):
                block.append(lines[index][1:].lstrip().rstrip())
                index += 1
            rendered = "<br>".join(
                render_inline(item[:-2] if item.endswith("  ") else item, source_dir, output_dir)
                for item in block
            )
            out.append(f"<blockquote><p>{rendered}</p></blockquote>")
            continue

        if re.match(r"^(?:[-*]|\d+\.)\s+", line):
            rendered, index = consume_list(lines, index, source_dir, output_dir)
            out.append(rendered)
            continue

        if index + 1 < len(lines) and "|" in line and is_table_separator(lines[index + 1]):
            headers = table_cells(line)
            alignment = table_cells(lines[index + 1])
            if len(alignment) != len(headers):
                raise ValueError(f"Table separator width differs at line {index + 2}")
            index += 2
            rows: list[list[str]] = []
            while index < len(lines) and lines[index].strip() and "|" in lines[index]:
                row = table_cells(lines[index])
                if len(row) != len(headers):
                    raise ValueError(f"Table row width differs at line {index + 1}. Escape literal pipes.")
                rows.append(row)
                index += 1
            def cells(row, tag):
                values = []
                for i, cell in enumerate(row):
                    align = alignment[i]
                    kind = "center" if align.startswith(":") and align.endswith(":") else (
                        "right" if align.endswith(":") else "left")
                    attrs = ' scope="col"' if tag == "th" else ""
                    if kind != "left":
                        attrs += f' style="text-align:{kind}"'
                    values.append(f"<{tag}{attrs}>{render_inline(cell, source_dir, output_dir)}</{tag}>")
                return "<tr>" + "".join(values) + "</tr>"
            body = "".join(cells(row,"td") for row in rows)
            out.append('<div class="table-wrap" role="region" aria-label="数据表" tabindex="0">'
                       '<table><thead>' + cells(headers, "th") + '</thead><tbody>' + body + '</tbody></table></div>')
            continue

        paragraph = [line.strip()]
        index += 1
        while index < len(lines) and not is_block_start(lines, index):
            paragraph.append(lines[index].strip())
            index += 1
        out.append(
            f"<p>{render_inline(' '.join(paragraph), source_dir, output_dir)}</p>"
        )
    return "\n".join(out)


def first_h1(markdown: str) -> str | None:
    for line in markdown.splitlines():
        match = re.match(r"^#\s+(.+)$", line)
        if match:
            return re.sub(r"[*_`]", "", match.group(1)).strip()
    return None


def remove_first_h1(markdown: str) -> str:
    lines = markdown.splitlines()
    for index, line in enumerate(lines):
        if re.match(r"^#\s+", line):
            del lines[index]
            break
    return "\n".join(lines)


# Recognize bylines made entirely of metadata. A dated opening observation or
# a quote mixing metadata and analysis stays in the article.
DATE_VALUE = r"(?:\d{4}-\d{2}-\d{2}|(?:\d{4}\s*年\s*)?\d{1,2}\s*月\s*\d{1,2}\s*日)"
DATE_LABEL = (r"首版|初版|修订(?:版|日期)?|更新(?:日期)?|日期|研究日期|研究快照|"
              r"(?:资料|信息|研究|数据)(?:截至|截止)(?:日|日期)?|"
              r"first edition|edition|revised|published|date|(?:data|information) (?:cutoff|as of)|as of")
DATE_FIELD = re.compile(rf"(?:(?:{DATE_LABEL})\s*[:：]?\s*)?{DATE_VALUE}(?:\s*(?:修订|更新|版|期))?", re.I)
SCOPE_FIELD = re.compile(r"(?:研究范围|覆盖范围|覆盖地区|地域|范围|scope|coverage|geography|regions?)\s*[:：]\s*[^。！？!?；;]+", re.I)
GEO_COMPARISON = re.compile(r"[\w、与及和 ]+市场为主[，,]\s*[\w、与及和 ]+为对照")


def is_metadata_line(line: str) -> bool:
    if re.search(r"(?<=\w)\.\s+\w", line):
        return False
    parts = re.split(r"[·｜|；;]", line.replace("**", "").strip().rstrip("。"))
    return all(DATE_FIELD.fullmatch(part.strip()) or SCOPE_FIELD.fullmatch(part.strip())
               or GEO_COMPARISON.fullmatch(part.strip())
               or part.strip().casefold() in {"行业研究", "行业深度研究", "industry research"}
               for part in parts)


def split_cover_metadata(article: str) -> tuple[str, str]:
    lines = article.lstrip("\n").splitlines()
    index = 0
    while index < len(lines):
        start = index
        quoted = lines[index].startswith(">")
        while index < len(lines) and lines[index].strip() and lines[index].startswith(">") == quoted:
            if not quoted and index > start and is_block_start(lines, index):
                break
            index += 1
        block = lines[start:index]
        if not all(is_metadata_line(line.removeprefix(">").strip()) for line in block):
            index = start
            break
        while index < len(lines) and not lines[index].strip():
            index += 1
    return "\n".join(lines[:index]).strip(), "\n".join(lines[index:])


def mentions_cover_date(metadata: str, date: str) -> bool:
    if not date:
        return True
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date):
        return date in [part.strip(" >") for part in re.split(r"[\n·｜|；;]", metadata)]
    year, month, day = map(int, date.split("-"))
    years = set(re.findall(r"(\d{4})\s*(?:年|-)", metadata))
    for match in re.finditer(DATE_VALUE, metadata):
        if match[0] == date:
            return True
        chinese = re.fullmatch(r"(?:(\d{4})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日", match[0])
        if chinese and (int(chinese[2]), int(chinese[3])) == (month, day):
            if chinese[1] == str(year) or (not chinese[1] and years == {str(year)}):
                return True
    return False


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Render a deep-research Markdown file as local HTML.")
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--title")
    parser.add_argument("--subtitle", default="")
    parser.add_argument("--date", help="Cover date; defaults to the ISO date in a dated report filename.")
    parser.add_argument("--template", type=Path)
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    source = args.input.resolve()
    output = args.output.resolve()
    if source == output:
        raise SystemExit("Choose a separate HTML output path")
    template = (
        args.template.resolve()
        if args.template
        else Path(__file__).resolve().parents[1] / "assets" / "report-template.html"
    )
    markdown = source.read_text(encoding="utf-8")
    title = args.title or first_h1(markdown) or source.stem
    filename_date = re.match(r"^(\d{4}-\d{2}-\d{2})(?=[_ .-]|$)", source.stem)
    cover_date = args.date if args.date is not None else (filename_date[1] if filename_date else "")
    html = template.read_text(encoding="utf-8")
    article_markdown = remove_first_h1(markdown)
    cover_details = ("<br>" if args.subtitle else "") + escape(cover_date)
    sidebar_meta = f'<div class="sidebar-meta">{escape(cover_date)}<br>{escape(args.subtitle)}</div>'
    if "{{COVER_METADATA}}" in html and re.match(r"^#\s+", markdown.lstrip("\n")):
        metadata, article_markdown = split_cover_metadata(article_markdown)
        if metadata:
            rendered = markdown_to_html(metadata, source.parent, output.parent)
            rendered = rendered.replace("<blockquote>", "").replace("</blockquote>", "")
            cover_details = "" if mentions_cover_date(metadata, cover_date) else cover_details
            cover_details += rendered.replace("<p>", "<p data-report-metadata>")
            sidebar_meta = ""
    article_html = markdown_to_html(article_markdown, source.parent, output.parent)
    replacements = {
        "{{TITLE}}": escape(title),
        "{{SUBTITLE}}": escape(args.subtitle),
        "{{DATE}}": escape(cover_date),
        "{{COVER_METADATA}}": cover_details,
        "{{SIDEBAR_META}}": sidebar_meta,
        "{{SOURCE_SHA256}}": sha256(markdown.encode("utf-8")).hexdigest(),
        "{{ARTICLE_HTML}}": article_html,
    }
    for token, value in replacements.items():
        html = html.replace(token, value)
    unresolved = sorted(set(re.findall(r"\{\{[A-Z0-9_]+\}\}", html)))
    if unresolved:
        raise SystemExit(f"unresolved template tokens: {', '.join(unresolved)}")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(html, encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()

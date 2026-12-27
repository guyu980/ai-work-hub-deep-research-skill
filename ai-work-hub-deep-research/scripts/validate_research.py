#!/usr/bin/env python3
from __future__ import annotations

import argparse
import csv
import json
import math
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path
import re
from urllib.parse import unquote, urlparse


EVIDENCE_COLUMNS = {
    "claim_id", "claim", "category", "status", "evidence_grade", "source_type",
    "source_title", "source_url", "publish_date", "accessed_date", "geography",
    "definition_or_metric", "source_value", "report_use", "conflict_or_caveat",
}
MARKET_COLUMNS = {
    "scenario", "geography", "segment", "year", "currency", "addressable_units",
    "paid_penetration", "hardware_bom", "software_service_ratio", "fx_to_cny",
    "units_source", "penetration_source", "price_source",
}
COVERAGE = {
    "technical foundations": ("技术原理", "技术基础", "底层技术", "系统边界", "信号链", "technical foundation", "system boundary", "mechanism"),
    "technology routes": ("技术路线", "路线对比", "technology route"),
    "technology trends": ("技术发展趋势", "技术趋势", "发展趋势", "technology trend", "development trend"),
    "competition": ("竞争格局", "竞争地图", "competitive landscape"),
    "market sizing": ("市场规模", "market sizing", "market size"),
    "investment judgment": ("投资判断", "投资机会", "当前判断", "研究结论", "核心判断", "investment judgment", "investment view"),
    "sources": ("主要来源", "资料来源", "资料与证据", "证据说明", "sources", "evidence notes"),
}
OPTIONAL_MODULES = {
    "technical": "technical foundations", "routes": "technology routes",
    "trends": "technology trends", "competition": "competition", "market": "market sizing",
}


class ReportHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.heading_level: int | None = None
        self.heading_buffer: list[str] = []
        self.headings: list[tuple[int, str]] = []
        self.in_ol = False
        self.current_ol_items = 0
        self.ordered_list_counts: list[int] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self.heading_level = int(tag[1])
            self.heading_buffer = []
        elif tag == "ol":
            self.in_ol = True
            self.current_ol_items = 0
        elif tag == "li" and self.in_ol:
            self.current_ol_items += 1

    def handle_endtag(self, tag: str) -> None:
        if self.heading_level and tag == f"h{self.heading_level}":
            self.headings.append((self.heading_level, "".join(self.heading_buffer).strip()))
            self.heading_level = None
            self.heading_buffer = []
        elif tag == "ol" and self.in_ol:
            self.ordered_list_counts.append(self.current_ol_items)
            self.in_ol = False

    def handle_data(self, data: str) -> None:
        if self.heading_level:
            self.heading_buffer.append(data)


def normalized(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip().lower()


def markdown_headings(markdown: str) -> list[tuple[int, str, int]]:
    result = []
    for line_number, line in enumerate(markdown.splitlines(), 1):
        match = re.match(r"^(#{1,6})\s+(.+?)\s*$", line)
        if match:
            title = re.sub(r"[*_`]", "", match.group(2))
            result.append((len(match.group(1)), title, line_number))
    return result


def markdown_ordered_list_counts(markdown: str) -> list[int]:
    lines = markdown.splitlines()
    result: list[int] = []
    index = 0
    while index < len(lines):
        if not re.match(r"^\d+\.\s+", lines[index]):
            index += 1
            continue
        count = 0
        while index < len(lines):
            if re.match(r"^\d+\.\s+", lines[index]):
                count += 1
                index += 1
                if index + 1 < len(lines) and not lines[index].strip() and re.match(r"^\d+\.\s+", lines[index + 1]):
                    index += 1
                continue
            break
        result.append(count)
    return result


def validate_heading_numbers(headings: list[tuple[int, str, int]], errors: list[str]) -> None:
    """Check declared numbering without imposing numbers on named examples."""
    chapter: str | None = None
    section: str | None = None
    for level, title, line_number in headings:
        if level <= 3:
            match = re.match(r"^(\d+)\.\s+", title) if level == 3 else None
            chapter = match.group(1) if match else None
            section = None
        elif level == 4:
            match = re.match(r"^(\d+)\.(\d+)\.?\s+", title)
            section = None
            if chapter and match and match.group(1) != chapter:
                errors.append(f"line {line_number}: section number does not match chapter {chapter}: {title}")
            elif match:
                section = f"{match.group(1)}.{match.group(2)}"
            elif chapter and re.match(r"^\d+\.(?:\d+\.)?\d*\.?\s+", title):
                errors.append(f"line {line_number}: invalid section number under chapter {chapter}: {title}")
        elif level == 5 and section:
            match = re.match(r"^(\d+)\.(\d+)\.(\d+)\.?\s+", title)
            if match and f"{match.group(1)}.{match.group(2)}" != section:
                errors.append(f"line {line_number}: subsection number does not match section {section}: {title}")
            elif not match and re.match(r"^\d+\.(?:\d+\.){0,2}\d*\s+", title):
                errors.append(f"line {line_number}: invalid subsection number under section {section}: {title}")


def read_headers(path: Path) -> tuple[list[str], list[dict[str, str]]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return list(reader.fieldnames or []), list(reader)


def validate_evidence(path: Path, errors: list[str], warnings: list[str]) -> None:
    headers, rows = read_headers(path)
    missing = sorted(EVIDENCE_COLUMNS - set(headers))
    if missing:
        errors.append(f"evidence ledger missing columns: {', '.join(missing)}")
    if not rows:
        warnings.append("evidence ledger has no data rows")
        return
    allowed_status = {"verified", "source_claim", "report_assumption", "open"}
    for row_number, row in enumerate(rows, 2):
        if row.get("status") and row["status"] not in allowed_status:
            errors.append(f"evidence row {row_number}: unsupported status {row['status']!r}")
        if row.get("status") in {"verified", "source_claim"} and not (row.get("source_url") or row.get("source_title")):
            errors.append(f"evidence row {row_number}: sourced status without source")


def validate_market(path: Path, errors: list[str], warnings: list[str], model_format: str = "generic") -> None:
    headers, rows = read_headers(path)
    missing = sorted(MARKET_COLUMNS - set(headers)) if model_format == "shipment-bom" else []
    if missing:
        errors.append(f"market model missing columns: {', '.join(missing)}")
        return
    if not rows:
        errors.append("market model has no data rows")
        return
    if not headers or any(not key for key in headers) or len(headers) != len(set(headers)):
        errors.append("market model has empty or duplicate column names")
    for row_number, row in enumerate(rows, 2):
        if None in row or any(value is None for value in row.values()):
            errors.append(f"market row {row_number}: row width differs from the header")
            continue
        if "year" in row:
            try:
                int(row["year"])
            except ValueError:
                errors.append(f"market row {row_number}: invalid year {row['year']!r}")
        if model_format != "shipment-bom":
            continue
        for key in ("addressable_units", "paid_penetration", "hardware_bom", "software_service_ratio", "fx_to_cny"):
            try:
                value = float(row[key])
                valid = math.isfinite(value) and value >= 0
                if key == "paid_penetration":
                    valid = valid and value <= 1
                if key == "fx_to_cny":
                    valid = valid and value > 0
                if not valid:
                    raise ValueError
            except ValueError:
                errors.append(f"market row {row_number}: invalid {key} {row[key]!r}")
        for key in ("units_source", "penetration_source", "price_source"):
            if not row[key].strip():
                warnings.append(f"market row {row_number}: empty {key}")
    if model_format == "generic":
        warnings.append("custom model: structure checked; reconcile formulas and material assumptions separately")


class ArticleContent(HTMLParser):
    """Collect the reader's prose blocks and citations independently of page controls."""

    blocks = {"p", "li", "th", "td", "pre", "h1", "h2", "h3", "h4", "h5", "h6"}

    def __init__(self, root_tag: str) -> None:
        super().__init__()
        self.root_tag = root_tag
        self.active = False
        self.skip_until = ""
        self.in_cover = False
        self.in_cover_metadata = False
        self.parts: list[str] = []
        self.text_blocks: list[str] = []
        self.targets: list[tuple[str, str]] = []
        self.comparisons: list[tuple[str, ...]] = []
        self.in_comparison = False
        self.source_digest = ""

    @staticmethod
    def target(value: str) -> str:
        parsed = urlparse(value)
        # A literal Unicode filename and its percent-encoded form open the same local file.
        return value if parsed.scheme or parsed.netloc else parsed._replace(path=unquote(parsed.path)).geturl()

    def finish_block(self) -> None:
        block = " ".join("".join(self.parts).split())
        if block:
            self.text_blocks.append(block)
        self.parts.clear()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "meta" and values.get("name") == "research-source-sha256":
            self.source_digest = values.get("content") or ""
        if tag == self.root_tag:
            self.active = True
        if not self.active or self.skip_until:
            return
        if tag == "header" and "report-cover" in (values.get("class") or "").split():
            self.in_cover = True
        if self.in_cover and not self.in_cover_metadata:
            if tag != "p" or "data-report-metadata" not in values:
                return
            self.in_cover_metadata = True
        if tag in {"nav", "script", "style", "template"}:
            self.skip_until = tag
        elif tag == "figure" and "data-cost" in values:
            self.in_comparison = True
            self.comparisons.append((values["data-cost"] or "",))
        elif tag == "input" and values.get("type") == "range" and self.in_comparison:
            self.comparisons.append(tuple(values.get(k) or "" for k in ("min", "max", "step", "value")))
        elif tag in self.blocks:
            self.finish_block()
        elif tag == "br":
            self.parts.append(" ")
        elif tag == "a" and values.get("href"):
            self.targets.append(("link", self.target(values["href"])))
        elif tag == "img" and values.get("src"):
            self.targets.append(("image", self.target(values["src"])))

    def handle_endtag(self, tag: str) -> None:
        if tag == "figure":
            self.in_comparison = False
        if self.skip_until:
            if tag == self.skip_until:
                self.skip_until = ""
            return
        if self.in_cover and not self.in_cover_metadata:
            if tag == "header":
                self.in_cover = False
            return
        if self.active and (tag in self.blocks or tag == self.root_tag):
            self.finish_block()
        if self.in_cover_metadata and tag == "p":
            self.in_cover_metadata = False
        if tag == self.root_tag:
            self.active = False

    def handle_data(self, data: str) -> None:
        if self.active and not self.skip_until and (not self.in_cover or self.in_cover_metadata):
            self.parts.append(data)


def compare_article(path: Path, report: Path, markdown: str, html: str, differences: list[str]) -> None:
    from render_report import markdown_to_html, remove_first_h1

    source = ArticleContent("article")
    source.feed("<article>" + markdown_to_html(remove_first_h1(markdown), report.parent, path.parent) + "</article>")
    reader = ArticleContent("article" if re.search(r"<article[\s>]", html, re.I) else "body")
    reader.feed(html)
    if source.comparisons != reader.comparisons:
        differences.append("HTML comparison inputs differ from the report")
    if reader.source_digest and reader.source_digest != sha256(markdown.encode("utf-8")).hexdigest():
        differences.append("HTML was rendered from a different Markdown revision")

    # Reader-only figure controls and annotations can add blocks or links between
    # source blocks. Each source item must still appear in its original order.
    for label, expected, actual in (("text", source.text_blocks, reader.text_blocks),
                                    ("citation or image", source.targets, reader.targets)):
        remaining = iter(actual)
        for item in expected:
            if item not in remaining:
                differences.append(f"HTML article {label} missing, changed or out of order: {str(item)[:120]}")
                break


def validate_html(path: Path, report: Path, markdown: str, errors: list[str], differences: list[str]) -> None:
    html = path.read_text(encoding="utf-8")
    unresolved = sorted(set(re.findall(r"\{\{[A-Z0-9_]+\}\}", html)))
    if unresolved:
        errors.append(f"HTML has unresolved template tokens: {', '.join(unresolved)}")
    if '<nav id="toc"></nav>' not in html or "querySelectorAll('h1:not(.report-cover h1), h2, h3')" not in html:
        errors.append("HTML table-of-contents structure or script is missing")
    compare_article(path, report, markdown, html, differences)
    parser = ReportHTMLParser()
    parser.feed(html)
    md_counts = markdown_ordered_list_counts(markdown)
    if parser.ordered_list_counts != md_counts:
        errors.append(f"ordered-list rendering differs: markdown={md_counts}, html={parser.ordered_list_counts}")
    html_titles = {normalized(title) for _, title in parser.headings}
    for _, title, line_number in markdown_headings(markdown):
        if normalized(title) not in html_titles:
            errors.append(f"HTML missing Markdown heading from line {line_number}: {title}")
    local_values = re.findall(r'(?:src|href)=["\']([^"\']+)["\']', html)
    for value in local_values:
        if value.startswith(("http://", "https://", "mailto:", "#", "data:", "javascript:")):
            continue
        parsed = urlparse(value)
        target = Path(unquote(parsed.path)) if parsed.scheme == "file" else (path.parent / unquote(parsed.path)).resolve()
        if not target.exists():
            errors.append(f"HTML local asset is missing: {value}")


def validate_edition(state: Path, report: Path, html: Path | None, errors: list[str]) -> None:
    """Check the selected edition without advancing its status or information cutoff."""
    try:
        data = json.loads(state.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        errors.append(f"Cannot read research state: {exc}")
        return
    if not isinstance(data, dict) or data.get("status") not in {"complete", "completed"}:
        errors.append("Research state is not complete")
        return
    for field, actual in (("report", report), ("html", html)):
        reference = data.get(field)
        if field == "html" and not reference and actual is None:
            continue
        if (not actual or not isinstance(reference, str) or not reference
                or not any((folder / reference).resolve() == actual.resolve()
                           for folder in list(state.resolve().parents)[:3])):
            errors.append(f"Research state {field} differs from the supplied edition")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate a completed deep-research report and its supporting artifacts.")
    parser.add_argument("--report", required=True, type=Path)
    parser.add_argument("--state", type=Path, help="Cross-check a completed edition against its research state.")
    parser.add_argument("--evidence-ledger", type=Path)
    parser.add_argument("--market-model", type=Path)
    parser.add_argument("--market-format", choices=("generic", "shipment-bom"), default="generic")
    parser.add_argument("--require-module", action="append", choices=tuple(OPTIONAL_MODULES), default=[])
    parser.add_argument("--html", type=Path)
    parser.add_argument("--adapted-html", action="store_true",
                        help="Review intentional wording/placement differences in a separately edited reading edition.")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    errors: list[str] = []
    warnings: list[str] = []
    markdown = args.report.read_text(encoding="utf-8")
    if (re.search(r"(?m)^> 状态[：:]\s*研究框架，尚未形成结论", markdown[:1500])
            or "起草时按选题把这一部分展开为所需的章与节" in markdown
            or "概括行业已经发生的变化、当前判断及决定性依据。" in markdown
            or "正式稿按题目重写标题。" in markdown
            or "用最强反例检验这条推导。" in markdown
            or "在决定性事实旁标注原始出处，必要时集中说明模型口径。" in markdown):
        errors.append("Unfinished research outline: replace the initializer text before delivery")
    if args.state:
        validate_edition(args.state, args.report, args.html, errors)
    headings = markdown_headings(markdown)
    validate_heading_numbers(headings, errors)
    searchable = normalized(markdown)
    required = {"investment judgment", "sources"} | {OPTIONAL_MODULES[item] for item in args.require_module}
    for label in sorted(required):
        terms = COVERAGE[label]
        if not any(term in searchable for term in terms):
            errors.append(f"report coverage missing: {label}")
    if args.evidence_ledger:
        validate_evidence(args.evidence_ledger, errors, warnings)
    if args.market_model:
        validate_market(args.market_model, errors, warnings, args.market_format)
    reading_differences: list[str] = []
    if args.html:
        validate_html(args.html, args.report, markdown, errors, reading_differences if args.adapted_html else errors)
        warnings.extend(reading_differences)
    else:
        warnings.append("HTML report not supplied")

    print(f"report headings: {len(headings)}")
    print(f"warnings: {len(warnings)}")
    for warning in warnings:
        print(f"WARNING: {warning}")
    if errors:
        print(f"errors: {len(errors)}")
        for error in errors:
            print(f"ERROR: {error}")
        raise SystemExit(1)
    if reading_differences:
        print("STRUCTURAL VALIDATION PASSED; CHECK THE NOTED DIFFERENCES IN THE ADAPTED EDITION")
    else:
        print("DEEP RESEARCH VALIDATION PASSED")


if __name__ == "__main__":
    main()

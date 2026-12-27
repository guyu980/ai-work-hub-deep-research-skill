import csv
import importlib.util
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

SCRIPTS = Path(__file__).resolve().parents[1] / "ai-work-hub-deep-research" / "scripts"
spec = importlib.util.spec_from_file_location("research_validation", SCRIPTS / "validate_research.py")
validation = importlib.util.module_from_spec(spec)
spec.loader.exec_module(validation)


class ResearchWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def run_script(self, script, *args):
        return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)], capture_output=True, text=True)

    def init(self, *args):
        return self.run_script("init_deep_research.py", "--workspace-root", self.root,
                               "--industry", "Example", "--date", "2026-01-01", *args)

    def test_named_examples_and_parent_scopes(self):
        problems = []
        validation.validate_heading_numbers([
            (3, "2. Markets", 1), (4, "A buyer", 2), (4, "A supplier", 3),
            (4, "2.3. Software", 4), (5, "Operator experience", 5),
            (5, "2.3.1 Costs", 6), (3, "Appendix", 7), (4, "1.1 Data", 8),
            (2, "Other findings", 9), (4, "3.4 Detail", 10)
        ], problems)
        self.assertEqual(problems, [])

    def test_misnumbered_explicit_children_still_fail(self):
        problems = []
        validation.validate_heading_numbers([
            (3, "2. Market", 1), (4, "3.1 Offer", 2), (4, "2.1 Prices", 3),
            (5, "2.7.1 Units", 4), (5, "2.1 Wrong depth", 5),
            (4, "2.3.4 Wrong level", 6)
        ], problems)
        self.assertEqual([p.split(":")[0] for p in problems], ["line 2", "line 4", "line 5", "line 6"])

    def test_sources_and_evidence_heading(self):
        report = self.root / "research.md"
        report.write_text("# 研究\n\n## 投资判断\n一项判断。\n## 附录 资料与证据边界\n[公告](https://example.org)")
        run = self.run_script("validate_research.py", "--report", report)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

    def test_minimal_initializer_and_no_overwrite(self):
        self.assertEqual(self.init().returncode, 0)
        files = [p for p in self.root.rglob("*") if p.is_file()]
        self.assertEqual(sorted(p.suffix for p in files), [".json", ".md"])
        state = json.loads(next(self.root.rglob("*.json")).read_text())
        self.assertNotIn("evidence_ledger", state)
        self.assertIsNone(state["market_model_input"])
        before = {p: p.read_bytes() for p in files}
        self.assertNotEqual(self.init().returncode, 0)
        self.assertEqual(before, {p: p.read_bytes() for p in files})

    def test_project_output_and_explicit_market_model(self):
        self.assertNotEqual(self.init("--project-name", "Existing").returncode, 0)
        project = self.root / "项目" / "Existing"
        project.mkdir(parents=True)
        self.assertEqual(self.init("--project-name", "Existing", "--with-market-model").returncode, 0)
        outputs = project / "输出文档" / "03_研究与分析"
        self.assertEqual(len(list(outputs.glob("*.md"))), 1)
        self.assertEqual(len(list(outputs.glob("*.csv"))), 1)
        self.assertEqual(list((project / "输出文档").glob("*.md")), [])

    def test_outline_and_cross_edition_state_fail_without_writing(self):
        self.assertEqual(self.init().returncode, 0)
        report = next(self.root.rglob("*.md"))
        state = next(self.root.rglob("*.json"))
        html = report.with_suffix(".html")
        args = ("validate_research.py", "--report", report)
        self.assertIn("Unfinished research outline", self.run_script(*args).stdout)
        report.write_text("# Sample\n\n## 当前判断\n样本主要为存量采购。\n\n## 资料来源\n采购访谈。\n")
        self.assertEqual(self.run_script("render_report.py", "--input", report, "--output", html).returncode, 0)
        check = (*args, "--html", html, "--state", state)
        self.assertIn("not complete", self.run_script(*check).stdout)
        data = json.loads(state.read_text())
        data.update(status="completed", html="输出文档/earlier.html")
        state.write_text(json.dumps(data))
        self.assertIn("state html differs", self.run_script(*check).stdout)
        data.update(html="输出文档/" + html.name)
        state.write_text(json.dumps(data))
        before = state.read_bytes()
        final = self.run_script(*check)
        self.assertEqual(final.returncode, 0, final.stdout + final.stderr)
        self.assertEqual(before, state.read_bytes())

    def test_focused_report_needs_no_market_or_ledger(self):
        report = self.root / "report.md"
        report.write_text("# Sample\n\n## Investment judgment\nUseful narrow finding.\n\n## Sources\nOriginal document.\n")
        result = self.run_script("validate_research.py", "--report", report)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("ledger not supplied", result.stdout)
        html = self.root / "report.html"
        rendered = self.run_script("render_report.py", "--input", report, "--output", html,
                                   "--title", "Sample", "--subtitle", "Example")
        self.assertEqual(rendered.returncode, 0, rendered.stdout + rendered.stderr)
        checked = self.run_script("validate_research.py", "--report", report, "--html", html)
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        result = self.run_script("validate_research.py", "--report", report, "--require-module", "market")
        self.assertNotEqual(result.returncode, 0)

    def test_report_revision_preserves_edition_date_and_checks_the_reader_copy(self):
        report = self.root / "2024-01-02_sample.md"
        read_dir = self.root / "reader"
        output = read_dir / "study.html"
        (self.root / "source with spaces.md").write_text("# Evidence")
        text = ("# Sample\n\n## Investment judgment\nMeasured cost is 12.\n\n"
                "| Case | Units |\n|---|---|\n| Baseline | 32 |\n\n"
                "## Sources\n[Record](<source with spaces.md?view=read#record>) and "
                "[Publication](https://example.org/paper).\n")
        report.write_text(text)

        def check(*options):
            return self.run_script("validate_research.py", "--report", report, "--html", output, *options)

        render = self.run_script("render_report.py", "--input", report, "--output", output)
        self.assertEqual(render.returncode, 0, render.stderr)
        reader = output.read_text()
        self.assertIn("2024-01-02", reader)
        self.assertIn("../source%20with%20spaces.md?view=read#record", reader)
        checked = check()
        self.assertEqual(checked.returncode, 0, checked.stdout + checked.stderr)
        for original, changed in (("Measured cost is 12.", "Measured cost is 11."),
                                  ("<td>32</td>", "<td>16</td>"),
                                  ("https://example.org/paper", "https://example.org/old")):
            with self.subTest(original=original):
                output.write_text(reader.replace(original, changed))
                self.assertNotEqual(check().returncode, 0)
        output.write_text(reader)
        report.write_text(text.replace("Measured cost is 12.", ""))
        self.assertNotEqual(check().returncode, 0)

        # Legacy and separately edited editions have no source fingerprint.
        report.write_text(text)
        legacy = re.sub(r'<meta name="research-source-sha256"[^>]*>', "", reader)
        output.write_text(legacy.replace("<td>32</td>", "<td>16</td>"))
        self.assertNotEqual(check().returncode, 0)
        adapted = check("--adapted-html")
        self.assertEqual(adapted.returncode, 0, adapted.stdout)
        self.assertIn("WARNING: HTML article text", adapted.stdout)
        (self.root / "source with spaces.md").unlink()
        self.assertNotEqual(check("--adapted-html").returncode, 0)

    def render_opening(self, opening, *options):
        report = self.root / "2042-03-08_fictional_timbers.md"
        report.write_text(f"# Timber trials\n\n{opening}\n\n## Investment judgment\n"
                          "The shorter drying cycle saved energy.\n\n## Sources\nTrial log.\n")
        output = self.root / "reader.html"
        render = self.run_script("render_report.py", "--input", report, "--output", output,
                                 "--subtitle", "Drying time", *options)
        self.assertEqual(render.returncode, 0, render.stdout + render.stderr)
        check = self.run_script("validate_research.py", "--report", report, "--html", output)
        self.assertEqual(check.returncode, 0, check.stdout + check.stderr)
        article = output.read_text().split('<article id="article">', 1)[1].split("</article>", 1)[0]
        cover, body = article.split("</header>", 1)
        return report, output, cover, body

    def test_revision_and_coverage_appear_once_and_are_validated_on_cover(self):
        opening = "首版 2042 年 3 月 4 日 · 3 月 8 日修订 · 北岸市场为主，南岸为对照"
        report, output, cover, body = self.render_opening("> " + opening)
        self.assertIn("data-report-metadata", cover)
        self.assertEqual(cover.count(opening), 1)
        self.assertNotIn("2042-03-08", cover)
        self.assertNotIn(opening, body)
        original = output.read_text()
        for phrase, replacement in (("南岸为对照", "高原为对照"), ("3 月 8 日修订", "3 月 7 日修订"),
                                    ("The shorter drying cycle saved energy.", "")):
            with self.subTest(phrase=phrase):
                output.write_text(original.replace(phrase, replacement))
                check = self.run_script("validate_research.py", "--report", report, "--html", output)
                self.assertNotEqual(check.returncode, 0, check.stdout)

    def test_multiline_metadata_preserves_explicit_cover_date_and_cutoff(self):
        opening = "Information cutoff: 2042-03-02\nCoverage: Northern Coast"
        report, output, cover, body = self.render_opening(opening, "--date", "2042-03-10")
        self.assertIn("2042-03-10", cover)
        for field in opening.splitlines():
            self.assertEqual(cover.count(field), 1)
            self.assertNotIn(field, body)
        output.write_text(output.read_text().replace("2042-03-02", "2042-03-03"))
        check = self.run_script("validate_research.py", "--report", report, "--html", output)
        self.assertNotEqual(check.returncode, 0, check.stdout)

    def test_opening_observations_stay_in_the_article(self):
        for observation in ("2042-03-08 marked the first week that shipments exceeded orders.",
                            "2042 年 3 月 8 日，试验组的能耗首次低于对照组。",
                            "Coverage: Northern Coast. The new kiln required half the fuel."):
            with self.subTest(observation=observation):
                _, _, cover, body = self.render_opening("> " + observation)
                self.assertNotIn(observation, cover)
                self.assertIn(observation, body)

    def test_older_template_preserves_body_metadata(self):
        template = self.root / "legacy.html"
        default = (SCRIPTS.parent / "assets" / "report-template.html").read_text()
        self.assertTrue("{{COVER_METADATA}}" in default, "Default template needs a cover metadata slot")
        template.write_text(default.replace("{{COVER_METADATA}}", "<br>{{DATE}}")
                            .replace("{{SIDEBAR_META}}", '<div class="sidebar-meta">{{DATE}}<br>{{SUBTITLE}}</div>'))
        opening = "首版 2042 年 3 月 4 日 · 3 月 8 日修订 · 北岸市场为主，南岸为对照"
        _, _, cover, body = self.render_opening("> " + opening, "--template", template)
        self.assertNotIn(opening, cover)
        self.assertIn(opening, body)

    def test_forecast_retains_evidence_columns_and_accepted_result_on_failure(self):
        source = self.root / "drivers.csv"
        output = self.root / "model.csv"
        row = {key: "source" for key in validation.MARKET_COLUMNS}
        row.update(year="2026", addressable_units="100", paid_penetration="0.5", hardware_bom="10",
                   software_service_ratio="0", fx_to_cny="1", revision_note="supplier sample, revised")

        def forecast():
            with source.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=list(row))
                writer.writeheader()
                writer.writerow(row)
            return self.run_script("forecast_market.py", "--input", source, "--output", output)

        self.assertEqual(forecast().returncode, 0)
        with output.open(encoding="utf-8-sig", newline="") as handle:
            detail, total = list(csv.DictReader(handle))
        self.assertEqual(detail["revision_note"], row["revision_note"])
        self.assertEqual(total["total_revenue"], "500.0000")
        accepted = output.read_bytes()
        for invalid in ("broken", "Infinity", "NaN"):
            row["hardware_bom"] = invalid
            self.assertNotEqual(forecast().returncode, 0)
            self.assertEqual(output.read_bytes(), accepted)
        row["hardware_bom"] = "10"
        row["total_revenue"] = "old output"
        self.assertNotEqual(forecast().returncode, 0)
        self.assertEqual(output.read_bytes(), accepted)

    def test_cost_choices_keep_inputs_and_boundaries(self):
        report = self.root / "choice.md"
        output = report.with_suffix(".html")
        data = dict(title="A < B", source="Example", range=[0, 10, 1, 4], currency="USD",
                    unit="job", offers=[["Pay", 0, 0, 2], ["Tier", 4, 5, 5]])

        def render():
            report.write_text("# Study\n\n## Investment view\n\n<!-- compare-cost " +
                              json.dumps(data) + " -->\n\n## Sources\nSample.\n")
            return self.run_script("render_report.py", "--input", report, "--output", output)

        self.assertEqual(render().returncode, 0)
        page = output.read_text()
        self.assertIn("2、7 job", page)
        self.assertIn("A &lt; B", page)
        args = ("validate_research.py", "--report", report, "--html", output)
        self.assertEqual(self.run_script(*args).returncode, 0)
        for mutation in (page.replace('max="10"', 'max="11"'),
                         page.replace('data-cost="', 'data-cost="0')):
            output.write_text(mutation)
            self.assertIn("comparison inputs differ", self.run_script(*args).stdout)
        data.update(offers=[["A", 0, 0, 0.001], ["B", 0.005, 0, 0]])
        self.assertEqual(render().returncode, 0)
        self.assertIn("<b>0.0040</b>", output.read_text())
        data.update(offers=[["A", 0, 0, 0], ["B", 200000000, 0, 0]])
        self.assertEqual(render().returncode, 0)
        self.assertIn("2e+08", output.read_text())
        for patch in (dict(range=[0, 10, 0, 1]), dict(range=[0, 10, 2, 5]),
                      dict(offers=[["A", 0, 0, 0], ["B", 0, 0, 0]]), dict(digits=-1)):
            before = data.copy()
            data.update(patch)
            self.assertNotEqual(render().returncode, 0)
            data = before

    def test_table_preserves_escaped_pipe_or_reports_width_error(self):
        report = self.root / "table.md"
        output = report.with_suffix(".html")
        prefix = "# Study\n\n## Investment view\n\n| Area | Cost |\n|---|---:|\n"
        suffix = "\n\n## Sources\nSample.\n"
        args = ("render_report.py", "--input", report, "--output", output)
        report.write_text(prefix + r"| A\|B | 20 |" + suffix)
        self.assertEqual(self.run_script(*args).returncode, 0)
        self.assertIn('<td>A|B</td><td style="text-align:right">20</td>', output.read_text())
        saved = output.read_bytes()
        report.write_text(prefix + "| A|B | 20 |" + suffix)
        self.assertNotEqual(self.run_script(*args).returncode, 0)
        self.assertEqual(output.read_bytes(), saved)

    def test_non_hardware_model_single_year_single_region(self):
        path = self.root / "usage.csv"
        path.write_text("year,geography,active_users,annual_revenue_per_user\n2026,China,200,50\n")
        errors, warnings = [], []
        validation.validate_market(path, errors, warnings)
        self.assertEqual(errors, [])

    def test_shipment_model_checks_numeric_bounds(self):
        path = self.root / "model.csv"
        row = {key: "source" for key in validation.MARKET_COLUMNS}
        row.update(year="2026", geography="China", scenario="base", currency="CNY",
                   addressable_units="100", paid_penetration="0.5", hardware_bom="10",
                   software_service_ratio="0", fx_to_cny="1")
        def write_row():
            with path.open("w", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=sorted(row))
                writer.writeheader()
                writer.writerow(row)
        write_row()
        errors = []
        validation.validate_market(path, errors, [], "shipment-bom")
        self.assertEqual(errors, [])
        row["paid_penetration"] = "1.5"
        row["hardware_bom"] = "NaN"
        write_row()
        errors = []
        validation.validate_market(path, errors, [], "shipment-bom")
        self.assertEqual(len(errors), 2)


if __name__ == "__main__":
    unittest.main()

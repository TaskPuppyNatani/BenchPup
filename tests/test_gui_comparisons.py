from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QTableView
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from engine.comparisons import (
    BenchmarkComparisonRequest,
    ComparisonResultState,
    ComparisonSourceFamily,
    ComparisonSubject,
    ComparisonSubjectDiscovery,
)
from engine.domain import (
    BenchmarkDefinition,
    BenchmarkRun,
    BenchmarkSession,
    ReviewScore,
    ScoreboardEntry,
    ScoreboardImportBatch,
)
from gui.context import GuiApplicationContext
from gui.views.comparisons import ComparisonsView


class GuiComparisonsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication(["benchpup-comparisons-tests"])

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.context = GuiApplicationContext.create(
            database_path=Path(self.directory.name) / "data" / "benchmark.db"
        )

    def tearDown(self) -> None:
        self.context.close()
        self.directory.cleanup()

    def add_run(
        self,
        model: str,
        session_id: int | None = None,
        score: float | None = 4.0,
        benchmark: str = "Shared",
    ) -> int:
        run = BenchmarkRun(
            raw_model_output=f"output-{model}-{benchmark}-{session_id}",
            session_id=session_id,
            model_snapshot={"model_name": model, "tokens_per_second": 100.0},
            benchmark_snapshot={"name": benchmark, "benchmark_type": "code_review"},
            hardware_snapshot={"name": "Rig"},
        )
        saved, _ = self.context.benchmarks.save_run(
            run,
            ReviewScore(run_id=0, overall_score=score, hallucination_level="Low", reliability_level="High"),
        )
        assert saved.id is not None
        return saved.id

    def add_definition(
        self,
        name: str,
        file_path: str,
        *,
        is_active: bool = True,
    ) -> BenchmarkDefinition:
        return self.context.catalog.create_benchmark_definition(
            BenchmarkDefinition(
                name=name,
                file_path=file_path,
                benchmark_type="code_review",
                is_active=is_active,
            )
        )

    def add_definition_run(
        self,
        definition: BenchmarkDefinition,
        model: str,
        *,
        score: float | None = 4.0,
        tokens_per_second: float | None = 100.0,
        output_suffix: str = "",
    ) -> int:
        assert definition.id is not None
        run = BenchmarkRun(
            raw_model_output=f"output-{model}-{definition.id}{output_suffix}",
            benchmark_definition_id=definition.id,
            model_snapshot={"model_name": model, "tokens_per_second": tokens_per_second},
            benchmark_snapshot={
                "name": definition.name,
                "file_path": definition.file_path,
                "benchmark_type": definition.benchmark_type,
            },
            hardware_snapshot={"name": "Rig"},
        )
        saved, _ = self.context.benchmarks.save_run(
            run,
            ReviewScore(
                run_id=0,
                overall_score=score,
                hallucination_level="Low",
                reliability_level="High",
            ),
        )
        assert saved.id is not None
        return saved.id

    @staticmethod
    def _select_identity(view: ComparisonsView, identity: str) -> None:
        row = next(index for index, item in enumerate(view.available_model.rows()) if item.identity == identity)
        view.available_table.selectRow(row)
        view.add_subject_button.click()

    @staticmethod
    def _selected_identities(view: ComparisonsView) -> list[str]:
        return [
            str(view.selected_list.item(row).data(Qt.ItemDataRole.UserRole))
            for row in range(view.selected_list.count())
        ]

    def test_benchmark_dimension_is_available_only_for_benchmark_runs(self) -> None:
        view = ComparisonsView(self.context)

        self.assertEqual(
            [view.dimension_selector.itemData(index) for index in range(view.dimension_selector.count())],
            ["models", "sessions", "benchmarks"],
        )

        view.source_selector.setCurrentIndex(1)

        self.assertEqual(
            [view.dimension_selector.itemData(index) for index in range(view.dimension_selector.count())],
            ["models"],
        )
        self.assertFalse(view.dimension_selector.isEnabled())
        view.source_selector.setCurrentIndex(0)
        self.assertEqual(
            [view.dimension_selector.itemData(index) for index in range(view.dimension_selector.count())],
            ["models", "sessions", "benchmarks"],
        )
        view.deleteLater()

    def test_model_and_benchmark_filters_are_scoped_to_comparison_dimension(self) -> None:
        view = ComparisonsView(self.context)
        model_edit = view.benchmark_filters.model_edit
        benchmark_edit = view.benchmark_filters.benchmark_edit

        self.assertTrue(model_edit.isHidden())
        self.assertTrue(benchmark_edit.isEnabled())
        model_edit.setText("hidden model value")
        benchmark_edit.setText("model-mode benchmark")
        model_filters = view._current_filters()
        self.assertEqual(model_filters.model, "")
        self.assertEqual(model_filters.benchmark, "model-mode benchmark")

        view.dimension_selector.setCurrentIndex(1)
        self.assertTrue(model_edit.isHidden())
        model_edit.setText("session-mode model value")
        benchmark_edit.setText("session-mode benchmark")
        session_filters = view._current_filters()
        self.assertEqual(session_filters.model, "")
        self.assertEqual(session_filters.benchmark, "session-mode benchmark")

        view.dimension_selector.setCurrentIndex(2)
        self.assertFalse(model_edit.isHidden())
        self.assertFalse(benchmark_edit.isEnabled())
        self.assertIn("Selected benchmarks define", benchmark_edit.placeholderText())
        self.assertEqual(model_edit.text(), "")
        model_edit.setText("Alpha")
        benchmark_edit.setText("stale benchmark text")
        benchmark_filters = view._current_filters()
        self.assertEqual(benchmark_filters.model, "Alpha")
        self.assertEqual(benchmark_filters.benchmark, "")

        view.clear_filters_button.click()
        self.assertEqual(model_edit.text(), "")
        self.assertEqual(benchmark_edit.text(), "")
        self.assertEqual(view._current_filters().model, "")

        view.dimension_selector.setCurrentIndex(0)
        self.assertTrue(model_edit.isHidden())
        self.assertTrue(benchmark_edit.isEnabled())
        model_edit.setText("hidden model value")
        benchmark_edit.setText("model mode retained")
        model_filters = view._current_filters()
        self.assertEqual(model_filters.model, "")
        self.assertEqual(model_filters.benchmark, "model mode retained")

        view.source_selector.setCurrentIndex(1)
        self.assertFalse(view.dimension_selector.isEnabled())
        self.assertTrue(model_edit.isHidden())
        model_edit.setText("must not leak into Scoreboards")
        scoreboard_filters = view._current_filters()
        self.assertEqual(scoreboard_filters.model, "")
        view.deleteLater()

    def test_benchmark_model_filter_request_provenance_and_all_reruns(self) -> None:
        first = self.add_definition("Filtered first", "benchmarks/first.py")
        second = self.add_definition("Filtered second", "benchmarks/second.py")
        first_run_ids = (
            self.add_definition_run(first, "Alpha", score=None, tokens_per_second=None),
            self.add_definition_run(
                first,
                "Alpha",
                score=None,
                tokens_per_second=None,
                output_suffix="-rerun",
            ),
        )
        self.add_definition_run(second, "Alpha", score=3.0, tokens_per_second=100.0)
        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(2)
        view.benchmark_filters.model_edit.setText("Alpha")
        view.benchmark_filters.benchmark_edit.setText("stale benchmark text")
        view.apply_filters_button.click()
        self._select_identity(view, f"definition:{first.id}")
        self._select_identity(view, f"definition:{second.id}")

        before_database = self.context.paths.database_path.read_bytes()
        first_run = self.context.benchmarks.get_run(first_run_ids[0])[0]
        assert first_run is not None
        before_snapshot = dict(first_run.benchmark_snapshot)
        with patch.object(
            view.context.comparisons,
            "compare_benchmarks",
            wraps=view.context.comparisons.compare_benchmarks,
        ) as compare:
            view.compare_button.click()

        self.assertEqual(compare.call_count, 1)
        request = compare.call_args.args[0]
        self.assertIsInstance(request, BenchmarkComparisonRequest)
        assert isinstance(request, BenchmarkComparisonRequest)
        self.assertEqual(
            request.benchmark_identities,
            (f"definition:{first.id}", f"definition:{second.id}"),
        )
        self.assertEqual(request.filters.model, "Alpha")
        self.assertEqual(request.filters.benchmark, "")
        self.assertIsNotNone(view.current_result)
        result = view.current_result
        assert result is not None
        self.assertEqual(result.filters.model, "Alpha")
        self.assertEqual(result.metadata.active_filters.get("model"), "Alpha")
        self.assertNotIn("benchmark", result.metadata.active_filters)
        self.assertIn("Model: Alpha", view.active_filter_summary.text())
        self.assertNotIn("Benchmark:", view.active_filter_summary.text())
        self.assertEqual(
            [subject.identity for subject in result.selected_benchmarks],
            [f"definition:{first.id}", f"definition:{second.id}"],
        )
        self.assertEqual(result.state, ComparisonResultState.READY_WITH_MISSING_VALUES)

        summary = view.result_tables["Summary"]
        self.assertEqual(summary.rowCount(), 2)
        first_entity = result.entities[0]
        self.assertEqual(summary.data(summary.index(0, 1)), first_entity.label)
        self.assertEqual(summary.data(summary.index(0, 2)), "2")
        self.assertEqual(summary.data(summary.index(0, 3)), "0")
        self.assertEqual(summary.data(summary.index(0, 4)), "2")
        self.assertEqual(summary.data(summary.index(0, 5)), "Not recorded")
        self.assertEqual(summary.data(summary.index(0, 6)), "Not recorded")
        self.assertEqual(summary.data(summary.index(0, 7)), "Unavailable")
        self.assertEqual(summary.data(summary.index(0, 8)), str(first_entity.review.total_reviews))
        self.assertEqual(summary.data(summary.index(0, 9)), "1")
        self.assertEqual(summary.data(summary.index(0, 10)), "0")
        self.assertEqual(summary.data(summary.index(0, 11)), "1")
        self.assertEqual(summary.data(summary.index(0, 12)), "Available")
        self.assertNotIn("Rankings", [view.results_tabs.tabText(i) for i in range(view.results_tabs.count())])
        self.assertIsNotNone(result.pairwise)
        pairwise_values = " ".join(
            str(view.result_tables["Pairwise"].data(view.result_tables["Pairwise"].index(row, column)))
            for row in range(view.result_tables["Pairwise"].rowCount())
            for column in range(view.result_tables["Pairwise"].columnCount())
        )
        self.assertIn("Not recorded", pairwise_values)
        self.assertIn("Unavailable", pairwise_values)
        self.assertEqual(self.context.paths.database_path.read_bytes(), before_database)
        first_run_after = self.context.benchmarks.get_run(first_run_ids[0])[0]
        assert first_run_after is not None
        self.assertEqual(first_run_after.benchmark_snapshot, before_snapshot)
        view.deleteLater()

    def test_benchmark_metadata_displays_retained_engine_variants_and_is_isolated(self) -> None:
        first = self.add_definition("Current", "current.py")
        second = self.add_definition("Other", "other.py")
        original_id = self.add_definition_run(first, "Alpha")
        self.add_definition_run(second, "Alpha")
        old = BenchmarkRun(
            raw_model_output="historical", benchmark_definition_id=first.id,
            model_snapshot={"model_name": "Alpha"},
            benchmark_snapshot={"name": "Old", "file_path": "old.py", "benchmark_type": "revision"},
        )
        saved, _ = self.context.benchmarks.save_run(old, None)
        before = self.context.paths.database_path.read_bytes()
        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(2)
        self._select_identity(view, f"definition:{first.id}")
        self._select_identity(view, f"definition:{second.id}")
        view.compare_button.click()
        result = view.current_result
        assert result is not None
        ref = result.entities[0].benchmark
        self.assertEqual(len(ref.historical_snapshot_variants), 2)
        table = view.result_tables["Benchmark Metadata"]
        rows = [tuple(table.data(table.index(i, j)) for j in range(table.columnCount()))
                for i in range(table.rowCount())]
        self.assertIn((result.entities[0].label, ref.identity, "Subject metadata (catalog preferred)", "File path", "current.py"), rows)
        self.assertIn((result.entities[0].label, ref.identity, "Subject", "Eligible observations", str(ref.eligible_record_count)), rows)
        for index, variant in enumerate(ref.historical_snapshot_variants, 1):
            for key, value in variant.items():
                self.assertIn((result.entities[0].label, ref.identity, f"Retained historical variant {index}", key, value), rows)
        self.assertTrue(ref.snapshot_mismatch_fields)
        self.assertTrue(any("differs" in view.warning_list.item(i).toolTip() for i in range(view.warning_list.count())))
        self.assertEqual(self.context.paths.database_path.read_bytes(), before)
        self.assertEqual(self.context.benchmarks.get_run(saved.id)[0].benchmark_snapshot, old.benchmark_snapshot)
        self.assertIsNotNone(self.context.benchmarks.get_run(original_id)[0])
        view.dimension_selector.setCurrentIndex(0)
        self.assertNotIn("Benchmark Metadata", view.result_tables)
        view.source_selector.setCurrentIndex(1)
        self.assertNotIn("Benchmark Metadata", view.result_tables)
        view.deleteLater()

    def test_snapshot_only_and_missing_metadata_presentation(self) -> None:
        self.add_run("Alpha", benchmark="Historical only")
        other = self.add_definition("Current", "current.py")
        self.add_definition_run(other, "Alpha")
        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(2)
        snapshot = next(row.identity for row in view.available_model.rows() if row.identity.startswith("snapshot:"))
        self._select_identity(view, snapshot)
        self._select_identity(view, f"definition:{other.id}")
        view.compare_button.click()
        result = view.current_result
        assert result is not None
        table = view.result_tables["Benchmark Metadata"]
        rows = [tuple(table.data(table.index(i, j)) for j in range(table.columnCount()))
                for i in range(table.rowCount())]
        ref = result.entities[0].benchmark
        self.assertFalse(ref.catalog_available)
        self.assertIn((result.entities[0].label, snapshot, "Current catalog", "Availability", "Unavailable"), rows)
        self.assertTrue(any(row[1] == snapshot and row[2].startswith("Retained historical variant") for row in rows))
        missing = replace(ref, snapshot_metadata={}, historical_snapshot_variants=(), selectable=False, status="unavailable")
        entity = replace(result.entities[0], benchmark=missing)
        view._render_result(replace(result, entities=(entity,)))
        table = view.result_tables["Benchmark Metadata"]
        values = [tuple(table.data(table.index(i, j)) for j in range(table.columnCount())) for i in range(table.rowCount())]
        self.assertIn((entity.label, snapshot, "Retained historical variants", "Availability", "Not recorded"), values)
        self.assertIn((entity.label, snapshot, "Subject", "Availability", "unavailable"), values)
        view._render_result(replace(result, entities=()))
        self.assertNotIn("Benchmark Metadata", view.result_tables)
        view.deleteLater()

    def test_benchmark_alignment_and_pairwise_render_engine_values(self) -> None:
        first = self.add_definition("First aligned benchmark", "benchmarks/first.py")
        second = self.add_definition("Second aligned benchmark", "benchmarks/second.py")
        self.add_definition_run(first, "Alpha", score=4.0, tokens_per_second=50.0)
        self.add_definition_run(
            first,
            "Alpha",
            score=2.0,
            tokens_per_second=70.0,
            output_suffix="-rerun",
        )
        self.add_definition_run(first, "Beta", score=1.0, tokens_per_second=20.0)
        self.add_definition_run(second, "Alpha", score=3.0, tokens_per_second=100.0)
        self.add_definition_run(second, "Gamma", score=2.0, tokens_per_second=30.0)
        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(2)
        self._select_identity(view, f"definition:{first.id}")
        self._select_identity(view, f"definition:{second.id}")

        view.compare_button.click()

        result = view.current_result
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.entities[0].summary.total_eligible_runs, 3)
        self.assertEqual(result.entities[1].summary.total_eligible_runs, 2)
        alignment = view.result_tables["Alignment"]
        rows = [
            tuple(alignment.data(alignment.index(row, column)) for column in range(alignment.columnCount()))
            for row in range(alignment.rowCount())
        ]
        shared_row = next(row for row in rows if row[0] == "Shared models")
        self.assertEqual(shared_row[2], ", ".join(result.alignment.shared_models))
        self.assertEqual(shared_row[3], str(result.alignment.shared_model_count))
        self.assertIn("Alpha", shared_row[2])
        aligned_rows = [row for row in rows if row[0] == "Aligned model"]
        self.assertEqual(len(aligned_rows), 2)
        self.assertEqual(
            {row[1] for row in aligned_rows},
            {result.entities[0].label, result.entities[1].label},
        )
        first_aligned = next(row for row in aligned_rows if row[1] == result.entities[0].label)
        second_aligned = next(row for row in aligned_rows if row[1] == result.entities[1].label)
        self.assertEqual(first_aligned[2], result.alignment.aligned_models[0].model_label)
        self.assertEqual(first_aligned[4], "2")
        self.assertEqual(first_aligned[5], "2")
        self.assertEqual(first_aligned[6], "3.00 / 5")
        self.assertEqual(first_aligned[7], "60.0 tok/s")
        self.assertEqual(second_aligned[4], "1")
        self.assertEqual(second_aligned[5], "1")
        self.assertEqual(second_aligned[6], "3.00 / 5")
        self.assertEqual(second_aligned[7], "100.0 tok/s")
        self.assertEqual(
            {row[2] for row in rows if row[0] == "Non-overlapping model"},
            {"Beta", "Gamma"},
        )
        excluded_models = next(row for row in rows if row[0] == "Excluded model count")
        excluded_runs = next(row for row in rows if row[0] == "Excluded run count")
        self.assertEqual(excluded_models[3], str(result.alignment.excluded_model_count))
        self.assertEqual(excluded_runs[3], str(result.alignment.excluded_run_count))
        self.assertIsNotNone(result.pairwise)
        pairwise = result.pairwise
        assert pairwise is not None
        pairwise_table = view.result_tables["Pairwise"]
        self.assertEqual(pairwise_table.rowCount(), len(pairwise.metrics))
        self.assertEqual(
            tuple(
                pairwise_table.headerData(column, Qt.Orientation.Horizontal)
                for column in range(pairwise_table.columnCount())
            ),
            (
                "Metric",
                "Baseline",
                "Compared",
                "Delta",
                "Percent delta",
                "Direction",
                "Status",
            ),
        )
        self.assertEqual(pairwise.baseline_entity, result.entities[0].identity)
        self.assertEqual(pairwise.comparison_entity, result.entities[1].identity)
        self.assertEqual(
            tuple(
                pairwise_table.data(pairwise_table.index(row, 0))
                for row in range(pairwise_table.rowCount())
            ),
            tuple(metric.metric_name for metric in pairwise.metrics),
        )
        has_nonzero_delta = False
        for row, metric in enumerate(pairwise.metrics):
            baseline = metric.baseline_entity or pairwise.baseline_entity
            compared = metric.comparison_entity or pairwise.comparison_entity
            kind = view._metric_kind(metric.metric_name)
            self.assertEqual(
                pairwise_table.data(pairwise_table.index(row, 1)),
                view._format_metric(metric.values.get(baseline), kind),
            )
            self.assertEqual(
                pairwise_table.data(pairwise_table.index(row, 2)),
                view._format_metric(metric.values.get(compared), kind),
            )
            self.assertEqual(
                pairwise_table.data(pairwise_table.index(row, 3)),
                view._format_metric(metric.absolute_delta, kind),
            )
            expected_percent_delta = (
                "Unavailable"
                if metric.percentage_delta is None
                else f"{float(metric.percentage_delta):.1f}%"
            )
            self.assertEqual(
                pairwise_table.data(pairwise_table.index(row, 4)),
                expected_percent_delta,
            )
            self.assertEqual(
                pairwise_table.data(pairwise_table.index(row, 5)),
                str(metric.direction.value).replace("_", " "),
            )
            self.assertEqual(
                pairwise_table.data(pairwise_table.index(row, 6)),
                metric.unavailable_reason or "Available",
            )
            if metric.absolute_delta is not None and metric.absolute_delta != 0:
                has_nonzero_delta = True
                self.assertNotIn(
                    pairwise_table.data(pairwise_table.index(row, 3)),
                    ("Not recorded", "Unavailable"),
                )
        self.assertTrue(has_nonzero_delta)
        summary_tooltip = view.result_tables["Summary"].data(
            view.result_tables["Summary"].index(0, 0),
            Qt.ItemDataRole.ToolTipRole,
        )
        self.assertIn(f"definition:{first.id}", str(summary_tooltip))
        self.assertNotIn("Rankings", [view.results_tabs.tabText(i) for i in range(view.results_tabs.count())])
        view.deleteLater()

    def test_benchmark_pairwise_without_shared_models_keeps_engine_missing_state(self) -> None:
        first = self.add_definition("Alpha-only benchmark", "benchmarks/first.py")
        second = self.add_definition("Beta-only benchmark", "benchmarks/second.py")
        self.add_definition_run(first, "Alpha")
        self.add_definition_run(second, "Beta")
        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(2)
        self._select_identity(view, f"definition:{first.id}")
        self._select_identity(view, f"definition:{second.id}")

        view.compare_button.click()

        result = view.current_result
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(result.state, ComparisonResultState.READY_WITH_MISSING_VALUES)
        self.assertIsNone(result.pairwise)
        self.assertIn("missing values", view.state_banner.text().casefold())
        self.assertGreater(view.warning_list.count(), 0)
        pairwise = view.result_tables["Pairwise"]
        self.assertEqual(pairwise.rowCount(), 0)
        pairwise_page_index = next(
            index for index in range(view.results_tabs.count())
            if view.results_tabs.tabText(index) == "Pairwise"
        )
        pairwise_page = view.results_tabs.widget(pairwise_page_index)
        assert pairwise_page is not None
        pairwise_text = " ".join(label.text() for label in pairwise_page.findChildren(QLabel))
        self.assertIn("No pairwise values were provided for the selected benchmarks", pairwise_text)
        view.deleteLater()

    def test_benchmark_warning_rendering_preserves_engine_order_and_duplicates(self) -> None:
        first = self.add_definition("Warning benchmark one", "benchmarks/first.py")
        second = self.add_definition("Warning benchmark two", "benchmarks/second.py")
        self.add_definition_run(first, "Alpha")
        self.add_definition_run(second, "Beta")
        engine_result = self.context.comparisons.compare_benchmarks(
            BenchmarkComparisonRequest(
                (f"definition:{first.id}", f"definition:{second.id}")
            )
        )
        self.assertTrue(engine_result.warnings)
        seed_warning = engine_result.warnings[0]
        first_warning = replace(seed_warning, message="Engine warning first")
        second_warning = replace(seed_warning, message="Engine warning second")
        engine_order = (first_warning, second_warning, first_warning)
        result = replace(engine_result, warnings=engine_order)
        view = ComparisonsView(self.context)

        view._render_result(result)

        rendered_warnings = tuple(
            view.warning_list.item(index).toolTip()
            for index in range(view.warning_list.count())
        )
        self.assertEqual(rendered_warnings, tuple(warning.message for warning in engine_order))

        view._render_warnings(engine_order)
        self.assertEqual(
            tuple(
                view.warning_list.item(index).toolTip()
                for index in range(view.warning_list.count())
            ),
            (first_warning.message, second_warning.message),
        )
        view.deleteLater()

    def test_three_benchmark_comparison_suppresses_pairwise_values(self) -> None:
        definitions = tuple(
            self.add_definition(f"Benchmark {index}", f"benchmarks/{index}.py")
            for index in range(3)
        )
        for definition in definitions:
            self.add_definition_run(definition, "Alpha")
        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(2)
        for definition in definitions:
            self._select_identity(view, f"definition:{definition.id}")

        view.compare_button.click()

        result = view.current_result
        self.assertIsNotNone(result)
        assert result is not None
        self.assertEqual(len(result.entities), 3)
        self.assertIsNone(result.pairwise)
        self.assertEqual(view.result_tables["Summary"].rowCount(), 3)
        self.assertIn("Alignment", [view.results_tabs.tabText(i) for i in range(view.results_tabs.count())])
        pairwise = view.result_tables["Pairwise"]
        self.assertEqual(pairwise.rowCount(), 0)
        pairwise_page_index = next(
            index for index in range(view.results_tabs.count())
            if view.results_tabs.tabText(index) == "Pairwise"
        )
        pairwise_page = view.results_tabs.widget(pairwise_page_index)
        assert pairwise_page is not None
        pairwise_text = " ".join(label.text() for label in pairwise_page.findChildren(QLabel))
        self.assertIn("exactly two selected benchmarks", pairwise_text)
        self.assertTrue(any("exactly two selected benchmarks" in view.warning_list.item(i).text()
                            for i in range(view.warning_list.count())))
        view.deleteLater()

    def test_empty_and_unavailable_benchmark_results_keep_typed_states(self) -> None:
        empty_view = ComparisonsView(self.context)
        empty_view.dimension_selector.setCurrentIndex(2)
        self.assertEqual(empty_view.available_model.rowCount(), 0)
        self.assertFalse(empty_view.compare_button.isEnabled())
        self.assertIn("Select at least two subjects", empty_view.results_placeholder.text())
        empty_view.deleteLater()

        available = self.add_definition("Available benchmark", "benchmarks/available.py")
        unavailable = self.add_definition("Unavailable benchmark", "benchmarks/unavailable.py")
        self.add_definition_run(available, "Alpha")
        view = ComparisonsView(self.context)

        unavailable_result = self.context.comparisons.compare_benchmarks(
            BenchmarkComparisonRequest(
                (f"definition:{available.id}", f"definition:{unavailable.id}")
            )
        )
        view._render_result(unavailable_result)
        self.assertEqual(unavailable_result.state, ComparisonResultState.SELECTED_SUBJECTS_UNAVAILABLE)
        self.assertIn("unavailable", view.state_banner.text().casefold())
        summary = view.result_tables["Summary"]
        self.assertEqual(summary.rowCount(), 2)
        unavailable_row = next(
            row
            for row in range(summary.rowCount())
            if summary.data(summary.index(row, 1)) == unavailable_result.entities[1].label
        )
        self.assertEqual(summary.data(summary.index(unavailable_row, 2)), "0")
        self.assertEqual(summary.data(summary.index(unavailable_row, 5)), "Not recorded")
        self.assertEqual(summary.data(summary.index(unavailable_row, 7)), "Unavailable")
        self.assertEqual(summary.data(summary.index(unavailable_row, 12)), "no eligible runs")
        self.assertEqual(view.result_tables["Pairwise"].rowCount(), 0)
        view.deleteLater()

    def test_benchmark_discovery_preserves_engine_identity_labels_and_status(self) -> None:
        first = self.add_definition("Shared benchmark", "benchmarks/shared.py")
        second = self.add_definition("Shared benchmark second", "benchmarks/shared.py")
        inactive = self.add_definition(
            "Inactive benchmark",
            "benchmarks/inactive.py",
            is_active=False,
        )
        self.add_definition_run(first, "Alpha")
        self.add_definition_run(second, "Beta")
        self.add_run("Legacy", benchmark="Legacy benchmark")

        expected = self.context.comparisons.discover_benchmark_subjects()
        view = ComparisonsView(self.context)
        original_discovery = view.context.comparisons.discover_benchmark_subjects
        with patch.object(
            view.context.comparisons,
            "discover_benchmark_subjects",
            wraps=original_discovery,
        ) as discover:
            view.dimension_selector.setCurrentIndex(2)
        self.assertEqual(discover.call_count, 1)

        rows = view.available_model.rows()
        self.assertEqual(
            {row.identity: row.label for row in rows},
            {subject.identity: subject.label for subject in expected.subjects},
        )
        self.assertEqual(
            {row.identity: row.status for row in rows},
            {subject.identity: subject.status for subject in expected.subjects},
        )
        self.assertIn(f"definition:{first.id}", {row.identity for row in rows})
        self.assertIn(f"definition:{second.id}", {row.identity for row in rows})
        legacy_identity = next(row.identity for row in rows if row.identity.startswith("snapshot:"))
        self._select_identity(view, legacy_identity)
        self.assertEqual(self._selected_identities(view), [legacy_identity])
        inactive_row = next(row for row in rows if row.identity == f"definition:{inactive.id}")
        self.assertFalse(inactive_row.selectable)
        inactive_index = next(index for index, row in enumerate(rows) if row.identity == inactive_row.identity)
        flags = view.available_model.flags(view.available_model.index(inactive_index, 0))
        self.assertFalse(bool(flags & Qt.ItemFlag.ItemIsEnabled))
        self.assertIn("inactive", inactive_row.status)

        view.available_table.selectRow(inactive_index)
        view.add_subject_button.click()
        self.assertNotIn(inactive_row.identity, self._selected_identities(view))
        view.deleteLater()

    def test_benchmark_selection_is_stable_ordered_unique_and_routes_typed_request(self) -> None:
        first = self.add_definition("Same name first", "benchmarks/same.py")
        second = self.add_definition("Same name second", "benchmarks/same.py")
        first_run_id = self.add_definition_run(first, "Alpha")
        self.add_definition_run(second, "Beta")
        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(2)
        first_identity = f"definition:{first.id}"
        second_identity = f"definition:{second.id}"
        self._select_identity(view, first_identity)
        self._select_identity(view, first_identity)
        self._select_identity(view, second_identity)
        self.assertEqual(self._selected_identities(view), [first_identity, second_identity])

        before_run = self.context.benchmarks.get_run(first_run_id)[0]
        assert before_run is not None
        before_snapshot = dict(before_run.model_snapshot)
        before_database = self.context.paths.database_path.read_bytes()
        with patch.object(
            view.context.comparisons,
            "compare_benchmarks",
            wraps=view.context.comparisons.compare_benchmarks,
        ) as compare:
            view.compare_button.click()

        self.assertEqual(compare.call_count, 1)
        request = compare.call_args.args[0]
        self.assertIsInstance(request, BenchmarkComparisonRequest)
        assert isinstance(request, BenchmarkComparisonRequest)
        self.assertEqual(request.benchmark_identities, (first_identity, second_identity))
        self.assertEqual(request.filters.benchmark, "")
        self.assertEqual(self.context.paths.database_path.read_bytes(), before_database)
        after_run = self.context.benchmarks.get_run(first_run_id)[0]
        assert after_run is not None
        self.assertEqual(after_run.model_snapshot, before_snapshot)
        self.assertIsNotNone(view.current_result)
        assert view.current_result is not None
        self.assertEqual(
            [item.identity for item in view.current_result.selected_benchmarks],
            [first_identity, second_identity],
        )
        view.deleteLater()

    def test_benchmark_subject_alternate_activation_paths_share_selection_guards(self) -> None:
        first = self.add_definition("Selectable first", "benchmarks/first.py")
        second = self.add_definition("Selectable second", "benchmarks/second.py")
        inactive = self.add_definition(
            "Inactive benchmark",
            "benchmarks/inactive.py",
            is_active=False,
        )
        self.add_definition_run(first, "Alpha")
        self.add_definition_run(second, "Beta")

        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(2)
        first_identity = f"definition:{first.id}"
        second_identity = f"definition:{second.id}"
        inactive_identity = f"definition:{inactive.id}"
        rows = view.available_model.rows()
        first_row = next(index for index, row in enumerate(rows) if row.identity == first_identity)
        second_row = next(index for index, row in enumerate(rows) if row.identity == second_identity)
        inactive_row = next(index for index, row in enumerate(rows) if row.identity == inactive_identity)
        first_label = next(row.label for row in rows if row.identity == first_identity)
        second_label = next(row.label for row in rows if row.identity == second_identity)

        # Exercise the table's connected double-click signal path.
        view.available_table.selectRow(first_row)
        view.available_table.doubleClicked.emit(view.available_proxy.index(first_row, 0))
        self.assertEqual(self._selected_identities(view), [first_identity])
        self.assertIn(first_label, view.selected_list.item(0).text())

        # A second double-click cannot duplicate the stable identity.
        view.available_table.doubleClicked.emit(view.available_proxy.index(first_row, 0))
        self.assertEqual(self._selected_identities(view), [first_identity])

        # Exercise keyboard activation through the connected Add button.
        view.available_table.selectRow(second_row)
        view.add_subject_button.setFocus()
        QTest.keyClick(view.add_subject_button, Qt.Key.Key_Space)
        self.assertEqual(self._selected_identities(view), [first_identity, second_identity])
        self.assertIn(second_label, view.selected_list.item(1).text())
        labels_before_rejected_activation = [
            view.selected_list.item(row).text()
            for row in range(view.selected_list.count())
        ]

        # Keyboard activation cannot duplicate the second stable identity.
        QTest.keyClick(view.add_subject_button, Qt.Key.Key_Space)
        self.assertEqual(self._selected_identities(view), [first_identity, second_identity])

        # A nonselectable subject is rejected by the double-click handler and
        # leaves the keyboard Add action disabled.
        view.available_table.selectRow(inactive_row)
        view.available_table.doubleClicked.emit(view.available_proxy.index(inactive_row, 0))
        self.assertFalse(view.add_subject_button.isEnabled())
        view.add_subject_button.setFocus()
        QTest.keyClick(view.add_subject_button, Qt.Key.Key_Space)
        self.assertEqual(self._selected_identities(view), [first_identity, second_identity])
        self.assertEqual(
            [view.selected_list.item(row).text() for row in range(view.selected_list.count())],
            labels_before_rejected_activation,
        )
        view.deleteLater()

    def test_benchmark_source_transition_clears_state_and_rebuilds_typed_selection(self) -> None:
        first = self.add_definition("Transition first", "benchmarks/first.py")
        second = self.add_definition("Transition second", "benchmarks/second.py")
        self.add_definition_run(first, "Alpha")
        self.add_definition_run(second, "Beta")
        self.add_run("Legacy", benchmark="Legacy benchmark")
        self.context.catalog.scoreboard_entries.create(ScoreboardEntry(model_name="Score Alpha", score=4.0))
        self.context.catalog.scoreboard_entries.create(ScoreboardEntry(model_name="Score Beta", score=3.0))

        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(2)
        first_identity = f"definition:{first.id}"
        second_identity = f"definition:{second.id}"
        legacy_identity = next(
            row.identity
            for row in view.available_model.rows()
            if row.identity.startswith("snapshot:")
        )
        self._select_identity(view, first_identity)
        self._select_identity(view, legacy_identity)
        view.compare_button.click()
        self.assertIsNotNone(view.current_result)
        self.assertGreater(view.warning_list.count(), 0)
        self.assertEqual(
            self._selected_identities(view),
            [first_identity, legacy_identity],
        )

        with patch.object(
            view.context.comparisons,
            "compare_benchmarks",
            wraps=view.context.comparisons.compare_benchmarks,
        ) as compare:
            view.source_selector.setCurrentIndex(1)
            view.compare_button.click()

        self.assertEqual(compare.call_count, 0)
        self.assertEqual(view.source_selector.currentData(), "scoreboards")
        self.assertEqual(view.dimension_selector.currentData(), "models")
        self.assertFalse(view.dimension_selector.isEnabled())
        self.assertEqual(self._selected_identities(view), [])
        self.assertIsNone(view.current_result)
        self.assertFalse(
            any(
                legacy_identity in view.warning_list.item(row).text()
                for row in range(view.warning_list.count())
            )
        )
        self.assertFalse(view.compare_button.isEnabled())
        self.assertEqual(
            [row.label for row in view.available_model.rows()],
            ["Score Alpha", "Score Beta"],
        )

        with patch.object(
            view.context.comparisons,
            "discover_benchmark_subjects",
            wraps=view.context.comparisons.discover_benchmark_subjects,
        ) as discover:
            view.source_selector.setCurrentIndex(0)
            view.dimension_selector.setCurrentIndex(2)

        self.assertEqual(discover.call_count, 1)
        self.assertEqual(view.source_selector.currentData(), "benchmark_runs")
        self.assertEqual(view.dimension_selector.currentData(), "benchmarks")
        self.assertEqual(self._selected_identities(view), [])
        self.assertIn(first_identity, {row.identity for row in view.available_model.rows()})
        self.assertIn(second_identity, {row.identity for row in view.available_model.rows()})

        self._select_identity(view, first_identity)
        self._select_identity(view, second_identity)
        with patch.object(
            view.context.comparisons,
            "compare_benchmarks",
            wraps=view.context.comparisons.compare_benchmarks,
        ) as compare:
            view.compare_button.click()

        self.assertEqual(compare.call_count, 1)
        request = compare.call_args.args[0]
        self.assertIsInstance(request, BenchmarkComparisonRequest)
        assert isinstance(request, BenchmarkComparisonRequest)
        self.assertEqual(request.benchmark_identities, (first_identity, second_identity))
        self.assertEqual(len(set(request.benchmark_identities)), 2)
        self.assertIsNotNone(view.current_result)
        assert view.current_result is not None
        self.assertEqual(
            [item.identity for item in view.current_result.selected_benchmarks],
            [first_identity, second_identity],
        )
        view.deleteLater()

    def test_benchmark_gui_keeps_distinct_engine_disambiguation_labels(self) -> None:
        first = ComparisonSubject(
            source_family=ComparisonSourceFamily.BENCHMARK_RUN,
            identity="definition:101",
            label="Same benchmark [definition:101]",
            eligible_record_count=1,
            selectable=True,
        )
        second = ComparisonSubject(
            source_family=ComparisonSourceFamily.BENCHMARK_RUN,
            identity="definition:102",
            label="Same benchmark [definition:102]",
            eligible_record_count=1,
            selectable=True,
        )
        discovery = ComparisonSubjectDiscovery(
            ComparisonSourceFamily.BENCHMARK_RUN,
            (first, second),
            state=ComparisonResultState.READY,
        )
        view = ComparisonsView(self.context)
        with patch.object(
            view.context.comparisons,
            "discover_benchmark_subjects",
            return_value=discovery,
        ):
            view.dimension_selector.setCurrentIndex(2)

        self.assertEqual(
            [row.label for row in view.available_model.rows()],
            [first.label, second.label],
        )
        self._select_identity(view, first.identity)
        self._select_identity(view, second.identity)
        self.assertEqual(self._selected_identities(view), [first.identity, second.identity])
        view.deleteLater()

    def test_benchmark_refresh_reconciles_identity_labels_and_retains_missing_selection(self) -> None:
        first = ComparisonSubject(
            source_family=ComparisonSourceFamily.BENCHMARK_RUN,
            identity="definition:1",
            label="First label",
            eligible_record_count=2,
            selectable=True,
            status="",
        )
        second = ComparisonSubject(
            source_family=ComparisonSourceFamily.BENCHMARK_RUN,
            identity="definition:2",
            label="Second label",
            eligible_record_count=1,
            selectable=True,
            status="",
        )
        refreshed_first = ComparisonSubject(
            source_family=ComparisonSourceFamily.BENCHMARK_RUN,
            identity="definition:1",
            label="First label refreshed",
            eligible_record_count=3,
            selectable=True,
            status="",
        )
        newly_discovered = ComparisonSubject(
            source_family=ComparisonSourceFamily.BENCHMARK_RUN,
            identity="definition:3",
            label="New label",
            eligible_record_count=1,
            selectable=True,
            status="",
        )
        discovery_one = ComparisonSubjectDiscovery(
            ComparisonSourceFamily.BENCHMARK_RUN,
            (first, second),
            state=ComparisonResultState.READY,
        )
        discovery_two = ComparisonSubjectDiscovery(
            ComparisonSourceFamily.BENCHMARK_RUN,
            (refreshed_first, newly_discovered),
            state=ComparisonResultState.READY,
        )
        view = ComparisonsView(self.context)
        with patch.object(
            view.context.comparisons,
            "discover_benchmark_subjects",
            side_effect=(discovery_one, discovery_two),
        ) as discover:
            view.dimension_selector.setCurrentIndex(2)
            self._select_identity(view, "definition:1")
            self._select_identity(view, "definition:2")
            view.refresh()

        self.assertEqual(discover.call_count, 2)
        self.assertEqual(self._selected_identities(view), ["definition:1", "definition:2"])
        self.assertTrue(view.selected_list.item(0).text().startswith("Baseline"))
        self.assertIn("First label refreshed", view.selected_list.item(0).text())
        self.assertIn("unavailable", view.selected_list.item(1).text().casefold())
        self.assertNotIn("definition:3", self._selected_identities(view))
        view.selected_list.setCurrentRow(1)
        view.remove_subject_button.click()
        self.assertEqual(self._selected_identities(view), ["definition:1"])
        view.deleteLater()

    def test_empty_benchmark_model_discovery_has_readable_state_and_disabled_compare(self) -> None:
        view = ComparisonsView(self.context)

        view.refresh()

        self.assertEqual(view.source_selector.currentData(), "benchmark_runs")
        self.assertEqual(view.dimension_selector.currentData(), "models")
        self.assertFalse(view.compare_button.isEnabled())
        self.assertIn("No source data", view.state_banner.text())
        self.assertGreater(view.available_table.model().rowCount(), -1)
        view.deleteLater()

    def test_benchmark_model_discovery_and_ordered_selection_use_real_handlers(self) -> None:
        self.add_run("Beta")
        self.add_run("Alpha")
        view = ComparisonsView(self.context)

        view.refresh()

        self.assertEqual(
            [row.label for row in view.available_model.rows()],
            ["Alpha", "Beta"],
        )
        view.available_table.selectRow(0)
        view.add_subject_button.click()
        view.available_table.selectRow(1)
        view.add_subject_button.click()

        self.assertEqual(view.selected_list.count(), 2)
        self.assertTrue(view.selected_list.item(0).text().startswith("Baseline"))
        self.assertTrue(view.compare_button.isEnabled())
        view.deleteLater()

    def test_scoreboard_model_discovery_is_source_separate(self) -> None:
        self.context.catalog.scoreboard_entries.create(ScoreboardEntry(model_name="Score Alpha", score=4.0))
        self.context.catalog.scoreboard_entries.create(ScoreboardEntry(model_name="Score Beta", score=3.0))
        view = ComparisonsView(self.context)

        view.source_selector.setCurrentIndex(1)

        self.assertEqual(view.dimension_selector.currentData(), "models")
        self.assertFalse(view.dimension_selector.isEnabled())
        self.assertEqual(
            [row.label for row in view.available_model.rows()],
            ["Score Alpha", "Score Beta"],
        )
        view.deleteLater()

    def test_session_catalog_keeps_empty_sessions_selectable(self) -> None:
        first = self.context.catalog.create_session(BenchmarkSession("First"))
        second = self.context.catalog.create_session(BenchmarkSession("Second"))
        self.add_run("Alpha", session_id=first.id)
        view = ComparisonsView(self.context)

        view.dimension_selector.setCurrentIndex(1)

        self.assertEqual(view.available_model.rowCount(), 2)
        self.assertTrue(any("Second" in row.label for row in view.available_model.rows()))
        self.assertTrue(all(row.records is None for row in view.available_model.rows()))
        view.deleteLater()

    def test_invalid_filter_blocks_discovery_and_preserves_input(self) -> None:
        view = ComparisonsView(self.context)
        view.refresh()
        view.benchmark_filters.include_run_ids.setText("not-an-id")

        view.apply_filters_button.click()

        self.assertIn("positive integers", view.filter_error.text())
        self.assertEqual(view.benchmark_filters.include_run_ids.text(), "not-an-id")
        view.deleteLater()

    def _select_first_two(self, view: ComparisonsView) -> None:
        view.available_table.selectRow(0)
        view.add_subject_button.click()
        view.available_table.selectRow(1)
        view.add_subject_button.click()

    def test_benchmark_model_compare_renders_typed_summary_review_and_pairwise(self) -> None:
        self.add_run("Alpha", score=4.0)
        self.add_run("Beta", score=2.0)
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)

        view.compare_button.click()

        self.assertIsNotNone(view.current_result)
        self.assertIn("Summary", [view.results_tabs.tabText(i) for i in range(view.results_tabs.count())])
        self.assertIn("Review", [view.results_tabs.tabText(i) for i in range(view.results_tabs.count())])
        self.assertIn("Pairwise", [view.results_tabs.tabText(i) for i in range(view.results_tabs.count())])
        self.assertEqual(view.results_tabs.tabText(view.results_tabs.currentIndex()), "Summary")
        self.assertIs(view.results_tabs.currentWidget(), view.results_tabs.widget(view.results_tabs.currentIndex()))
        self.assertEqual(view.results_tabs.indexOf(view.results_placeholder), -1)
        summary = view.result_tables["Summary"]
        self.assertEqual(summary.rowCount(), 2)
        self.assertIn("4.00 / 5", summary.data(summary.index(0, 5)))
        pairwise_label = view.pairwise_direction_label
        self.assertIsNotNone(pairwise_label)
        assert pairwise_label is not None
        self.assertIn("second minus first", pairwise_label.text())
        review = view.result_tables["Review"]
        review_metrics = [review.data(review.index(row, 0)) for row in range(review.rowCount())]
        self.assertIn("Hallucination", review_metrics)
        self.assertIn("Reliability", review_metrics)
        view.deleteLater()

    def test_three_subject_compare_explains_pairwise_limit(self) -> None:
        self.add_run("Alpha")
        self.add_run("Beta")
        self.add_run("Gamma")
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)
        view.available_table.selectRow(2)
        view.add_subject_button.click()

        view.compare_button.click()

        assert view.current_result is not None
        self.assertIsNone(view.current_result.pairwise)
        self.assertEqual(view.results_tabs.tabText(view.results_tabs.currentIndex()), "Summary")
        self.assertIn("Pairwise", [view.results_tabs.tabText(i) for i in range(view.results_tabs.count())])
        pairwise = view.result_tables["Pairwise"]
        self.assertEqual(pairwise.rowCount(), 0)
        pairwise_index = next(
            index for index in range(view.results_tabs.count()) if view.results_tabs.tabText(index) == "Pairwise"
        )
        pairwise_page = view.results_tabs.widget(pairwise_index)
        self.assertIsNotNone(pairwise_page)
        assert pairwise_page is not None
        pairwise_text = " ".join(label.text() for label in pairwise_page.findChildren(QLabel))
        self.assertIn("only for two selected subjects", pairwise_text)
        view.deleteLater()

    def test_five_subject_compare_activates_summary_without_pairwise_values(self) -> None:
        for model in ("Alpha", "Beta", "Gamma", "Delta", "Epsilon"):
            self.add_run(model)
        view = ComparisonsView(self.context)
        view.refresh()

        for row in range(5):
            view.available_table.selectRow(row)
            view.add_subject_button.click()

        view.compare_button.click()

        self.assertIsNotNone(view.current_result)
        self.assertEqual(view.results_tabs.tabText(view.results_tabs.currentIndex()), "Summary")
        self.assertIs(view.results_tabs.currentWidget(), view.results_tabs.widget(view.results_tabs.currentIndex()))
        self.assertEqual(view.results_tabs.indexOf(view.results_placeholder), -1)
        self.assertEqual(view.result_tables["Summary"].rowCount(), 5)
        self.assertEqual(view.result_tables["Pairwise"].rowCount(), 0)
        view.deleteLater()

    def test_scoreboard_compare_does_not_render_benchmark_review_or_alignment(self) -> None:
        self.context.catalog.scoreboard_entries.create(
            ScoreboardEntry(
                model_name="Alpha",
                score=600.0,
                hallucination_level="Low",
                consistency="High",
                reliability_score="High",
            )
        )
        self.context.catalog.scoreboard_entries.create(
            ScoreboardEntry(
                model_name="Beta",
                score=2.0,
                hallucination_level="High",
                consistency="Medium",
                reliability_score="Low",
            )
        )
        view = ComparisonsView(self.context)
        view.source_selector.setCurrentIndex(1)
        view.scoreboard_filters.maximum_score.setText("610")
        view.apply_filters_button.click()
        self._select_first_two(view)

        view.compare_button.click()

        tabs = [view.results_tabs.tabText(i) for i in range(view.results_tabs.count())]
        self.assertIn("Summary", tabs)
        self.assertIn("Categories", tabs)
        self.assertIn("Pairwise", tabs)
        self.assertNotIn("Review", tabs)
        self.assertNotIn("Alignment", tabs)
        view.deleteLater()

    def test_scoreboard_summary_renders_batches_and_imported_range(self) -> None:
        batch = self.context.catalog.scoreboard_import_batches.create(
            ScoreboardImportBatch(name="July import", source_file="july.csv")
        )
        self.context.catalog.scoreboard_entries.create(
            ScoreboardEntry(
                model_name="Alpha",
                score=600.0,
                import_batch_id=batch.id,
                imported_at="2026-07-10T09:00:00+00:00",
            )
        )
        self.context.catalog.scoreboard_entries.create(
            ScoreboardEntry(
                model_name="Beta",
                score=580.0,
                import_batch_id=batch.id,
                imported_at="2026-07-11T09:00:00+00:00",
            )
        )
        view = ComparisonsView(self.context)
        view.source_selector.setCurrentIndex(1)
        view.scoreboard_filters.maximum_score.setText("610")
        view.apply_filters_button.click()
        self._select_first_two(view)

        view.compare_button.click()

        summary = view.result_tables["Summary"]
        headers = [
            summary.headerData(column, Qt.Orientation.Horizontal)
            for column in range(summary.columnCount())
        ]
        self.assertIn("Imported range", headers)
        batch_values = [summary.data(summary.index(row, 8)) for row in range(summary.rowCount())]
        imported_ranges = [summary.data(summary.index(row, 9)) for row in range(summary.rowCount())]
        self.assertTrue(any("July import" in value for value in batch_values))
        self.assertTrue(any("2026-07-10" in value for value in imported_ranges))
        self.assertTrue(any("2026-07-11" in value for value in imported_ranges))
        self.assertIn("600.00", summary.data(summary.index(0, 5)))
        self.assertNotIn("/ 5", summary.data(summary.index(0, 5)))
        view.deleteLater()

    def test_session_compare_uses_only_effective_session_filters(self) -> None:
        first = self.context.catalog.create_session(BenchmarkSession("First"))
        second = self.context.catalog.create_session(BenchmarkSession("Second"))
        self.add_run("Alpha", session_id=first.id, score=4.0)
        self.add_run("Beta", session_id=second.id, score=3.0)
        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(1)
        view.benchmark_filters.minimum_score.setText("2")
        view.apply_filters_button.click()
        self._select_first_two(view)

        view.compare_button.click()

        self.assertIsNotNone(view.current_result)
        assert view.current_result is not None
        self.assertEqual(view.current_result.filters.model, "")
        self.assertEqual(view.current_result.filters.session, "")
        self.assertIsNone(view.current_result.filters.session_id)
        self.assertNotIn("session", view.active_filter_summary.text().casefold())
        view.deleteLater()

    def test_missing_values_render_typed_state_and_warning_without_zero_filling(self) -> None:
        self.add_run("Alpha", score=None)
        self.add_run("Beta", score=3.0)
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)

        view.compare_button.click()

        self.assertIn("missing values", view.state_banner.text().casefold())
        summary = view.result_tables["Summary"]
        self.assertEqual(summary.data(summary.index(0, 5)), "Not recorded")
        self.assertGreater(view.warning_list.count(), 0)
        view.deleteLater()

    def test_selection_order_controls_update_baseline_and_clear_results(self) -> None:
        self.add_run("Alpha")
        self.add_run("Beta")
        self.add_run("Gamma")
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)
        view.compare_button.click()
        self.assertIn("Summary", [view.results_tabs.tabText(i) for i in range(view.results_tabs.count())])

        view.available_table.selectRow(2)
        view.add_subject_button.click()
        view.selected_list.setCurrentRow(2)
        view.move_up_button.click()
        view.move_up_button.click()

        self.assertTrue(view.selected_list.item(0).text().startswith("Baseline"))
        self.assertEqual(view.selected_list.count(), 3)
        self.assertEqual(view.results_tabs.tabText(0), "Results")
        view.clear_selection_button.click()
        self.assertEqual(view.selected_list.count(), 0)
        self.assertFalse(view.compare_button.isEnabled())
        view.deleteLater()

    def test_invalidation_restores_one_active_placeholder_after_success(self) -> None:
        self.add_run("Alpha")
        self.add_run("Beta")
        self.add_run("Gamma")
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)
        view.compare_button.click()
        self.assertEqual(view.results_tabs.tabText(view.results_tabs.currentIndex()), "Summary")

        view.available_table.selectRow(2)
        view.add_subject_button.click()

        self.assertEqual(view.results_tabs.count(), 1)
        self.assertEqual(view.results_tabs.indexOf(view.results_placeholder), 0)
        self.assertEqual(view.results_tabs.currentIndex(), 0)
        self.assertIs(view.results_tabs.currentWidget(), view.results_placeholder)
        self.assertIn("Select at least two subjects", view.results_placeholder.text())

        view.refresh()
        self.assertEqual(view.results_tabs.count(), 1)
        self.assertEqual(view.results_tabs.indexOf(view.results_placeholder), 0)
        self.assertEqual(view.results_tabs.currentIndex(), 0)
        view.deleteLater()

    def test_refresh_preserves_selected_identity_order_and_result_is_snapshot_safe(self) -> None:
        first_id = self.add_run("Alpha")
        self.add_run("Beta")
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)
        before = self.context.benchmarks.get_run(first_id)
        assert before[0] is not None
        before_snapshot = dict(before[0].model_snapshot)

        view.refresh()

        self.assertEqual(view.selected_list.count(), 2)
        self.assertTrue(view.selected_list.item(0).text().startswith("Baseline"))
        view.compare_button.click()
        after = self.context.benchmarks.get_run(first_id)
        assert after[0] is not None
        self.assertEqual(after[0].model_snapshot, before_snapshot)
        view.deleteLater()

    def test_source_switch_clears_selection_results_and_disables_scoreboard_dimension(self) -> None:
        self.add_run("Alpha")
        self.add_run("Beta")
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)
        view.compare_button.click()
        self.assertIsNotNone(view.current_result)

        view.source_selector.setCurrentIndex(1)

        self.assertIsNone(view.current_result)
        self.assertEqual(view.selected_list.count(), 0)
        self.assertFalse(view.dimension_selector.isEnabled())
        self.assertEqual(view.results_tabs.tabText(0), "Results")
        view.deleteLater()

    def test_applying_filter_keeps_selected_identity_visible_when_unavailable(self) -> None:
        self.add_run("Alpha", score=2.0)
        self.add_run("Beta", score=4.0)
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)
        view.benchmark_filters.minimum_score.setText("5")
        view.apply_filters_button.click()

        self.assertEqual(view.selected_list.count(), 2)
        self.assertIn("unavailable", view.selected_list.item(0).text().casefold())
        self.assertIn("No records match filters", view.state_banner.text())
        view.deleteLater()

    def test_score_and_date_validation_preserves_inputs_without_service_call(self) -> None:
        view = ComparisonsView(self.context)
        view.refresh()
        view.benchmark_filters.minimum_score.setText("4")
        view.benchmark_filters.maximum_score.setText("2")

        view.apply_filters_button.click()

        self.assertIn("cannot exceed", view.filter_error.text())
        self.assertEqual(view.benchmark_filters.minimum_score.text(), "4")
        self.assertEqual(view.benchmark_filters.maximum_score.text(), "2")
        view.deleteLater()

    def test_repeated_compare_replaces_result_without_accumulating_tabs_or_warnings(self) -> None:
        self.add_run("Alpha", score=None)
        self.add_run("Beta", score=3.0)
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)

        view.compare_button.click()
        first_tabs = [view.results_tabs.tabText(i) for i in range(view.results_tabs.count())]
        first_warnings = view.warning_list.count()
        self.assertEqual(view.results_tabs.tabText(view.results_tabs.currentIndex()), "Summary")
        self.assertEqual(view.results_tabs.indexOf(view.results_placeholder), -1)
        view.compare_button.click()

        self.assertEqual([view.results_tabs.tabText(i) for i in range(view.results_tabs.count())], first_tabs)
        self.assertEqual(view.warning_list.count(), first_warnings)
        self.assertEqual(view.results_tabs.tabText(view.results_tabs.currentIndex()), "Summary")
        self.assertEqual(view.results_tabs.indexOf(view.results_placeholder), -1)
        view.deleteLater()

    def test_model_alignment_renders_shared_non_overlapping_and_excluded_data(self) -> None:
        self.add_run("Alpha", benchmark="Shared")
        self.add_run("Alpha", benchmark="Alpha only")
        self.add_run("Beta", benchmark="Shared")
        self.add_run("Beta", benchmark="Beta only")
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)

        view.compare_button.click()

        self.assertIsNotNone(view.current_result)
        alignment = view.result_tables["Alignment"]
        values = " ".join(
            str(alignment.data(alignment.index(row, column)))
            for row in range(alignment.rowCount())
            for column in range(alignment.columnCount())
        )
        self.assertIn("Shared", values)
        self.assertIn("Alpha only", values)
        self.assertIn("Beta only", values)
        self.assertIn("Excluded benchmark count", values)
        view.deleteLater()

    def test_session_alignment_renders_shared_and_non_overlapping_subject_associations(self) -> None:
        first = self.context.catalog.create_session(BenchmarkSession("First"))
        second = self.context.catalog.create_session(BenchmarkSession("Second"))
        self.add_run("Alpha", session_id=first.id, benchmark="Shared")
        self.add_run("Alpha", session_id=second.id, benchmark="Shared")
        self.add_run("Alpha", session_id=first.id, benchmark="First only")
        self.add_run("Beta", session_id=second.id, benchmark="Second only")
        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(1)
        self._select_first_two(view)

        view.compare_button.click()

        self.assertIsNotNone(view.current_result)
        alignment = view.result_tables["Alignment"]
        values = " ".join(
            str(alignment.data(alignment.index(row, column)))
            for row in range(alignment.rowCount())
            for column in range(alignment.columnCount())
        )
        self.assertIn("Shared", values)
        self.assertIn("First only", values)
        self.assertIn("Second only", values)
        self.assertIn("Beta", values)
        self.assertIn("Alpha / First only", values)
        view.deleteLater()

    def test_comparison_failure_clears_old_result_state_and_preserves_configuration(self) -> None:
        self.add_run("Alpha")
        self.add_run("Beta")
        view = ComparisonsView(self.context)
        view.benchmark_filters.minimum_score.setText("1")
        view.apply_filters_button.click()
        self._select_first_two(view)
        view.compare_button.click()
        self.assertIsNotNone(view.current_result)
        self.assertIn("minimum score", view.active_filter_summary.text().casefold())
        selected_labels = [view.selected_list.item(row).text() for row in range(view.selected_list.count())]

        with patch.object(
            view.context.comparisons,
            "compare_benchmark_models",
            side_effect=RuntimeError("simulated comparison failure"),
        ):
            view.compare_button.click()

        self.assertIsNone(view.current_result)
        self.assertEqual(view.results_tabs.count(), 1)
        self.assertEqual(view.results_tabs.tabText(0), "Results")
        self.assertEqual(view.results_tabs.currentIndex(), 0)
        self.assertIs(view.results_tabs.currentWidget(), view.results_placeholder)
        self.assertIn("could not be completed", view.results_placeholder.text().casefold())
        self.assertEqual(view.warning_list.count(), 0)
        self.assertEqual(view.active_filter_summary.text(), "Active filters: none")
        self.assertIn("could not be completed", view.state_banner.text().casefold())
        self.assertEqual(
            [view.selected_list.item(row).text() for row in range(view.selected_list.count())],
            selected_labels,
        )
        self.assertEqual(view.benchmark_filters.minimum_score.text(), "1")
        self.assertTrue(view.compare_button.isEnabled())
        view.deleteLater()

    def test_refresh_clears_result_state_and_discovers_once(self) -> None:
        self.add_run("Alpha")
        self.add_run("Beta")
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)
        view.compare_button.click()
        self.assertIsNotNone(view.current_result)

        original = view.context.comparisons.discover_benchmark_model_subjects
        with patch.object(
            view.context.comparisons,
            "discover_benchmark_model_subjects",
            wraps=original,
        ) as discover:
            view.refresh()

        self.assertEqual(discover.call_count, 1)
        self.assertIsNone(view.current_result)
        self.assertEqual(view.results_tabs.tabText(0), "Results")
        self.assertEqual(view.warning_list.count(), 0)
        self.assertEqual(view.active_filter_summary.text(), "Active filters: none")
        self.assertEqual(view.selected_list.count(), 2)
        self.assertTrue(view.selected_list.item(0).text().startswith("Baseline"))
        view.deleteLater()

    def test_correcting_filter_input_clears_obsolete_validation_error(self) -> None:
        view = ComparisonsView(self.context)
        view.refresh()
        view.benchmark_filters.include_run_ids.setText("not-an-id")
        view.apply_filters_button.click()
        self.assertIn("positive integers", view.filter_error.text())

        view.benchmark_filters.include_run_ids.setText("1")

        self.assertEqual(view.filter_error.text(), "")
        view.deleteLater()

    def test_unknown_result_state_uses_safe_fallback_copy(self) -> None:
        view = ComparisonsView(self.context)

        view._render_state(object())

        self.assertIn("Comparison status", view.state_banner.text())
        self.assertTrue(view.state_banner.toolTip())
        view.deleteLater()

    def test_result_pages_and_models_are_replaced_without_registry_or_tab_growth(self) -> None:
        self.add_run("Alpha")
        self.add_run("Beta")
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)
        view.compare_button.click()
        initial_tabs = [view.results_tabs.tabText(index) for index in range(view.results_tabs.count())]
        initial_registry_keys = set(view.result_tables)
        old_page = view.results_tabs.widget(1)
        old_models = tuple(view.result_tables.values())

        view.compare_button.click()

        self.assertEqual(
            [view.results_tabs.tabText(index) for index in range(view.results_tabs.count())],
            initial_tabs,
        )
        self.assertEqual(set(view.result_tables), initial_registry_keys)
        self.assertEqual(view.results_tabs.indexOf(old_page), -1)
        self.assertTrue(all(model not in view.result_tables.values() for model in old_models))

        for _ in range(3):
            view.compare_button.click()
            self.assertEqual(view.results_tabs.count(), len(initial_tabs))
            self.assertEqual(set(view.result_tables), initial_registry_keys)

        original = view.context.comparisons.compare_benchmark_models
        with patch.object(view.context.comparisons, "compare_benchmark_models", wraps=original) as compare:
            view.compare_button.click()
        self.assertEqual(compare.call_count, 1)
        view.deleteLater()

    def test_pairwise_direction_label_is_cleared_and_recreated_on_real_replacement(self) -> None:
        self.add_run("Alpha")
        self.add_run("Beta")
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)

        view.compare_button.click()

        old_label = view.pairwise_direction_label
        self.assertIsNotNone(old_label)

        view.refresh()

        self.assertIsNone(view.pairwise_direction_label)

        view.compare_button.click()

        new_label = view.pairwise_direction_label
        self.assertIsNotNone(new_label)
        self.assertIsNot(old_label, new_label)
        self.assertIn("second minus first", new_label.text())
        view.deleteLater()

    def test_result_page_native_cleanup_exits_normally_in_isolated_process(self) -> None:
        script = """
import os
import tempfile
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from engine.domain import BenchmarkRun, ReviewScore
from gui.context import GuiApplicationContext
from gui.views.comparisons import ComparisonsView


app = QApplication(["benchpup-comparison-cleanup"])
with tempfile.TemporaryDirectory() as temporary_directory:
    context = GuiApplicationContext.create(
        database_path=Path(temporary_directory) / "data" / "benchmark.db"
    )
    try:
        for model in ("Alpha", "Beta"):
            run = BenchmarkRun(
                raw_model_output=f"output-{model}",
                model_snapshot={"model_name": model, "tokens_per_second": 100.0},
                benchmark_snapshot={"name": "Shared", "benchmark_type": "code_review"},
                hardware_snapshot={"name": "Rig"},
            )
            context.benchmarks.save_run(
                run,
                ReviewScore(
                    run_id=0,
                    overall_score=4.0,
                    hallucination_level="Low",
                    reliability_level="High",
                ),
            )

        view = ComparisonsView(context)
        view.refresh()
        view.available_table.selectRow(0)
        view.add_subject_button.click()
        view.available_table.selectRow(1)
        view.add_subject_button.click()
        if not view.compare_button.isEnabled():
            raise RuntimeError("real comparison controls did not become enabled")

        view.compare_button.click()
        if view.current_result is None or view.pairwise_direction_label is None:
            raise RuntimeError("first real comparison did not render pairwise results")
        if "Pairwise" not in [view.results_tabs.tabText(index) for index in range(view.results_tabs.count())]:
            raise RuntimeError("first real comparison did not render a pairwise page")
        old_page = view.results_tabs.widget(1)
        old_model_ids = {id(model) for model in view.result_tables.values()}

        view.compare_button.click()
        if view.current_result is None:
            raise RuntimeError("second real comparison did not render a result")
        if view.results_tabs.indexOf(old_page) != -1:
            raise RuntimeError("old result page remained active after replacement")
        if any(id(model) in old_model_ids for model in view.result_tables.values()):
            raise RuntimeError("old result model remained active after replacement")
        view.deleteLater()
    finally:
        context.close()

QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
app.processEvents()
print("isolated cleanup complete")
"""
        environment = os.environ.copy()
        environment["QT_QPA_PLATFORM"] = "offscreen"
        source_path = str(Path(__file__).parents[1] / "src")
        environment["PYTHONPATH"] = os.pathsep.join(
            value for value in (source_path, environment.get("PYTHONPATH", "")) if value
        )
        completed = subprocess.run(
            [sys.executable, "-X", "faulthandler", "-c", script],
            cwd=Path(__file__).parents[1],
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(
            completed.returncode,
            0,
            completed.stdout + completed.stderr,
        )
        self.assertIn("isolated cleanup complete", completed.stdout)

    def test_duplicate_session_titles_keep_distinct_typed_selection_order(self) -> None:
        first = self.context.catalog.create_session(BenchmarkSession("Same title"))
        second = self.context.catalog.create_session(BenchmarkSession("Same title"))
        self.add_run("Alpha", session_id=first.id)
        self.add_run("Beta", session_id=second.id)
        view = ComparisonsView(self.context)
        view.dimension_selector.setCurrentIndex(1)
        labels = [row.label for row in view.available_model.rows()]
        self.assertEqual(len(set(labels)), 2)
        self.assertTrue(all("#" in label for label in labels))
        self._select_first_two(view)

        original = view.context.comparisons.compare_sessions
        with patch.object(view.context.comparisons, "compare_sessions", wraps=original) as compare:
            view.compare_button.click()

        selected_sessions = compare.call_args.args[0]
        self.assertEqual([session.id for session in selected_sessions], [first.id, second.id])
        self.assertIsNotNone(view.current_result)
        view.deleteLater()

    def test_selection_changes_do_not_rediscover_subjects(self) -> None:
        self.add_run("Alpha")
        self.add_run("Beta")
        view = ComparisonsView(self.context)
        view.refresh()
        original = view.context.comparisons.discover_benchmark_model_subjects
        with patch.object(
            view.context.comparisons,
            "discover_benchmark_model_subjects",
            wraps=original,
        ) as discover:
            self._select_first_two(view)
            view.selected_list.setCurrentRow(1)
            view.remove_subject_button.click()

        self.assertEqual(discover.call_count, 0)
        view.deleteLater()

    def test_comparison_controls_are_accessible_and_read_only_actions_do_not_write(self) -> None:
        self.add_run("Alpha")
        self.add_run("Beta")
        before_database = self.context.paths.database_path.read_bytes()
        view = ComparisonsView(self.context)
        view.refresh()
        self._select_first_two(view)
        view.compare_button.click()

        for widget in (
            view.add_subject_button,
            view.remove_subject_button,
            view.move_up_button,
            view.move_down_button,
            view.clear_selection_button,
            view.source_selector,
            view.dimension_selector,
            view.refresh_subjects_button,
            view.apply_filters_button,
            view.clear_filters_button,
            view.compare_button,
            view.available_search,
            view.available_table,
            view.selected_list,
            view.state_banner,
            view.active_filter_summary,
            view.warning_list,
            view.results_tabs,
        ):
            self.assertTrue(widget.accessibleName(), widget.objectName())
        summary_index = next(
            index
            for index in range(view.results_tabs.count())
            if view.results_tabs.tabText(index) == "Summary"
        )
        summary_table = view.results_tabs.widget(summary_index).findChild(QTableView)
        self.assertIsNotNone(summary_table)
        assert summary_table is not None
        self.assertIn("summary", summary_table.accessibleName().casefold())
        self.assertNotEqual(summary_table.focusPolicy(), Qt.FocusPolicy.NoFocus)
        summary_values = " ".join(
            str(view.result_tables["Summary"].data(view.result_tables["Summary"].index(row, column)))
            for row in range(view.result_tables["Summary"].rowCount())
            for column in range(view.result_tables["Summary"].columnCount())
        )
        self.assertIn("Baseline", summary_values)
        self.assertTrue(view.state_banner.text())
        self.assertTrue(view.compare_button.hasFocus() or view.compare_button.focusPolicy() != Qt.FocusPolicy.NoFocus)
        self.assertEqual(self.context.paths.database_path.read_bytes(), before_database)
        view.deleteLater()

    def test_themed_controls_preserve_first_render_heights_in_isolated_process(self) -> None:
        script = """
import unittest
from gui.application import configure_application, create_application

application = create_application([])
configure_application(application)
tests = unittest.defaultTestLoader.loadTestsFromNames([
    "tests.test_gui_comparisons.GuiComparisonsTests.test_comparisons_normal_window_scrolls_and_preserves_control_heights",
    "tests.test_gui_imports.Phase5D1ACsvImportGuiTests.test_mapping_controls_have_stable_first_render_dimensions",
])
result = unittest.TextTestRunner().run(tests)
raise SystemExit(not result.wasSuccessful())
"""
        environment = os.environ.copy()
        environment["QT_QPA_PLATFORM"] = "offscreen"
        source_path = str(Path(__file__).parents[1] / "src")
        environment["PYTHONPATH"] = os.pathsep.join(
            value for value in (source_path, environment.get("PYTHONPATH", "")) if value
        )
        completed = subprocess.run(
            [sys.executable, "-c", script],
            cwd=Path(__file__).parents[1],
            env=environment,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)

    def test_comparisons_normal_window_scrolls_and_preserves_control_heights(self) -> None:
        view = ComparisonsView(self.context)
        view.resize(900, 560)
        view.show()
        self.application.processEvents()

        self.assertIsInstance(view.content_scroll, QScrollArea)
        self.assertTrue(view.content_scroll.widgetResizable())
        self.assertEqual(
            view.content_scroll.horizontalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
        )
        self.assertEqual(
            view.content_scroll.verticalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAsNeeded,
        )
        self.assertTrue(view.content_scroll.accessibleName())
        self.assertGreater(view.content_scroll.verticalScrollBar().maximum(), 0)

        controls = (
            view.source_selector,
            view.dimension_selector,
            view.benchmark_filters.benchmark_edit,
            view.benchmark_filters.benchmark_type,
            view.benchmark_filters.session_edit,
            view.benchmark_filters.session_id,
            view.benchmark_filters.hardware_edit,
            view.benchmark_filters.hardware_profile_id,
            view.benchmark_filters.minimum_score,
            view.benchmark_filters.maximum_score,
            view.benchmark_filters.hallucination,
            view.benchmark_filters.reliability,
            view.benchmark_filters.include_run_ids,
            view.benchmark_filters.exclude_run_ids,
            view.benchmark_filters.date_range.from_check,
            view.benchmark_filters.date_range.from_date,
            view.benchmark_filters.date_range.to_check,
            view.benchmark_filters.date_range.to_date,
            view.scoreboard_filters.batch_id,
            view.scoreboard_filters.minimum_score,
            view.scoreboard_filters.maximum_score,
            view.scoreboard_filters.hallucination,
            view.scoreboard_filters.consistency,
            view.scoreboard_filters.reliability,
            view.scoreboard_filters.include_deleted,
            view.available_search,
            view.refresh_subjects_button,
            view.apply_filters_button,
            view.clear_filters_button,
            view.add_subject_button,
            view.remove_subject_button,
            view.move_up_button,
            view.move_down_button,
            view.clear_selection_button,
            view.compare_button,
        )
        for control in controls:
            expected_minimum = max(
                30,
                control.sizeHint().height(),
                control.minimumSizeHint().height(),
            )
            self.assertGreaterEqual(control.minimumHeight(), expected_minimum, control.objectName())
        self.assertGreaterEqual(view.selection_splitter.minimumHeight(), 180)
        self.assertGreaterEqual(view.available_table.height(), 120)
        self.assertGreaterEqual(view.selected_list.height(), 120)
        view.deleteLater()

    def test_comparisons_large_window_expands_without_horizontal_scroll(self) -> None:
        view = ComparisonsView(self.context)
        view.resize(1400, 1000)
        view.show()
        self.application.processEvents()

        self.assertEqual(view.content_scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreaterEqual(view.content_scroll.viewport().height(), 800)
        self.assertGreaterEqual(view.content_scroll.viewport().width(), 1000)
        for control in (
            view.source_selector,
            view.dimension_selector,
            view.available_search,
            view.refresh_subjects_button,
            view.compare_button,
        ):
            self.assertLessEqual(control.height(), control.minimumHeight() + 4, control.objectName())
        self.assertGreater(view.selection_splitter.width(), 0)
        view.deleteLater()

    def test_comparisons_controls_remain_keyboard_reachable_inside_scroll_area(self) -> None:
        view = ComparisonsView(self.context)
        view.resize(900, 560)
        view.show()
        self.application.processEvents()

        for control in (
            view.source_selector,
            view.dimension_selector,
            view.benchmark_filters.benchmark_edit,
            view.apply_filters_button,
            view.available_table,
            view.add_subject_button,
            view.selected_list,
            view.compare_button,
        ):
            self.assertNotEqual(control.focusPolicy(), Qt.FocusPolicy.NoFocus, control.objectName())
        view.deleteLater()


if __name__ == "__main__":
    unittest.main()

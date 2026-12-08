from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).parents[1] / "src"))

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt, Signal
from PySide6.QtWidgets import QApplication, QLabel

from engine.domain import BenchmarkRun, ReviewScore
from gui.context import GuiApplicationContext
from gui.main_window import MainWindow
from gui.navigation import NAVIGATION_DESTINATIONS
from gui.views.comparisons import ComparisonsView


class GuiMainWindowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.application = QApplication.instance() or QApplication(["benchpup-main-window-tests"])

    @classmethod
    def tearDownClass(cls) -> None:
        for widget in cls.application.topLevelWidgets():
            widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        cls.application.processEvents()
        super().tearDownClass()

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.context = GuiApplicationContext.create(
            database_path=Path(self.directory.name) / "data" / "benchmark.db"
        )
        self.window = MainWindow(self.context)

    def tearDown(self) -> None:
        self.window.close()
        self.context.close()
        self.directory.cleanup()

    def _add_run(self, model: str) -> int:
        run = BenchmarkRun(
            raw_model_output=f"output-{model}",
            model_snapshot={"model_name": model, "tokens_per_second": 100.0},
            benchmark_snapshot={"name": "Shared", "benchmark_type": "code_review"},
            hardware_snapshot={"name": "Rig"},
        )
        saved, _ = self.context.benchmarks.save_run(
            run,
            ReviewScore(run_id=0, overall_score=4.0, hallucination_level="Low", reliability_level="High"),
        )
        assert saved.id is not None
        return saved.id

    def test_dashboard_is_initial_page_and_shell_has_expected_metadata(self) -> None:
        self.assertEqual(self.window.current_page_key(), "dashboard")
        self.assertIs(self.window.page_stack.currentWidget(), self.window.pages["dashboard"])
        self.assertIn("BenchPup", self.window.windowTitle())
        self.assertIn(self.context.version, self.window.windowTitle())
        brand = self.window.findChild(QLabel, "brandTitle")
        version = self.window.findChild(QLabel, "brandVersion")
        self.assertIsNotNone(brand)
        self.assertIsNotNone(version)
        self.assertEqual(brand.text(), "BenchPup")  # type: ignore[union-attr]
        self.assertIn("Version", version.text())  # type: ignore[union-attr]
        self.assertIsNotNone(self.window.statusBar())
        self.assertIn(str(self.context.paths.database_path), self.window.database_status_label.text())

    def test_all_navigation_destinations_exist_and_pages_are_reused(self) -> None:
        expected = [destination.key for destination in NAVIGATION_DESTINATIONS]
        self.assertEqual(list(self.window.pages), expected)
        self.assertEqual(self.window.page_stack.count(), len(expected))
        original_pages = dict(self.window.pages)
        for key in expected:
            self.window.navigate_to(key)
            self.assertEqual(self.window.current_page_key(), key)
            self.assertIs(self.window.page_stack.currentWidget(), original_pages[key])
            self.assertEqual(self.window.pages[key], original_pages[key])
        self.window.navigate_to("dashboard")
        self.assertEqual(self.window.navigation.list_widget.currentItem().text(), "Dashboard")

    def test_navigation_and_controls_have_keyboard_accessibility_foundation(self) -> None:
        self.assertNotEqual(self.window.navigation.list_widget.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertNotEqual(self.window.dashboard.recent_table.focusPolicy(), Qt.FocusPolicy.NoFocus)
        self.assertTrue(self.window.add_run_button.isEnabled())
        self.assertTrue(self.window.export_button.isEnabled())
        self.assertNotIn("planned", self.window.add_run_button.accessibleName().lower())
        self.assertIn("standard export", self.window.export_button.accessibleName().lower())
        self.assertEqual(
            self.window.dashboard.recent_table.model().headerData(0, Qt.Orientation.Horizontal),
            "Recorded",
        )

    def test_comparisons_destination_is_a_reused_real_page_and_refreshes_on_activation(self) -> None:
        self.assertIsInstance(self.window.pages["comparisons"], ComparisonsView)
        self.assertFalse(self.window.comparisons.has_loaded)

        self.window.navigate_to("comparisons")

        self.assertTrue(self.window.comparisons.has_loaded)
        page = self.window.pages["comparisons"]
        self.window.navigate_to("dashboard")
        self.window.navigate_to("comparisons")
        self.assertIs(self.window.pages["comparisons"], page)

    def test_run_creation_reconciles_loaded_comparisons_and_invalidates_results(self) -> None:
        self._add_run("Alpha")
        self._add_run("Beta")
        self.window.navigate_to("comparisons")
        page = self.window.comparisons

        for label in ("Alpha", "Beta"):
            row = next(index for index, subject in enumerate(page.available_model.rows()) if subject.label == label)
            page.available_table.selectRow(row)
            page.add_subject_button.click()
        selected_before = [
            str(page.selected_list.item(row).data(Qt.ItemDataRole.UserRole))
            for row in range(page.selected_list.count())
        ]
        self.assertEqual(len(selected_before), 2)
        page.compare_button.click()
        self.assertIsNotNone(page.current_result)

        new_run_id = self._add_run("Gamma")
        self.window._handle_run_created(new_run_id)

        self.assertIsNone(page.current_result)
        self.assertEqual(
            [
                str(page.selected_list.item(row).data(Qt.ItemDataRole.UserRole))
                for row in range(page.selected_list.count())
            ],
            selected_before,
        )
        self.assertIn("Gamma", [subject.label for subject in page.available_model.rows()])

    def test_saved_review_refreshes_runs_and_invalidates_comparison_results(self) -> None:
        run_id = self._add_run("Alpha")
        self._add_run("Beta")
        self.window.runs.refresh()
        self.window.navigate_to("comparisons")
        page = self.window.comparisons

        for label in ("Alpha", "Beta"):
            row = next(index for index, subject in enumerate(page.available_model.rows()) if subject.label == label)
            page.available_table.selectRow(row)
            page.add_subject_button.click()
        selected_before = [
            str(page.selected_list.item(row).data(Qt.ItemDataRole.UserRole))
            for row in range(page.selected_list.count())
        ]
        page.compare_button.click()
        self.assertIsNotNone(page.current_result)

        class FakeRunDetailsDialog(QObject):
            review_saved = Signal(int)

            def __init__(self, _context: GuiApplicationContext, saved_run_id: int, _parent: QWidget) -> None:
                super().__init__()
                self.saved_run_id = saved_run_id

            def exec(self) -> int:
                self.review_saved.emit(self.saved_run_id)
                return 0

        run_index = self.window.runs._proxy_index_for_run(run_id)
        self.assertTrue(run_index.isValid())
        with (
            patch("gui.views.runs.RunDetailsDialog", FakeRunDetailsDialog),
            patch.object(self.window.runs, "refresh", wraps=self.window.runs.refresh) as refresh_runs,
            patch.object(page, "refresh", wraps=page.refresh) as refresh_comparisons,
        ):
            self.window.runs._open_details(run_index)

        refresh_runs.assert_called_once()
        refresh_comparisons.assert_called_once()
        self.assertIsNone(page.current_result)
        self.assertEqual(
            [
                str(page.selected_list.item(row).data(Qt.ItemDataRole.UserRole))
                for row in range(page.selected_list.count())
            ],
            selected_before,
        )

    def test_successful_catalog_import_and_restore_events_refresh_only_loaded_comparisons(self) -> None:
        page = self.window.comparisons
        with patch.object(page, "refresh") as refresh:
            self.window._handle_import_completed("benchmark_run")
            refresh.assert_not_called()

            page._has_loaded = True
            self.window._handle_catalog_changed("session")
            self.window._handle_import_completed("benchmark_run")
            self.window._handle_import_completed("scoreboard")
            self.window._handle_hardware_import_completed(1)
            self.window._handle_archive_restore_succeeded("merge")

        self.assertEqual(refresh.call_count, 5)

    def test_close_closes_shared_context_cleanly(self) -> None:
        self.window.close()
        self.assertTrue(self.context._closed)


if __name__ == "__main__":
    unittest.main()

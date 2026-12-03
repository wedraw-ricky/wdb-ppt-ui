"""Contract tests for the readable-body gate in svg_quality_checker.

The gate exists because a deck can clear every per-value check and still ship a
step too small: the Executor writes body copy into a smaller declared slot, so
each size is "legal" while the text the audience reads sits below the confirmed
body. The 22-page 2026-09-16 lecture deck did exactly that -- 26px used 129
times against a locked body of 32px -- and the checker returned PASS.

Covers the two pure helpers only; the vendored geometry walk that feeds them is
untested by project convention (docs/rules/code-style.md §11).

Dependencies:
    None (standard library only)
"""
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parent.parent / ".claude/skills/ppt-master/scripts"
sys.path.insert(0, str(SCRIPTS))

import tempfile  # noqa: E402

from svg_quality_checker import (  # noqa: E402
    CHROME_BAND_RATIO,
    PT_PER_PX,
    READING_MIN_RUNS,
    SVGQualityChecker,
    effective_body_issue,
    reading_band_sizes,
)

CANVAS_H = 720.0  # PPT 16:9


class ReadingBand(unittest.TestCase):
    """Only text in the reading band counts; chrome is legitimately small."""

    def test_footer_and_head_are_excluded(self):
        band = CANVAS_H * CHROME_BAND_RATIO
        runs = [
            (18.0, band - 1),        # running head
            (18.0, CANVAS_H - 1),    # page number
            (26.0, 300.0),           # reading text
        ]
        self.assertEqual(reading_band_sizes(runs, CANVAS_H), {26.0: 1})

    def test_band_edges_are_inside(self):
        band = CANVAS_H * CHROME_BAND_RATIO
        runs = [(20.0, band), (20.0, CANVAS_H - band)]
        self.assertEqual(reading_band_sizes(runs, CANVAS_H), {20.0: 2})

    def test_nonpositive_size_ignored(self):
        self.assertEqual(reading_band_sizes([(0.0, 300.0)], CANVAS_H), {})

    def test_counts_accumulate_per_size(self):
        runs = [(26.0, 200.0), (26.0, 400.0), (32.0, 300.0)]
        self.assertEqual(reading_band_sizes(runs, CANVAS_H), {26.0: 2, 32.0: 1})


class EffectiveBody(unittest.TestCase):
    """The size the deck leans on must clear the size it confirmed."""

    def test_the_defect_that_shipped(self):
        # 2026-09-16 lecture deck: annotation (26px) carried the body copy.
        issue = effective_body_issue({26.0: 129, 32.0: 68, 20.0: 21}, 32.0)
        self.assertIsNotNone(issue)
        self.assertEqual(issue['effective_px'], 26.0)
        self.assertEqual(issue['count'], 129)
        self.assertEqual(issue['locked_px'], 32.0)
        self.assertEqual(issue['body_count'], 68)
        # What the audience actually reads, in the unit PowerPoint shows.
        self.assertAlmostEqual(issue['effective_px'] * PT_PER_PX, 19.5)

    def test_honouring_the_lock_passes(self):
        self.assertIsNone(effective_body_issue({32.0: 120, 26.0: 40}, 32.0))

    def test_larger_than_lock_passes(self):
        self.assertIsNone(effective_body_issue({40.0: 90}, 32.0))

    def test_tie_goes_to_the_larger_size(self):
        self.assertIsNone(effective_body_issue({26.0: 50, 32.0: 50}, 32.0))

    def test_no_lock_is_silent(self):
        self.assertIsNone(effective_body_issue({26.0: 129}, None))
        self.assertIsNone(effective_body_issue({26.0: 129}, 0.0))

    def test_no_reading_text_is_silent(self):
        self.assertIsNone(effective_body_issue({}, 32.0))

    def test_thin_evidence_is_silent(self):
        # A cover alone carries two small labels. That is not a deck verdict.
        self.assertIsNone(effective_body_issue({18.0: 2, 120.0: 1}, 32.0))
        self.assertIsNone(
            effective_body_issue({26.0: READING_MIN_RUNS - 1}, 32.0))

    def test_fires_at_the_evidence_threshold(self):
        issue = effective_body_issue({26.0: READING_MIN_RUNS}, 32.0)
        self.assertIsNotNone(issue)
        self.assertEqual(issue['count'], READING_MIN_RUNS)


SPEC_LOCK = """# Execution Lock

## canvas
- viewBox: 0 0 1280 720
- format: PPT 16:9

## typography
- font_family: Pretendard, "Malgun Gothic", sans-serif
- body: 32
- annotation: 26
"""


def _page(size: int, runs: int) -> str:
    lines = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1280" height="720" '
        'viewBox="0 0 1280 720">',
        '<rect x="0" y="0" width="1280" height="720" fill="#FFFFFF"/>',
    ]
    for i in range(runs):
        y = 120 + (i % 12) * 40
        lines.append(
            f'<text x="80" y="{y}" font-size="{size}" '
            f'font-family="Pretendard, &quot;Malgun Gothic&quot;, sans-serif">'
            f'본문 문장 {i}</text>')
    lines.append('</svg>')
    return "\n".join(lines)


class GateNeedsTheWholeDeck(unittest.TestCase):
    """The gate rules on a deck sweep, and stays silent on a fragment.

    Checking one page used to fail the whole deck off two labels; that is what
    this guards.
    """

    def _project(self, tmp: str) -> Path:
        root = Path(tmp)
        (root / "spec_lock.md").write_text(SPEC_LOCK, encoding="utf-8")
        out = root / "svg_output"
        out.mkdir()
        for n in (1, 2):
            (out / f"p0{n}.svg").write_text(_page(26, 12), encoding="utf-8")
        return root

    @staticmethod
    def _reading_errors(checker) -> list:
        checker._finalize_reading_size_gate()
        return [msg for sev, msg in checker._reading_size_issues
                if sev == 'error']

    def test_directory_sweep_rules(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            checker = SVGQualityChecker()
            checker.check_directory(str(root / "svg_output"))
            errors = self._reading_errors(checker)
            self.assertEqual(len(errors), 1, errors)
            self.assertIn("26px", errors[0])

    def test_single_file_stays_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            checker = SVGQualityChecker()
            checker.check_directory(str(root / "svg_output" / "p01.svg"))
            self.assertEqual(self._reading_errors(checker), [])

    def test_partial_pages_stays_silent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(tmp)
            checker = SVGQualityChecker()
            checker.check_directory(str(root / "svg_output"), pages="1")
            self.assertEqual(self._reading_errors(checker), [])


if __name__ == "__main__":
    unittest.main()

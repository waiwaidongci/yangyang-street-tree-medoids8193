import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from src.domain.contract import CalibrationInput


def test_correction_requires_a_meaningful_note_and_bounded_offsets():
    assert CalibrationInput(gauge_id="staff-a", previous_offset_mm=-5,
                            corrected_offset_mm=2, note="late check against bench staff").note
    with pytest.raises(Exception):
        CalibrationInput(gauge_id="staff-a", previous_offset_mm=0,
                         corrected_offset_mm=90, note="too far")
    with pytest.raises(Exception):
        CalibrationInput(gauge_id="staff-a", previous_offset_mm=0,
                         corrected_offset_mm=1, note="no")

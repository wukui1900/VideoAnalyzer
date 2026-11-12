from argparse import Namespace
from pathlib import Path
import runpy


def test_missing_panel_measurements_fail_instead_of_passing_budget():
    script=Path(__file__).resolve().parents[2]/'scripts/benchmark_gui_startup.py'
    check=runpy.run_path(str(script))['performance_checks']
    args=Namespace(max_show_ms=500,max_heartbeat_gap_ms=200,max_panel_open_ms=200,exercise_panels=True)
    row={'milestones_ms':{'show_requested':100,'first_window_paint':120},
         'max_heartbeat_gap_ms':50,'panel_exercises':[]}
    checks=check([row],args)
    assert all(c['passed'] for c in checks if c['actual_ms'] is not None)
    assert len([c for c in checks if not c['passed']])==8

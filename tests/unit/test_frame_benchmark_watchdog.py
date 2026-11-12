from pathlib import Path
import runpy
import sys

import psutil


def test_timeout_stops_gui_child_and_native_descendant(tmp_path):
    run_child=runpy.run_path(str(Path(__file__).resolve().parents[2]/'scripts/benchmark_gui_frames.py'))['run_child']
    pidfile=tmp_path/'decoder.pid'
    code=('import subprocess,sys,time; from pathlib import Path; '
          'p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"]); '
          'Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(30)')
    result,expired=run_child([sys.executable,'-c',code,str(pidfile)],timeout=2)
    assert expired and result.returncode!=0
    assert pidfile.exists(), 'The test must actually launch a decoder descendant'
    pid=int(pidfile.read_text())
    assert not psutil.pid_exists(pid) or psutil.Process(pid).status()==psutil.STATUS_ZOMBIE

"""Offline Qoder CLI entry backed by the shared daemon fixture."""
import runpy
from pathlib import Path

runpy.run_path(str(Path(__file__).with_name('stub_qoder_daemon.py')), run_name='__main__')

import importlib.util
from pathlib import Path
import sys
from types import ModuleType
import pytest


@pytest.fixture
def entry():
    spec=importlib.util.spec_from_file_location('analyzer_entry',Path(__file__).resolve().parents[2]/'analyze.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize('missing,message',[
    ('video_analyzer','找不到 VideoAnalyzer'),
    ('PySide6.QtWidgets','缺少 GUI 依赖'),
    ('pyqtgraph','缺少 GUI 依赖'),
    ('pydantic','缺少运行依赖'),
    ('video_analyzer.missing_internal','内部模块、版本或二进制导入错误'),
])
def test_entry_diagnoses_lazy_runtime_import_failure(entry,monkeypatch,capsys,missing,message):
    import os
    path=os.environ.get('PATH')
    app=ModuleType('video_analyzer.gui.app')
    def fail(_args):raise ModuleNotFoundError('No module named '+missing,name=missing)
    app.main=fail
    monkeypatch.setitem(sys.modules,'video_analyzer.gui.app',app)
    monkeypatch.setattr(sys,'argv',['analyze.py'])
    assert entry.main()==5
    error=capsys.readouterr().err
    assert message in error and sys.executable in error
    assert os.environ.get('PATH')==path
    if missing=='video_analyzer.missing_internal':assert 'Traceback' in error
    else:assert '-m' in error and 'pip' in error and '.[gui]' in error


def test_binary_import_error_is_not_reported_as_missing_dependency(entry,monkeypatch,capsys):
    app=ModuleType('video_analyzer.gui.app')
    def fail(_args):raise ImportError('DLL load failed',name='PySide6.QtWidgets')
    app.main=fail
    monkeypatch.setitem(sys.modules,'video_analyzer.gui.app',app)
    assert entry.main()==5
    error=capsys.readouterr().err
    assert '内部模块、版本或二进制导入错误' in error and 'DLL load failed' in error


def test_powershell_command_quotes_actual_interpreter(entry,monkeypatch):
    monkeypatch.setattr(sys,'executable',"C:/User's Tools/Python/python.exe")
    command=entry._python_command('-m','pip','install','-e','.[gui]',windows=True)
    assert command.startswith("& 'C:/User''s Tools/Python/python.exe'")
    assert "'.[gui]'" in command


def test_frozen_error_does_not_suggest_running_pip_on_executable(entry,monkeypatch,capsys):
    monkeypatch.setattr(sys,'frozen',True,raising=False)
    entry._report_import_error(ModuleNotFoundError('missing',name='PySide6'))
    error=capsys.readouterr().err
    assert '重新安装' in error and '-m pip' not in error

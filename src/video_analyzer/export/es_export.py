"""以有界缓冲导出已抽取 ES；失败或取消时保留已有目标文件。"""
from pathlib import Path
import tempfile


def export_es(es, out_path: Path, *, cancel=None) -> Path:
    out_path = Path(out_path)
    if cancel is not None:
        cancel.raise_if_cancelled()
    if es.data_path.resolve() == out_path.resolve():
        raise ValueError("导出目标不能覆盖会话正在使用的 ES 文件")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with es.data_path.open('rb') as source:
            with tempfile.NamedTemporaryFile(dir=out_path.parent, prefix='.va-export-', delete=False) as target:
                temporary = Path(target.name)
                while True:
                    if cancel is not None:
                        cancel.raise_if_cancelled()
                    data = source.read(1024 * 1024)
                    if not data:
                        break
                    target.write(data)
        if cancel is not None:
            cancel.raise_if_cancelled()
        temporary.replace(out_path)
        return out_path
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)

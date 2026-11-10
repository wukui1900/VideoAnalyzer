"""Versioned block-statistics snapshots; preserve existing targets on failure/cancel."""
import csv
import json
import os
from pathlib import Path
import tempfile


def export_block_statistics(report,path,*,cancel=None,protected_paths=()):
    path=Path(path)
    if path.suffix.lower() not in ('.json','.csv'):raise ValueError('请选择 .json 或 .csv')
    for source in protected_paths:
        source=Path(source)
        if path.resolve()==source.resolve() or (path.exists() and source.exists() and os.path.samefile(path,source)):
            raise ValueError('导出不能覆盖活动源文件或 ES')
    temporary=None
    try:
        path.parent.mkdir(parents=True,exist_ok=True)
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',newline='',dir=path.parent,
                                         prefix='.va-block-stats-',delete=False) as stream:
            temporary=Path(stream.name)
            if cancel is not None:cancel.raise_if_cancelled()
            if path.suffix.lower()=='.json':
                for chunk in json.JSONEncoder(ensure_ascii=False,allow_nan=False,indent=2).iterencode(report):
                    if cancel is not None:cancel.raise_if_cancelled()
                    stream.write(chunk)
            else:
                writer=csv.writer(stream)
                writer.writerow(['# metadata_json',json.dumps({k:v for k,v in report.items() if k!='groups'},ensure_ascii=False,allow_nan=False)])
                writer.writerow(['group','value','count','area','count_percent','area_percent'])
                for group,rows in report['groups'].items():
                    for row in rows:
                        if cancel is not None:cancel.raise_if_cancelled()
                        writer.writerow([group,*[row[key] for key in ('value','count','area','count_percent','area_percent')]])
        if cancel is not None:cancel.raise_if_cancelled()
        temporary.replace(path)
        return path
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)

import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import patch
from ship_index import (scan, connect, read_records, safe_path, list_categories,
                        rename_category, update_record, FIELDS)

def run():
    workspace = Path(__file__).resolve().parent / '.test-artifacts'
    workspace.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=workspace) as temporary:
        root = Path(temporary)
        original = root / '汽车滚装船' / '7000车位' / '测试项目'
        original.mkdir(parents=True)
        (original/'原件.txt').write_text('保留原件', encoding='utf-8')
        (root/'油轮').mkdir()
        (root/'_MEI123'/'假规格'/'不应索引').mkdir(parents=True)
        (root/'_internal'/'假规格'/'不应索引').mkdir(parents=True)
        assert scan(root)[:3] == (1,1,0)
        assert set(list_categories(root)) == {'汽车滚装船','油轮'}
        row = read_records(root)[0]
        values = ['7000车位','试验船厂','试验设计院','试验船东','来源文件']
        update_record(root, row['id'], values, tuple(row[key] for key in FIELDS))
        rename_category(root,'汽车滚装船','滚装船')
        assert not original.exists()
        updated = read_records(root)[0]
        assert updated['id'] == row['id'] and updated['yard']=='试验船厂'
        assert updated['category']=='滚装船'
        assert safe_path(root,updated['relative_path']).is_dir()
        assert scan(root)[:3] == (0,1,0)
        assert (root/'滚装船/7000车位/测试项目/原件.txt').read_text(encoding='utf-8')=='保留原件'
        try:
            rename_category(root,'滚装船','油轮')
            raise AssertionError('目标目录存在时应停止')
        except ValueError:
            pass
        # 模拟数据库写入失败，文件夹应自动回到原位置。
        with patch('ship_index.update_category_paths',side_effect=sqlite3.OperationalError('模拟写入失败')):
            try:
                rename_category(root,'滚装船','失败改名')
                raise AssertionError('应抛出保存错误')
            except sqlite3.OperationalError:
                pass
        assert (root/'滚装船').is_dir() and not (root/'失败改名').exists()
        assert read_records(root)[0]['category']=='滚装船'
        # 模拟改名成功后进程突然退出，下一次扫描恢复索引。
        db = connect(root)
        with db:
            db.execute('INSERT INTO pending_category_rename VALUES (1,?,?,?)',('resume','滚装船','恢复后的船型'))
        db.close()
        (root/'滚装船').rename(root/'恢复后的船型')
        assert scan(root)[:3] == (0,1,0)
        recovered = read_records(root)[0]
        assert recovered['id']==row['id'] and recovered['category']=='恢复后的船型'
        assert recovered['yard']=='试验船厂'
        db = connect(root)
        assert db.execute('SELECT count(*) FROM pending_category_rename').fetchone()[0]==0
        # 模拟尚未移动就退出，扫描清理操作记录并保留原状态。
        with db:
            db.execute('INSERT INTO pending_category_rename VALUES (1,?,?,?)',('cancel','恢复后的船型','未开始的改名'))
        db.close()
        assert scan(root)[:3] == (0,1,0)
        assert read_records(root)[0]['category']=='恢复后的船型'
    print('PASS: 任意船型扫描、技术目录排除、船型改名保留ID及四维、重名保护、写入失败回退、异常退出恢复')

if __name__ == '__main__':
    run()

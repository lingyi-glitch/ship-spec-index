"""针对重复扫描、迁移和字段保存的回归检查；只在临时副本操作。"""
import shutil
import tempfile
import os
import subprocess
from unittest.mock import MagicMock, patch
from pathlib import Path
from ship_index import scan, read_records, update_record, relocate, safe_path, matches, FIELDS, connect, open_folder, delete_missing_record

def run():
    test_directory = Path(__file__).resolve().parent / '.test-artifacts'
    test_directory.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='ship-test-', dir=test_directory) as temporary:
        root = Path(temporary) / '原库'
        folder = root / '集装箱船' / '3000TEU' / '项目 空格 & #'
        folder.mkdir(parents=True)
        assert scan(root)[:3] == (1, 1, 0)
        first = read_records(root)[0]
        update_record(root, first['id'], ['3000TEU', '测试船厂', '测试设计院', '测试船东', '原件第1页'],
                      tuple(first[key] for key in FIELDS))
        assert scan(root)[:3] == (0, 1, 0)
        saved = read_records(root)[0]
        assert saved['yard'] == '测试船厂'
        assert matches(saved, '3000TEU 测试船厂', {}, '全部船型', '全部记录')
        assert not matches(saved, '', {'owner':'不存在'}, '全部船型', '全部记录')
        try:
            update_record(root, first['id'], ['错误']*5, tuple(first[key] for key in FIELDS))
            raise AssertionError('未阻止过期表单')
        except ValueError:
            pass
        new_folder = folder.with_name('改名后')
        folder.rename(new_folder)
        assert scan(root)[:3] == (1, 1, 1)
        relocate(root, first['id'], new_folder)
        assert len(read_records(root)) == 1
        assert read_records(root)[0]['yard'] == '测试船厂'
        moved = Path(temporary) / '另一盘符模拟'
        shutil.copytree(root, moved)
        assert safe_path(moved, read_records(moved)[0]['relative_path']).is_dir()
        assert scan(moved)[:3] == (0, 1, 0)
        for path in ('../越界/a', 'C:/Windows/a', '_internal/规格/项目'):
            try:
                safe_path(root, path)
                raise AssertionError('未阻止越界')
            except ValueError:
                pass
        db = connect(root)
        backup = Path(temporary) / 'backup.sqlite'
        import sqlite3
        target = sqlite3.connect(backup)
        db.backup(target)
        assert target.execute('SELECT yard FROM records').fetchone()[0] == '测试船厂'
        target.close()
        db.close()
        record = read_records(root)[0]
        expected = tuple(record[key] for key in ('relative_path', *FIELDS))
        try:
            delete_missing_record(root, record['id'], expected)
            raise AssertionError('有效记录不应删除')
        except ValueError:
            pass
        new_folder.rmdir()
        scan(root)
        new_folder.mkdir()
        try:
            delete_missing_record(root, record['id'], expected)
            raise AssertionError('路径恢复后不应删除')
        except ValueError:
            pass
        new_folder.rmdir()
        assert delete_missing_record(root, record['id'], expected)
        assert not read_records(root)
        assert scan(root)[:3] == (0, 0, 0)
        assert not read_records(root)
        special = Path(r'X:\测试路径 空格 & #\规格\项目')
        runtime = Path(__file__).resolve().parent / '.test-artifacts'
        process = MagicMock()
        process.wait.return_value = 0
        with patch('ship_index.subprocess.Popen', return_value=process) as launch:
            open_folder(special)
            explorer = Path(os.environ['SystemRoot']) / 'explorer.exe'
            launch.assert_called_once_with([str(explorer), str(special)], shell=False)
        kernel = MagicMock()
        def read_dll_directory(size, buffer):
            buffer.value = r'X:\测试打包目录'
            return len(buffer.value)
        kernel.GetDllDirectoryW.side_effect = read_dll_directory
        kernel.SetDllDirectoryW.return_value = 1
        with patch('ship_index.sys.frozen', True, create=True), patch('ship_index.sys._MEIPASS', str(runtime), create=True), patch('ship_index.ctypes.WinDLL', return_value=kernel), patch('ship_index.subprocess.Popen', side_effect=PermissionError('拒绝访问')):
            try:
                open_folder(special)
                raise AssertionError('启动失败应保留错误')
            except PermissionError:
                pass
            assert kernel.SetDllDirectoryW.call_args_list[0].args == (None,)
            assert kernel.SetDllDirectoryW.call_args_list[-1].args == (r'X:\测试打包目录',)
        process.wait.return_value = 0xC0000142
        with patch('ship_index.subprocess.Popen', return_value=process):
            try:
                open_folder(special)
                raise AssertionError('资源管理器初始化失败应提示')
            except OSError as error:
                assert 'C0000142' in str(error)
    print('PASS: 重复扫描、跨字段搜索、分字段筛选、并发编辑冲突、改名重定位、整库迁移、越界路径、备份读回')
    print('PASS: Explorer独立路径参数、特殊字符、打包DLL路径还原及失败提示')
    print('PASS: 删除失效记录、阻止删除有效记录、路径恢复保护、删除后扫描不再出现')

if __name__ == '__main__':
    run()

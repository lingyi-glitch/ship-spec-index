"""使用隔离的本机目录模拟共享资料库，不接触实际业务目录。"""
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import ship_index as core
import shared_library as shared


class SharedLibraryTests(unittest.TestCase):
    def setUp(self):
        parent = Path(__file__).resolve().parent / '.test-artifacts'
        parent.mkdir(exist_ok=True)
        self.temporary = tempfile.TemporaryDirectory(dir=parent)
        self.base = Path(self.temporary.name)
        self.root = self.base / '共享资料'
        (self.root / '散货船/64000DWT级/测试资料').mkdir(parents=True)
        (self.root / '汽车滚装船/7000车位/测试汽车船').mkdir(parents=True)
        (self.root / '散货船/64000DWT级/测试资料/来源.txt').write_text('示例原件', encoding='utf-8')
        core.scan(self.root)
        row = core.read_records(self.root)[0]
        core.update_record(self.root, row['id'], ['64000DWT', '甲船厂', '乙设计院', '丙船东', '来源.txt'],
                           tuple(row[k] for k in core.FIELDS))
        self.legacy = core.read_records(self.root)
        self.sessions = []

    def tearDown(self):
        for session in self.sessions:
            session.close()
        self.temporary.cleanup()

    def session(self, role='maintainer', profile='owner', root=None):
        session = shared.LibrarySession(role, self.base / profile)
        self.sessions.append(session)
        session.bind(root or self.root)
        return session

    def change(self, session, yard):
        row = session.records()[0]
        values = [row[k] for k in core.FIELDS]
        values[1] = yard
        session.update(row['id'], values, tuple(row[k] for k in core.FIELDS))

    def tree(self):
        return {str(path.relative_to(self.root)): path.read_bytes() for path in self.root.rglob('*')
                if path.is_file() and path.name != shared.LOCK_NAME}

    def test_import_publish_two_viewers_and_readonly(self):
        owner = self.session()
        self.assertEqual(owner.records(), self.legacy)
        self.assertFalse(owner.index_directory.is_relative_to(self.root))
        manifest = owner.publish()
        before = self.tree()
        viewer = self.session('viewer', 'alice')
        other = self.session('viewer', 'bob')
        self.assertEqual(viewer.records(), owner.records())
        self.assertEqual(other.manifest['revision'], manifest['revision'])
        for attempt in (viewer.scan, viewer.publish, lambda: viewer.create_category('禁止创建'),
                        lambda: viewer.rename_category('散货船', '禁止改名')):
            with self.assertRaises(PermissionError):
                attempt()
        database = sqlite3.connect((viewer.index_directory / core.DB_NAME).as_uri() + '?mode=ro', uri=True)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                database.execute('DELETE FROM records')
        finally:
            database.close()
        self.assertEqual(self.tree(), before)
        self.change(owner, '新版船厂')
        self.assertNotEqual(viewer.records()[0]['yard'], '新版船厂')
        owner.publish()
        viewer.refresh()
        self.assertEqual(viewer.records()[0]['yard'], '新版船厂')
        self.assertNotEqual(other.records()[0]['yard'], '新版船厂')

    def test_exclusive_maintenance_across_processes(self):
        owner = self.session()
        code = ('import sys; from pathlib import Path; from shared_library import LibrarySession; '
                's=LibrarySession("maintainer",Path(sys.argv[2])); s.bind(Path(sys.argv[1]))')
        result = subprocess.run([sys.executable, '-c', code, str(self.root), str(self.base / 'second')],
                                cwd=Path(__file__).parent, capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('PermissionError', result.stderr)
        owner.close()
        other = self.session('maintainer', 'second')
        self.assertTrue(other.can_edit)

    def test_remembered_root_and_whole_library_move(self):
        owner = self.session()
        owner.publish()
        viewer = self.session('viewer', 'alice')
        expected = viewer.records()
        owner.close()
        moved = self.base / '另一个盘符对应位置'
        shutil.copytree(self.root, moved)
        other = self.session('viewer', 'alice', moved)
        self.assertEqual(other.records(), expected)
        restored = shared.LibrarySession('viewer', self.base / 'alice')
        self.sessions.append(restored)
        self.assertTrue(restored.restore())
        self.assertEqual(restored.root, moved)
        self.assertTrue(core.safe_path(restored.root, expected[0]['relative_path']).is_dir())
        # 发布文件里只保留三级相对目录，用户机器路径仅在个人设置中。
        self.assertTrue(all(not Path(row['relative_path']).is_absolute() for row in expected))

    def test_offline_and_damaged_publication_keep_cache(self):
        owner = self.session()
        owner.publish()
        viewer = self.session('viewer', 'alice')
        expected = viewer.records()
        owner.close()
        package = viewer.published_path
        good = package.read_bytes()
        package.write_bytes(b'not a zip')
        viewer.refresh()
        self.assertEqual(viewer.records(), expected)
        self.assertIn('缓存', viewer.message)
        package.write_bytes(good)
        self.root.rename(self.base / '断线后的盘')
        restored = shared.LibrarySession('viewer', self.base / 'alice')
        self.sessions.append(restored)
        self.assertTrue(restored.restore())
        self.assertEqual(restored.records(), expected)
        self.assertIn('缓存', restored.message)

    def test_unpublished_library_has_empty_view(self):
        self.session()
        viewer = self.session('viewer', 'alice')
        self.assertEqual(viewer.records(), [])
        self.assertIn('尚未发布', viewer.message)

    def test_failed_publication_preserves_previous_and_allows_retry(self):
        owner = self.session()
        owner.publish()
        before = owner.published_path.read_bytes()
        self.change(owner, '发布失败后的草稿')
        real_replace = os.replace
        def fail_publication(source, target):
            if Path(target) == owner.published_path:
                raise PermissionError('模拟共享盘拒绝写入')
            return real_replace(source, target)
        with patch('shared_library.os.replace', side_effect=fail_publication):
            with self.assertRaises(PermissionError):
                owner.publish()
        self.assertEqual(owner.published_path.read_bytes(), before)
        self.assertEqual(owner._state()['dirty'], '1')
        self.change(owner, '重试发布后的船厂')
        owner.publish()
        viewer = self.session('viewer', 'alice')
        self.assertEqual(viewer.records()[0]['yard'], '重试发布后的船厂')

    def test_publication_crash_reconciles_revision(self):
        owner = self.session()
        owner.publish()
        self.change(owner, '已发布但未记账')
        save_state = owner._set_state
        def crash(**values):
            if values.get('dirty') == '0':
                raise OSError('模拟发布成功后进程退出')
            return save_state(**values)
        with patch.object(owner, '_set_state', side_effect=crash):
            with self.assertRaises(OSError):
                owner.publish()
        pending = owner._state()['pending_revision']
        owner.close()
        reopened = self.session()
        self.assertEqual(reopened._state()['base_revision'], pending)
        self.assertEqual(reopened._state()['dirty'], '0')
        self.assertEqual(reopened.records()[0]['yard'], '已发布但未记账')

    def test_conflicting_drafts_are_preserved(self):
        owner = self.session()
        owner.publish()
        self.change(owner, '本机尚未发布')
        owner.close()
        replacement = self.session('maintainer', 'replacement')
        self.change(replacement, '其他电脑已发布')
        replacement.publish()
        replacement.close()
        with self.assertRaisesRegex(ValueError, '未发布修改'):
            self.session()
        self.assertEqual(owner.records()[0]['yard'], '本机尚未发布')

    def test_no_sqlite_connection_to_shared_files(self):
        opened = []
        real_connect = sqlite3.connect
        def local_only(database, *args, **kwargs):
            opened.append(str(database))
            self.assertNotIn(self.root.as_posix(), str(database).replace('\\', '/'))
            return real_connect(database, *args, **kwargs)
        with patch('sqlite3.connect', side_effect=local_only):
            owner = self.session()
            owner.scan()
            owner.backup(self.root / '普通文件形式的备份.sqlite')
            owner.publish()
            viewer = self.session('viewer', 'alice')
            viewer.refresh()
            viewer.records()
        self.assertTrue(opened)

    def test_lock_permission_denied_is_clear(self):
        with patch('shared_library.os.open', side_effect=PermissionError('denied')):
            with self.assertRaisesRegex(PermissionError, '修改权限'):
                shared.MaintenanceLease(self.root / '维护占用.lock')

    def test_lost_maintenance_handle_stops_modification(self):
        owner = self.session()
        owner.publish()
        records = owner.records()
        package = owner.published_path.read_bytes()
        owner.lease.close()
        with self.assertRaises(PermissionError):
            self.change(owner, '不应写入')
        with self.assertRaises(PermissionError):
            owner.publish()
        self.assertEqual(owner.records(), records)
        self.assertEqual(owner.published_path.read_bytes(), package)


if __name__ == '__main__':
    unittest.main(verbosity=2)

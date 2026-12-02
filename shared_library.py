"""本机维护、共享发布及个人只读缓存。共享盘仅存普通发布文件。"""
import hashlib
import json
import msvcrt
import os
import shutil
import sqlite3
import tempfile
import time
import uuid
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED, BadZipFile
import ship_index as core

PUBLIC_DIRECTORY = '.索引发布'
MARKER = '资料库标识.json'
PUBLICATION = '查询索引.zip'
LOCK_NAME = '维护占用.lock'
FORMAT = 1


def default_state_directory():
    return Path(os.environ.get('LOCALAPPDATA', Path.home() / 'AppData' / 'Local')) / '它船规格索引'


def atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix='.write-', dir=path.parent)
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        if Path(name).exists():
            Path(name).unlink()


def file_hash(path):
    result = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


def read_marker(root):
    marker = root / PUBLIC_DIRECTORY / MARKER
    data = json.loads(marker.read_text(encoding='utf-8'))
    if data.get('format') != FORMAT:
        raise ValueError('资料库标识版本不兼容，请使用配套程序。')
    data['library_id'] = str(uuid.UUID(data['library_id']))
    return data


def validate_database(path):
    db = sqlite3.connect(path.resolve().as_uri() + '?mode=ro', uri=True)
    try:
        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
            raise ValueError('索引文件校验未通过，请重新发布或选择备份。')
        if db.execute('PRAGMA user_version').fetchone()[0] not in (0, 1, 2):
            raise ValueError('索引文件版本较新，请更新程序。')
        for (relative,) in db.execute('SELECT relative_path FROM records'):
            parts = Path(relative).parts
            if Path(relative).is_absolute() or len(parts) != 3 or '..' in parts:
                raise ValueError('查询索引包含无效的资料相对路径。')
            core.validate_category_name(parts[0])
    finally:
        db.close()


class MaintenanceLease:
    """SMB支持的文件区间锁，进程结束时由系统释放。"""
    def __init__(self, path):
        self.descriptor = None
        try:
            descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        except OSError as error:
            raise PermissionError('维护端需要对索引发布目录有修改权限，请联系共享盘管理员。') from error
        try:
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_NBLCK, 1)
            self.descriptor = descriptor
            self.check()
        except OSError:
            os.close(descriptor)
            self.descriptor = None
            raise PermissionError('维护端无法取得维护权限。请确认另一份维护端已关闭，且当前账号对索引发布目录有修改权限。')

    def check(self):
        if self.descriptor is None:
            raise PermissionError('维护占用已释放，请重新选择资料库。')
        try:
            os.lseek(self.descriptor, 0, os.SEEK_SET)
            os.write(self.descriptor, b'1')
            os.fsync(self.descriptor)
        except OSError as error:
            raise PermissionError('维护连接已中断，请重新选择资料库后再修改或发布。') from error

    def close(self):
        if self.descriptor is not None:
            try:
                os.lseek(self.descriptor, 0, os.SEEK_SET)
                msvcrt.locking(self.descriptor, msvcrt.LK_UNLCK, 1)
            except OSError:
                pass  # 断网后仍须关闭本机句柄，系统负责回收占用。
            finally:
                os.close(self.descriptor)
                self.descriptor = None


class LibrarySession:
    def __init__(self, role='viewer', state_directory=None):
        if role not in ('maintainer', 'viewer'):
            raise ValueError('未知使用模式')
        self.role = role
        self.state_directory = Path(state_directory or default_state_directory()).resolve()
        self.state_directory.mkdir(parents=True, exist_ok=True)
        self.preference_path = self.state_directory / ('设置-' + role + '.json')
        self.root = None
        self.library_id = None
        self.index_directory = None
        self.manifest = {}
        self.lease = None
        self.message = '请先选择资料库'

    @property
    def can_edit(self):
        return self.role == 'maintainer' and self.root is not None and self.lease is not None

    @property
    def published_path(self):
        return self.root / PUBLIC_DIRECTORY / PUBLICATION

    def _connect(self):
        return core.connect(self.root, self.index_directory)

    def _state(self):
        db = self._connect()
        try:
            db.execute('CREATE TABLE IF NOT EXISTS desktop_state (name TEXT PRIMARY KEY, value TEXT NOT NULL)')
            defaults = {'base_revision': '', 'dirty': '0', 'pending_revision': ''}
            with db:
                for name, value in defaults.items():
                    db.execute('INSERT OR IGNORE INTO desktop_state VALUES (?,?)', (name, value))
            return dict(db.execute('SELECT name,value FROM desktop_state').fetchall())
        finally:
            db.close()

    def _set_state(self, **values):
        db = self._connect()
        try:
            with db:
                for name, value in values.items():
                    db.execute('INSERT OR REPLACE INTO desktop_state VALUES (?,?)', (name, str(value)))
        finally:
            db.close()

    def _save_preferences(self):
        atomic_json(self.preference_path, {'root': str(self.root), 'library_id': self.library_id})

    def restore(self):
        if not self.preference_path.exists():
            return False
        preferences = json.loads(self.preference_path.read_text(encoding='utf-8'))
        try:
            marker = read_marker(Path(preferences['root']))
            if marker['library_id'] != preferences['library_id']:
                raise ValueError('记住的位置现已对应另一个资料库，请重新选择。')
            self.bind(Path(preferences['root']))
        except OSError:
            if self.role != 'viewer':
                raise
            library_id = str(uuid.UUID(preferences['library_id']))
            cached = self._latest_cache(library_id)
            if cached is None:
                raise
            self.root = Path(preferences['root'])
            self.library_id = library_id
            self.index_directory, self.manifest = cached
            self.message = '共享盘暂不可用，正在使用本机缓存'
        return True

    def bind(self, root):
        root = Path(root).resolve()
        if self.root is not None and root == self.root and self.can_edit:
            return
        self.close()
        self.root = None
        self.index_directory = None
        self.manifest = {}
        lease = None
        try:
            if self.role == 'maintainer':
                if not root.is_dir():
                    raise FileNotFoundError('所选资料库目录暂不可用，请检查映射盘连接。')
                public_directory = root / PUBLIC_DIRECTORY
                public_directory.mkdir(exist_ok=True)
                if public_directory.is_symlink() or public_directory.is_junction():
                    raise ValueError('索引发布目录应直接保存在所选资料库内。')
                lease = MaintenanceLease(public_directory / LOCK_NAME)
                if not (public_directory / MARKER).exists():
                    atomic_json(public_directory / MARKER, {'format': FORMAT, 'library_id': str(uuid.uuid4())})
            marker = read_marker(root)
            self.root = root
            self.library_id = marker['library_id']
            self.lease = lease
            if self.role == 'maintainer':
                self._bind_maintenance()
            else:
                self.refresh()
            self._save_preferences()
        except Exception:
            if lease is not None:
                lease.close()
            self.lease = None
            self.root = None
            self.index_directory = None
            raise

    def _bind_maintenance(self):
        directory = self.state_directory / '维护工作区' / self.library_id
        directory.mkdir(parents=True, exist_ok=True)
        self.index_directory = directory
        working = directory / core.DB_NAME
        if not working.exists():
            if self.published_path.exists():
                cached, manifest = self._download_publication()
                shutil.copyfile(cached / core.DB_NAME, working)
                self.manifest = manifest
                self._state()
                self._set_state(base_revision=manifest['revision'], dirty='0', pending_revision='')
            elif (self.root / core.DB_NAME).exists():
                # 旧版索引先完整复制到本机，验证后才作为工作索引。
                temporary = directory / ('import-' + uuid.uuid4().hex + '.sqlite')
                try:
                    shutil.copyfile(self.root / core.DB_NAME, temporary)
                    validate_database(temporary)
                    os.replace(temporary, working)
                finally:
                    if temporary.exists():
                        temporary.unlink()
        self._state()
        if self.published_path.exists():
            cached, manifest = self._download_publication()
            state = self._state()
            if state['pending_revision'] == manifest['revision']:
                self._set_state(base_revision=manifest['revision'], dirty='0', pending_revision='')
            elif state['base_revision'] != manifest['revision']:
                if state['dirty'] == '1':
                    raise ValueError('本机有未发布修改，共享查询版也已更新。请先备份本机维护索引并核对版本。\n' + str(working))
                shutil.copyfile(cached / core.DB_NAME, working)
                self._state()
                self._set_state(base_revision=manifest['revision'], dirty='0', pending_revision='')
            self.manifest = manifest
        self.message = '维护索引保存在本机，修改后请发布查询版'

    def _latest_cache(self, library_id):
        current = self.state_directory / '查询缓存' / library_id / '当前版本.json'
        if not current.exists():
            return None
        record = json.loads(current.read_text(encoding='utf-8'))
        revision = str(uuid.UUID(record['revision']))
        directory = current.parent / revision
        manifest = json.loads((directory / 'manifest.json').read_text(encoding='utf-8'))
        if manifest['library_id'] != library_id or manifest['revision'] != revision:
            raise ValueError('本机查询缓存标识不一致，请更新查询索引。')
        if file_hash(directory / core.DB_NAME) != manifest['sha256']:
            raise ValueError('本机查询缓存校验失败，请重新更新查询索引。')
        validate_database(directory / core.DB_NAME)
        return directory, manifest

    def _download_publication(self):
        cache_root = self.state_directory / '查询缓存' / self.library_id
        cache_root.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='download-', dir=cache_root) as temporary:
            temporary = Path(temporary)
            package = temporary / 'published.zip'
            shutil.copyfile(self.published_path, package)
            with ZipFile(package) as archive:
                manifest = json.loads(archive.read('manifest.json'))
                if manifest.get('format') != FORMAT or manifest.get('library_id') != self.library_id:
                    raise ValueError('所选目录的查询索引与资料库标识不匹配。')
                revision = str(uuid.UUID(manifest['revision']))
                index = temporary / core.DB_NAME
                with archive.open('index.sqlite') as source, index.open('wb') as target:
                    shutil.copyfileobj(source, target)
            if file_hash(index) != manifest['sha256']:
                raise ValueError('查询索引传输校验未通过，请稍后重试。')
            validate_database(index)
            for category in manifest.get('categories', []):
                core.validate_category_name(category)
            destination = cache_root / revision
            if not destination.exists():
                staging = cache_root / ('install-' + uuid.uuid4().hex)
                staging.mkdir()
                try:
                    shutil.copyfile(index, staging / core.DB_NAME)
                    atomic_json(staging / 'manifest.json', manifest)
                    try:
                        staging.rename(destination)
                    except OSError:
                        if not destination.is_dir():
                            raise
                finally:
                    if staging.exists():
                        shutil.rmtree(staging)
            existing = destination / core.DB_NAME
            if file_hash(existing) != manifest['sha256']:
                raise ValueError('本机缓存版本校验失败，请联系维护者。')
            atomic_json(cache_root / '当前版本.json', {'revision': revision})
            return destination, manifest

    def refresh(self):
        if self.role == 'maintainer':
            return self.scan()
        if self.root is None:
            return []
        try:
            directory, manifest = self._download_publication()
            self.index_directory = directory
            self.manifest = manifest
            self.message = '查询版发布时间 ' + manifest['published_at']
        except (OSError, ValueError, KeyError, BadZipFile, sqlite3.Error) as error:
            cached = self._latest_cache(self.library_id)
            if cached is None:
                if isinstance(error, FileNotFoundError):
                    self.message = '维护者尚未发布查询索引，请稍后点击“更新查询索引”'
                    return []
                raise
            self.index_directory, self.manifest = cached
            self.message = '更新暂未完成，继续显示本机缓存（' + self.manifest['published_at'] + '）'
        return self.records()

    def records(self):
        if self.index_directory is None:
            return []
        return core.read_records(self.root, self.index_directory, readonly=True)

    def categories(self):
        if self.root is None:
            return []
        if self.role == 'viewer':
            return self.manifest.get('categories', [])
        try:
            return core.list_categories(self.root)
        except OSError:
            return self.manifest.get('categories', [])

    def ensure_editor(self):
        if not self.can_edit:
            raise PermissionError('查询端仅支持搜索和打开资料。维护操作请使用有发布权限的维护端。')
        self.lease.check()
        state = self._state()
        if state['pending_revision']:
            if self.published_path.exists():
                _, manifest = self._download_publication()
                if manifest['revision'] == state['pending_revision']:
                    self._set_state(base_revision=manifest['revision'], pending_revision='')
                else:
                    self._set_state(pending_revision='')
            else:
                self._set_state(pending_revision='')
        self._set_state(dirty='1')

    def scan(self):
        self.ensure_editor()
        return core.scan(self.root, self.index_directory)

    def update(self, record_id, values, previous):
        self.ensure_editor()
        core.update_record(self.root, record_id, values, previous, self.index_directory)

    def delete(self, record_id, previous):
        self.ensure_editor()
        return core.delete_missing_record(self.root, record_id, previous, self.index_directory)

    def relocate(self, record_id, target):
        self.ensure_editor()
        core.relocate(self.root, record_id, target, self.index_directory)

    def create_category(self, name):
        self.ensure_editor()
        core.category_path(self.root, name).mkdir()

    def rename_category(self, old_name, new_name):
        self.ensure_editor()
        core.rename_category(self.root, old_name, new_name, self.index_directory)

    def backup(self, path):
        if self.index_directory is None:
            raise ValueError('当前尚无索引可以备份。')
        path = Path(path)
        if path.resolve() == (self.index_directory / core.DB_NAME).resolve():
            raise ValueError('备份应保存为另外一个文件。')
        # 即使备份目的地在共享盘上，SQLite 也仅访问本机临时文件。
        with tempfile.TemporaryDirectory(prefix='backup-', dir=self.index_directory) as temporary:
            snapshot = Path(temporary) / 'index.sqlite'
            source = sqlite3.connect((self.index_directory / core.DB_NAME).resolve().as_uri() + '?mode=ro', uri=True)
            target = sqlite3.connect(snapshot)
            try:
                source.backup(target)
            finally:
                source.close()
                target.close()
            staging = path.with_name('.backup-' + uuid.uuid4().hex + '.tmp')
            try:
                with snapshot.open('rb') as reader, staging.open('xb') as writer:
                    shutil.copyfileobj(reader, writer)
                    writer.flush()
                    os.fsync(writer.fileno())
                os.replace(staging, path)
            finally:
                if staging.exists():
                    staging.unlink()

    def publish(self):
        self.ensure_editor()
        db = self._connect()
        try:
            core.recover_category_rename(self.root, db)
        finally:
            db.close()
        state = self._state()
        remote_revision = ''
        if self.published_path.exists():
            _, remote = self._download_publication()
            remote_revision = remote['revision']
        if remote_revision != state['base_revision']:
            raise ValueError('共享查询版已被更新，本次发布已停止。请备份本机索引并重新选择资料库核对版本。')
        revision = str(uuid.uuid4())
        self._set_state(pending_revision=revision)
        with tempfile.TemporaryDirectory(prefix='publish-', dir=self.index_directory) as temporary:
            temporary = Path(temporary)
            snapshot = temporary / core.DB_NAME
            self.backup(snapshot)
            validate_database(snapshot)
            manifest = {'format': FORMAT, 'library_id': self.library_id, 'revision': revision,
                        'published_at': core.now(), 'categories': self.categories(), 'sha256': file_hash(snapshot)}
            package = temporary / PUBLICATION
            with ZipFile(package, 'w', ZIP_DEFLATED) as archive:
                archive.write(snapshot, 'index.sqlite')
                archive.writestr('manifest.json', json.dumps(manifest, ensure_ascii=False))
            staging = self.published_path.with_name('.publish-' + uuid.uuid4().hex + '.tmp')
            try:
                self.lease.check()
                with package.open('rb') as source, staging.open('xb') as target:
                    shutil.copyfileobj(source, target)
                    target.flush()
                    os.fsync(target.fileno())
                for attempt in range(10):
                    try:
                        self.lease.check()
                        os.replace(staging, self.published_path)
                        break
                    except OSError as error:
                        if getattr(error, 'winerror', None) not in (32, 33) or attempt == 9:
                            raise
                        time.sleep(0.2)
            finally:
                if staging.exists():
                    staging.unlink()
        self._set_state(base_revision=revision, dirty='0', pending_revision='')
        self.manifest = manifest
        self.message = '已发布查询版 ' + manifest['published_at']
        return manifest

    def close(self):
        if self.lease is not None:
            self.lease.close()
            self.lease = None

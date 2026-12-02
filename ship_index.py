"""它船规格本地目录索引。仅索引与编辑元数据，资料由使用人员归档。"""
import os
import ctypes
import queue
import sqlite3
import subprocess
import sys
import threading
import uuid
from datetime import datetime
from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

DB_NAME = '它船规格索引.sqlite'
FIELDS = ('specification', 'yard', 'designer', 'owner', 'notes')
LABELS = ('船型规格', '船厂', '设计单位', '船东', '来源与备注')


def running_low_integrity():
    """读取本进程的完整性级别，识别继承的受限执行标签。"""
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32')
    security = ctypes.WinDLL('advapi32')
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    security.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    security.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    security.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    security.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    security.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    security.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    token = wintypes.HANDLE()
    if not security.OpenProcessToken(kernel.GetCurrentProcess(), 8, ctypes.byref(token)):
        return False
    try:
        buffer = ctypes.create_string_buffer(1024)
        length = wintypes.DWORD()
        if not security.GetTokenInformation(token, 25, buffer, len(buffer), ctypes.byref(length)):
            return False
        sid = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p)).contents.value
        count = security.GetSidSubAuthorityCount(sid).contents.value
        return security.GetSidSubAuthority(sid, count - 1).contents.value < 0x2000
    finally:
        kernel.CloseHandle(token)


def open_folder(target):
    """按独立路径参数打开 Explorer，并隔离打包运行环境。"""
    explorer = Path(os.environ['SystemRoot']) / 'explorer.exe'
    kernel = None
    previous_directory = ''
    if getattr(sys, 'frozen', False):
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.GetDllDirectoryW.argtypes = [ctypes.c_uint, ctypes.c_wchar_p]
        kernel.GetDllDirectoryW.restype = ctypes.c_uint
        kernel.SetDllDirectoryW.argtypes = [ctypes.c_wchar_p]
        kernel.SetDllDirectoryW.restype = ctypes.c_int
        buffer = ctypes.create_unicode_buffer(32768)
        length = kernel.GetDllDirectoryW(len(buffer), buffer)
        if length >= len(buffer):
            raise OSError('无法读取程序运行环境，请重新启动索引程序。')
        previous_directory = buffer.value
        if not kernel.SetDllDirectoryW(None):
            raise ctypes.WinError(ctypes.get_last_error())
    try:
        # 使用完整程序路径和独立参数，目录名中的空格及特殊字符均作为路径传递。
        process = subprocess.Popen([str(explorer), str(target)], shell=False)
    finally:
        if kernel is not None:
            kernel.SetDllDirectoryW(previous_directory or None)
    try:
        returncode = process.wait(timeout=1)
    except subprocess.TimeoutExpired:
        return
    if returncode & 0x80000000:
        raise OSError(f'Windows资源管理器启动失败（0x{returncode & 0xffffffff:08X}）。')


def now():
    return datetime.now().isoformat(timespec='seconds')


def validate_category_name(name):
    if (not name or name.strip() != name or name.endswith('.') or name.startswith('.')
            or any(character in name for character in '<>:"/\\|?*')
            or name.startswith('_MEI') or name in ('_internal', '__pycache__', '全部船型')
            or name.split('.')[0].upper() in ('CON', 'PRN', 'AUX', 'NUL',
                *(f'COM{i}' for i in range(1, 10)), *(f'LPT{i}' for i in range(1, 10)))):
        raise ValueError('请输入有效的船型名称，例如“油轮”或“汽车滚装船”。')


def category_path(root, name):
    validate_category_name(name)
    path = root / name
    if path.is_symlink() or path.is_junction() or path.resolve().parent != root.resolve():
        raise ValueError('船型目录应直接位于资料库根目录内。')
    return path


def list_categories(root):
    categories = []
    for directory in sorted(root.iterdir()):
        if not directory.is_dir():
            continue
        try:
            validate_category_name(directory.name)
        except ValueError:
            continue
        if getattr(directory.stat(follow_symlinks=False), 'st_file_attributes', 0) & 6:
            continue
        categories.append(directory.name)
    return categories


def safe_path(root, relative):
    """拒绝越出资料根目录的路径和指向库外的链接。"""
    path = Path(relative)
    if path.is_absolute() or '..' in path.parts or len(path.parts) != 3:
        raise ValueError('资料路径必须是库内的三级目录。')
    validate_category_name(path.parts[0])
    target = (root / path).resolve()
    if not target.is_relative_to(root.resolve()):
        raise ValueError('该路径指向资料库以外。')
    return target


def connect(root, index_directory=None):
    db = sqlite3.connect((index_directory or root) / DB_NAME, timeout=5)
    db.row_factory = sqlite3.Row
    version = db.execute('PRAGMA user_version').fetchone()[0]
    if version not in (0, 1, 2):
        db.close()
        raise ValueError('索引版本较新，请使用配套新版程序。')
    db.execute('''CREATE TABLE IF NOT EXISTS records (
        id TEXT PRIMARY KEY,
        relative_path TEXT NOT NULL UNIQUE COLLATE NOCASE,
        category TEXT NOT NULL, raw_spec TEXT NOT NULL, folder_name TEXT NOT NULL,
        specification TEXT NOT NULL DEFAULT '', yard TEXT NOT NULL DEFAULT '',
        designer TEXT NOT NULL DEFAULT '', owner TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '', missing INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS pending_category_rename (
        id INTEGER PRIMARY KEY CHECK (id=1), operation_id TEXT NOT NULL,
        old_name TEXT NOT NULL, new_name TEXT NOT NULL)''')
    db.execute('PRAGMA user_version=2')
    db.commit()
    return db


def collect_directories(root):
    """完整读完后才提交扫描，权限错误不能被解释为目录消失。"""
    found = []
    warnings = []
    for category in list_categories(root):
        first = root / category
        if not first.exists():
            continue
        if not first.is_dir() or first.is_symlink() or first.is_junction():
            warnings.append(f'{category} 为链接或非目录，未扫描。')
            continue
        for second in sorted(first.iterdir()):
            if not second.is_dir():
                continue
            if second.is_symlink() or second.is_junction():
                warnings.append(f'{second.name} 为链接，未扫描。')
                continue
            for third in sorted(second.iterdir()):
                if not third.is_dir():
                    continue
                if third.is_symlink() or third.is_junction():
                    warnings.append(f'{third.name} 为链接，未扫描。')
                    continue
                relative = third.relative_to(root).as_posix()
                safe_path(root, relative)
                found.append((relative, category, second.name, third.name))
    return found, warnings


def scan(root, index_directory=None):
    db = connect(root, index_directory)
    try:
        recover_category_rename(root, db)
        db.execute('BEGIN IMMEDIATE')
        found, warnings = collect_directories(root)
        with db:
            db.execute('UPDATE records SET missing=1')
            added = 0
            for relative, category, raw_spec, name in found:
                cursor = db.execute('''INSERT OR IGNORE INTO records
                    (id,relative_path,category,raw_spec,folder_name,specification,created_at,updated_at)
                    VALUES (?,?,?,?,?,?,?,?)''',
                    (str(uuid.uuid4()), relative, category, raw_spec, name, raw_spec, now(), now()))
                added += cursor.rowcount
                db.execute('UPDATE records SET missing=0 WHERE relative_path=?', (relative,))
            missing = db.execute('SELECT count(*) FROM records WHERE missing=1').fetchone()[0]
        return added, len(found), missing, warnings
    finally:
        db.close()


def update_category_paths(db, old_name, new_name):
    for record in db.execute('SELECT id, relative_path FROM records').fetchall():
        parts = Path(record['relative_path']).parts
        if parts[0].casefold() == old_name.casefold():
            relative = Path(new_name, *parts[1:]).as_posix()
            db.execute('UPDATE records SET relative_path=?,category=?,updated_at=? WHERE id=?',
                       (relative, new_name, now(), record['id']))


def recover_category_rename(root, db):
    db.execute('BEGIN IMMEDIATE')
    try:
        pending = db.execute('SELECT * FROM pending_category_rename WHERE id=1').fetchone()
        if pending:
            source = category_path(root, pending['old_name'])
            target = category_path(root, pending['new_name'])
            if not source.exists() and target.is_dir():
                update_category_paths(db, pending['old_name'], pending['new_name'])
            elif not (source.is_dir() and not target.exists()):
                raise ValueError('上次船型改名未完成，请核对这两个目录：'
                                 f'{pending["old_name"]}、{pending["new_name"]}')
            db.execute('DELETE FROM pending_category_rename WHERE id=1')
        db.commit()
    except Exception:
        db.rollback()
        raise


def rename_category(root, old_name, new_name, index_directory=None):
    source = category_path(root, old_name)
    target = category_path(root, new_name)
    if old_name.casefold() == new_name.casefold():
        raise ValueError('请输入与原名称不同的新船型名称。')
    if not source.is_dir():
        raise ValueError('原船型目录已经不存在，请刷新后重试。')
    if target.exists():
        raise ValueError('目标名称已存在，请先核对目录或使用其它名称。')
    db = connect(root, index_directory)
    moved = False
    operation_id = str(uuid.uuid4())
    try:
        recover_category_rename(root, db)
        with db:
            db.execute('INSERT INTO pending_category_rename VALUES (1,?,?,?)',
                       (operation_id, old_name, new_name))
        db.execute('BEGIN IMMEDIATE')
        pending = db.execute('SELECT operation_id FROM pending_category_rename WHERE id=1').fetchone()
        if not pending or pending['operation_id'] != operation_id:
            raise ValueError('目录状态已被另一窗口更新，请重试。')
        if target.exists():
            raise ValueError('目标名称已存在，请核对目录。')
        source.rename(target)
        moved = True
        update_category_paths(db, old_name, new_name)
        db.execute('DELETE FROM pending_category_rename WHERE id=1')
        db.commit()
    except Exception:
        db.rollback()
        if moved:
            target.rename(source)
        with db:
            db.execute('DELETE FROM pending_category_rename WHERE operation_id=?', (operation_id,))
        raise
    finally:
        db.close()


def read_records(root, index_directory=None, readonly=False):
    if readonly:
        database = (index_directory or root) / DB_NAME
        db = sqlite3.connect(database.resolve().as_uri() + '?mode=ro', uri=True)
        db.row_factory = sqlite3.Row
    else:
        db = connect(root, index_directory)
    try:
        return [dict(row) for row in db.execute('SELECT * FROM records ORDER BY category,raw_spec,folder_name')]
    finally:
        db.close()


def delete_missing_record(root, record_id, expected_values, index_directory=None):
    db = connect(root, index_directory)
    try:
        db.execute('BEGIN IMMEDIATE')
        record = db.execute('SELECT * FROM records WHERE id=?', (record_id,)).fetchone()
        if record is None:
            return False
        if tuple(record[key] for key in ('relative_path', *FIELDS)) != expected_values:
            raise ValueError('该记录已被更新，请重新查看并确认。')
        if not record['missing']:
            raise ValueError('请先扫描确认该条记录的路径已经失效。')
        target = safe_path(root, record['relative_path'])
        try:
            target.stat()
        except FileNotFoundError:
            pass
        else:
            raise ValueError('当前路径已经存在，请重新扫描后核对记录。')
        db.execute('DELETE FROM records WHERE id=?', (record_id,))
        db.commit()
        return True
    finally:
        db.close()


def matches(record, keyword, filters, category, state):
    haystack = ' '.join(str(record.get(key, '')) for key in
                        (*FIELDS, 'category', 'raw_spec', 'folder_name', 'relative_path')).casefold()
    if not all(word in haystack for word in keyword.casefold().split()):
        return False
    if any(value.casefold() not in record[key].casefold() for key, value in filters.items()):
        return False
    if category != '全部船型' and record['category'] != category:
        return False
    if state == '路径失效' and not record['missing']:
        return False
    if state == '信息待补' and all(record[key].strip() for key in FIELDS[:4]):
        return False
    return True


def update_record(root, record_id, values, previous_updated, index_directory=None):
    db = connect(root, index_directory)
    try:
        with db:
            # 精确比较原字段，支持多个窗口时阻止覆盖已修改的表单。
            current = db.execute('SELECT * FROM records WHERE id=?', (record_id,)).fetchone()
            if current is None or tuple(current[key] for key in FIELDS) != previous_updated:
                raise ValueError('该条信息已被另一窗口修改，请关闭表单后重新打开。')
            db.execute('''UPDATE records SET specification=?,yard=?,designer=?,owner=?,notes=?,updated_at=?
                          WHERE id=?''', (*values, now(), record_id))
    finally:
        db.close()


def relocate(root, record_id, target, index_directory=None):
    relative = target.resolve().relative_to(root.resolve()).as_posix()
    safe_path(root, relative)
    if not target.is_dir():
        raise ValueError('请选择已存在的三级资料文件夹。')
    category, raw_spec, name = Path(relative).parts
    db = connect(root, index_directory)
    try:
        with db:
            other = db.execute('SELECT * FROM records WHERE relative_path=? AND id<>?',
                               (relative, record_id)).fetchone()
            if other:
                # 新扫描出的原始记录可以吸收，已经补录的记录需人工消除歧义。
                untouched = (other['specification'] == other['raw_spec'] and
                             not any(other[key] for key in ('yard', 'designer', 'owner', 'notes')))
                if not untouched:
                    raise ValueError('目标已有补录信息，请先核对两条记录。此次定位未保存。')
                db.execute('DELETE FROM records WHERE id=?', (other['id'],))
            db.execute('''UPDATE records SET relative_path=?,category=?,raw_spec=?,folder_name=?,
                          missing=0,updated_at=? WHERE id=?''',
                       (relative, category, raw_spec, name, now(), record_id))
    finally:
        db.close()


class App(tk.Tk):
    def __init__(self, root=None, session=None):
        super().__init__()
        if session is None:
            from shared_library import LibrarySession
            session = LibrarySession('maintainer')
            if root is not None:
                session.bind(root)
        self.session = session
        self.is_maintainer = session.role == 'maintainer'
        self.title('它船规格 · ' + ('维护端' if self.is_maintainer else '查询端'))
        self.geometry('1260x740')
        self.minsize(960, 620)
        self.library = session.root
        self.busy = False
        self.events = queue.Queue()
        self.records = []
        style = ttk.Style(self)
        style.theme_use('vista' if 'vista' in style.theme_names() else 'clam')
        style.configure('.', font=('Microsoft YaHei UI', 10))
        style.configure('Treeview', rowheight=32)
        style.configure('Treeview.Heading', font=('Microsoft YaHei UI', 10, 'bold'))
        self.option_add('*Font', ('Microsoft YaHei UI', 10))
        frame = ttk.Frame(self, padding=18)
        frame.pack(fill='both', expand=True)
        header = ttk.Frame(frame)
        header.pack(fill='x')
        ttk.Label(header, text='它船规格 ' + ('维护端' if self.is_maintainer else '查询端'), font=('Microsoft YaHei UI', 19, 'bold')).pack(side='left')
        self.buttons = []
        self.action_buttons = {}
        actions = [('使用说明', self.help), ('选择资料库', self.choose_root)]
        if self.is_maintainer:
            actions += [('备份索引', self.backup), ('管理船型', self.manage_categories),
                        ('扫描新增', self.start_scan), ('发布查询版', self.publish)]
        else:
            actions += [('更新查询索引', self.start_refresh)]
        for label, action in actions:
            button = ttk.Button(header, text=label, command=action)
            button.pack(side='right', padx=4)
            self.buttons.append(button)
            self.action_buttons[label] = button
        self.path_label = ttk.Label(frame, text='', foreground='#536579')
        self.path_label.pack(fill='x', pady=(10, 16))
        search = ttk.Frame(frame)
        search.pack(fill='x')
        ttk.Label(search, text='关键词').pack(side='left')
        self.keyword = tk.StringVar()
        entry = ttk.Entry(search, textvariable=self.keyword)
        entry.pack(side='left', fill='x', expand=True, padx=10)
        self.category = tk.StringVar(value='全部船型')
        self.category_box = ttk.Combobox(search, textvariable=self.category, values=('全部船型',),
                                        state='readonly', width=12)
        self.category_box.pack(side='left', padx=4)
        self.state_filter = tk.StringVar(value='全部记录')
        ttk.Combobox(search, textvariable=self.state_filter,
                     values=('全部记录', '信息待补', '路径失效'), state='readonly', width=12).pack(side='left', padx=4)
        ttk.Button(search, text='清空筛选', command=self.clear).pack(side='left', padx=4)
        filters = ttk.Frame(frame)
        filters.pack(fill='x', pady=12)
        self.filters = {}
        for index, (key, label) in enumerate(zip(FIELDS[:4], LABELS[:4])):
            ttk.Label(filters, text=label).grid(row=0, column=index*2, padx=(0, 6))
            value = tk.StringVar()
            self.filters[key] = value
            ttk.Entry(filters, textvariable=value, width=16).grid(row=0, column=index*2+1, sticky='ew', padx=(0, 16))
            filters.columnconfigure(index*2+1, weight=1)
        table_frame = ttk.Frame(frame)
        table_frame.pack(fill='both', expand=True)
        columns = ('open', 'name', 'category', 'specification', 'yard', 'designer', 'owner', 'state')
        self.tree = ttk.Treeview(table_frame, columns=columns, show='headings', selectmode='browse')
        for column, label, width in zip(columns,
                ('打开位置', '资料文件夹', '船型分类', '船型规格', '船厂', '设计单位', '船东', '状态'),
                (85, 240, 100, 125, 150, 150, 150, 110)):
            self.tree.heading(column, text=label)
            self.tree.column(column, width=width, minwidth=70, stretch=column != 'open')
        vertical = ttk.Scrollbar(table_frame, orient='vertical', command=self.tree.yview)
        horizontal = ttk.Scrollbar(table_frame, orient='horizontal', command=self.tree.xview)
        self.tree.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.tree.grid(row=0, column=0, sticky='nsew')
        vertical.grid(row=0, column=1, sticky='ns')
        horizontal.grid(row=1, column=0, sticky='ew')
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        self.tree.tag_configure('missing', foreground='#a13729')
        self.tree.bind('<ButtonRelease-1>', self.click_link)
        self.tree.bind('<Double-1>', self.double_click)
        self.tree.bind('<<TreeviewSelect>>', self.show_path)
        self.selected_path = ttk.Label(frame, text='选择记录可查看相对路径', foreground='#536579')
        self.selected_path.pack(fill='x', pady=10)
        footer = ttk.Frame(frame)
        footer.pack(fill='x')
        actions = [('打开文件夹', self.open_selected)]
        if self.is_maintainer:
            actions += [('编辑四维信息', self.edit), ('重新定位', self.relocate_selected)]
        for label, action in actions:
            button = ttk.Button(footer, text=label, command=action)
            button.pack(side='left', padx=(0, 8))
            self.buttons.append(button)
            self.action_buttons[label] = button
        self.delete_button = None
        if self.is_maintainer:
            self.delete_button = ttk.Button(footer, text='删除失效记录', command=self.delete_selected, state='disabled')
            self.delete_button.pack(side='left', padx=(0, 8))
            self.buttons.append(self.delete_button)
        self.status = tk.StringVar(value='准备就绪')
        ttk.Label(footer, textvariable=self.status).pack(side='right')
        for variable in (self.keyword, self.category, self.state_filter, *self.filters.values()):
            variable.trace_add('write', lambda *_: self.render())
        self.report_callback_exception = self.callback_error
        self.protocol('WM_DELETE_WINDOW', self.close_app)
        self.after(100, self.poll)
        self.after(150, self.initialize)
        self.apply_button_state()
        entry.focus_set()

    def callback_error(self, kind, error, traceback):
        messagebox.showerror('操作未完成', str(error), parent=self)

    def close_app(self):
        if self.busy:
            messagebox.showinfo('操作进行中', '请等待当前操作完成后再关闭。', parent=self)
            return
        self.session.close()
        for task in self.tk.splitlist(self.tk.call('after', 'info')):
            self.after_cancel(task)
        self.destroy()

    def apply_button_state(self):
        writer_actions = ('备份索引', '管理船型', '扫描新增', '发布查询版', '编辑四维信息', '重新定位')
        for name, button in self.action_buttons.items():
            enabled = not self.busy and (self.library is not None or name in ('选择资料库', '使用说明'))
            if name in writer_actions:
                enabled = enabled and self.session.can_edit
            button.state(['!disabled'] if enabled else ['disabled'])
        if self.delete_button is not None:
            row = self.selected()
            enabled = not self.busy and self.session.can_edit and row is not None and row['missing']
            self.delete_button.state(['!disabled'] if enabled else ['disabled'])

    def initialize(self):
        if self.library is not None:
            if self.is_maintainer:
                self.start_scan()
            else:
                self.reload()
                self.status.set(self.session.message)
        else:
            self.run_job('restore', self.session.restore, '正在读取资料库设置…')

    def run_job(self, name, action, message):
        if self.busy:
            return
        self.busy = True
        self.status.set(message)
        self.apply_button_state()
        def worker():
            try:
                self.events.put((name, True, action()))
            except Exception as error:
                self.events.put((name, False, str(error)))
        threading.Thread(target=worker, daemon=True).start()

    def start_scan(self):
        if self.library is None or not self.session.can_edit:
            return
        self.run_job('scan', self.session.scan, '正在扫描目录并更新本机维护索引…')

    def start_refresh(self):
        if self.library is not None:
            self.run_job('refresh', self.session.refresh, '正在更新本机查询索引…')

    def publish(self):
        if self.session.can_edit:
            self.run_job('publish', self.session.publish, '正在发布查询版…')

    def poll(self):
        try:
            kind, success, result = self.events.get_nowait()
        except queue.Empty:
            self.after(100, self.poll)
            return
        self.busy = False
        self.library = self.session.root
        if not success:
            if kind in ('restore', 'bind'):
                self.records = []
                self.render()
            self.status.set('操作未完成，已保留本机索引')
            messagebox.showerror('操作未完成', result, parent=self)
        elif kind == 'folder':
            self.status.set('已请求资源管理器打开所选目录')
        else:
            self.reload()
            if kind == 'scan':
                added, total, missing, warnings = result
                self.status.set(f'本机索引已更新  新增 {added} 条  有效 {total} 条  失效 {missing} 条；请发布查询版')
                if warnings:
                    messagebox.showwarning('部分目录需检查', '\n'.join(warnings[:20]), parent=self)
            else:
                self.status.set(self.session.message)
            if kind in ('restore', 'bind'):
                if self.library is None:
                    self.after_idle(self.choose_root)
                elif self.is_maintainer:
                    self.after_idle(self.start_scan)
        self.apply_button_state()
        self.after(100, self.poll)

    def reload(self):
        self.records = self.session.records()
        categories = sorted(set(self.session.categories()) | {record['category'] for record in self.records})
        self.category_box.configure(values=('全部船型', *categories))
        if self.category.get() not in self.category_box['values']:
            self.category.set('全部船型')
        location = f'资料库  {self.library}' if self.library else '请先选择资料库'
        if not self.is_maintainer and self.session.manifest:
            location += '    查询版发布于 ' + self.session.manifest.get('published_at', '')
        self.path_label.configure(text=location)
        self.render()

    def render(self):
        selection = self.tree.selection()
        self.tree.delete(*self.tree.get_children())
        filters = {key: value.get().strip() for key, value in self.filters.items()}
        for record in self.records:
            if not matches(record, self.keyword.get(), filters, self.category.get(), self.state_filter.get()):
                continue
            state = '路径失效' if record['missing'] else ('信息待补' if any(not record[k].strip() for k in FIELDS[:4]) else '已填写')
            self.tree.insert('', 'end', iid=record['id'], values=(
                '打开 ↗', record['folder_name'], record['category'],
                *(record[key] or '—' for key in FIELDS[:4]), state),
                tags=('missing',) if record['missing'] else ())
        if selection and self.tree.exists(selection[0]):
            self.tree.selection_set(selection[0])
        self.show_path()
        self.status.set(f'显示 {len(self.tree.get_children())} / {len(self.records)} 条')

    def clear(self):
        self.keyword.set('')
        self.category.set('全部船型')
        self.state_filter.set('全部记录')
        for variable in self.filters.values():
            variable.set('')

    def selected(self):
        selection = self.tree.selection()
        return next((record for record in self.records if selection and record['id'] == selection[0]), None)

    def show_path(self, event=None):
        record = self.selected()
        self.selected_path.configure(text=record['relative_path'] if record else '选择记录可查看相对路径')
        self.apply_button_state()

    def delete_selected(self):
        record = self.selected()
        if self.busy or not self.session.can_edit or not record or not record['missing']:
            return
        if not messagebox.askyesno('删除失效索引记录',
                f'确认删除这条失效索引及登记信息？\n\n{record["relative_path"]}', parent=self):
            return
        try:
            deleted = self.session.delete(record['id'],
                tuple(record[key] for key in ('relative_path', *FIELDS)))
            self.reload()
            self.status.set('已删除失效索引记录' if deleted else '该记录已被删除')
        except (OSError, ValueError, sqlite3.Error) as error:
            messagebox.showerror('删除未完成', str(error), parent=self)

    def click_link(self, event):
        if self.busy:
            return
        row = self.tree.identify_row(event.y)
        if row and self.tree.identify_column(event.x) == '#1':
            self.tree.selection_set(row)
            self.open_selected()

    def double_click(self, event):
        if not self.busy and self.tree.identify_row(event.y) and self.tree.identify_column(event.x) != '#1':
            if self.is_maintainer:
                self.edit()
            else:
                self.open_selected()

    def open_selected(self):
        if self.busy or self.library is None:
            return
        record = self.selected()
        if not record:
            return
        if running_low_integrity():
            messagebox.showwarning('需要修复程序启动',
                '此程序继承了低完整性标记，Windows会限制它调用资源管理器。\n\n'
                '请关闭程序，在资源管理器中双击同目录的“修复程序启动.vbs”，然后重新启动索引程序。', parent=self)
            return
        target = safe_path(self.library, record['relative_path'])
        if not target.is_dir():
            messagebox.showwarning('目录暂不可用', '请检查VDrive连接并更新查询索引；维护人员可扫描或重新定位。', parent=self)
            return
        self.run_job('folder', lambda: open_folder(target), '正在打开所选目录…')

    def edit(self):
        if not self.session.can_edit or self.busy:
            return
        record = self.selected()
        if not record:
            return
        dialog = tk.Toplevel(self)
        dialog.title('编辑四维信息')
        dialog.geometry('650x460')
        dialog.transient(self)
        dialog.grab_set()
        container = ttk.Frame(dialog, padding=20)
        container.pack(fill='both', expand=True)
        ttk.Label(container, text=record['folder_name'], font=('Microsoft YaHei UI', 14, 'bold')).grid(row=0, column=0, columnspan=2, sticky='w', pady=(0, 10))
        variables = []
        for index, (key, label) in enumerate(zip(FIELDS, LABELS), start=1):
            ttk.Label(container, text=label).grid(row=index, column=0, sticky='nw', padx=(0, 15), pady=8)
            variable = tk.StringVar(value=record[key])
            variables.append(variable)
            ttk.Entry(container, textvariable=variable, width=50).grid(row=index, column=1, sticky='ew', pady=8)
        ttk.Label(container, text='信息不明可留空。来源可填写文件名、页码或图号。\n规格初值取自二级目录，填写前请核对原资料。', foreground='#536579').grid(row=6, column=0, columnspan=2, sticky='w', pady=12)
        def save():
            try:
                self.session.update(record['id'], [v.get().strip() for v in variables],
                              tuple(record[key] for key in FIELDS))
                self.reload()
                dialog.destroy()
            except Exception as error:
                messagebox.showerror('保存未完成', str(error), parent=dialog)
        ttk.Button(container, text='保存', command=save).grid(row=7, column=1, sticky='e', pady=10)
        container.columnconfigure(1, weight=1)

    def choose_root(self):
        selected = filedialog.askdirectory(title='选择资料库根目录（船型／规格／项目）', parent=self)
        if not selected:
            return
        self.records = []
        self.clear()
        self.run_job('bind', lambda: self.session.bind(Path(selected)), '正在连接所选资料库…')

    def manage_categories(self):
        if self.busy or not self.session.can_edit:
            return
        dialog = tk.Toplevel(self)
        dialog.title('管理一级船型目录')
        dialog.geometry('600x440')
        dialog.transient(self)
        dialog.grab_set()
        frame = ttk.Frame(dialog, padding=20)
        frame.pack(fill='both', expand=True)
        ttk.Label(frame, text='一级目录就是船型名称，可按需新增或改名。').pack(anchor='w')
        names = tk.Listbox(frame, height=9, exportselection=False)
        names.pack(fill='both', expand=True, pady=12)
        value = tk.StringVar()
        ttk.Label(frame, text='船型名称').pack(anchor='w')
        ttk.Entry(frame, textvariable=value).pack(fill='x', pady=6)
        def refresh():
            names.delete(0, 'end')
            for name in list_categories(self.library):
                names.insert('end', name)
            self.reload()
        def select(event):
            if names.curselection():
                value.set(names.get(names.curselection()[0]))
        names.bind('<<ListboxSelect>>', select)
        def create():
            try:
                self.session.create_category(value.get().strip())
                refresh()
            except (OSError, ValueError) as error:
                messagebox.showerror('新建未完成', str(error), parent=dialog)
        def rename():
            if not names.curselection():
                return
            old_name = names.get(names.curselection()[0])
            new_name = value.get().strip()
            if not messagebox.askyesno('确认船型改名',
                f'将一级目录“{old_name}”改为“{new_name}”，并更新该目录下的索引路径？', parent=dialog):
                return
            try:
                self.session.rename_category(old_name, new_name)
                if self.category.get() == old_name:
                    self.category.set(new_name)
                refresh()
            except (OSError, ValueError, sqlite3.Error) as error:
                messagebox.showerror('改名未完成', str(error), parent=dialog)
        actions = ttk.Frame(frame)
        actions.pack(fill='x', pady=10)
        ttk.Button(actions, text='新建一级目录', command=create).pack(side='left')
        ttk.Button(actions, text='重命名所选目录', command=rename).pack(side='left', padx=10)
        ttk.Button(actions, text='关闭', command=dialog.destroy).pack(side='right')
        refresh()

    def relocate_selected(self):
        if self.busy or not self.session.can_edit:
            return
        record = self.selected()
        if not record:
            return
        if safe_path(self.library, record['relative_path']).is_dir():
            messagebox.showinfo('原路径有效', '重新定位用于已移动或改名的资料夹。请先在资源管理器完成调整。', parent=self)
            return
        target = filedialog.askdirectory(title='选择该记录现在对应的三级目录', initialdir=self.library, parent=self)
        if not target:
            return
        if not messagebox.askyesno('核对资料位置', f'将保留原记录的四维信息，并关联至\n{target}\n\n请确认是同一份资料。', parent=self):
            return
        try:
            self.session.relocate(record['id'], Path(target))
            self.reload()
        except Exception as error:
            messagebox.showerror('重新定位未完成', str(error), parent=self)

    def backup(self):
        if not self.session.can_edit:
            return
        selected = filedialog.asksaveasfilename(title='备份索引（资料原件请另行备份）',
            initialfile=f'它船规格索引备份-{datetime.now():%Y%m%d-%H%M%S}.sqlite',
            defaultextension='.sqlite', filetypes=[('索引备份', '*.sqlite')], parent=self)
        if not selected:
            return
        if Path(selected).resolve() == (self.session.index_directory / DB_NAME).resolve():
            messagebox.showwarning('请选择其他位置', '备份应保存为另外一个文件。', parent=self)
            return
        self.session.backup(Path(selected))
        messagebox.showinfo('备份完成', f'索引已备份至\n{selected}\n资料原件请连同全部船型文件夹另行备份。', parent=self)

    def help(self):
        common = ('选择资料库后会记住位置，程序可以放在本机独立目录。\n'
                  '输入关键词或四维字段筛选，单击“打开 ↗”进入资料夹。\n')
        role_help = ('维护端在本机保存工作索引。扫描、补录后点击“发布查询版”，同事更新后可见。\n'
                     '“管理船型”可新建或改名，失效记录可以确认删除。\n'
                     '同一资料库同一时间由一份维护端占用。' if self.is_maintainer else
                     '查询端使用本机只读缓存。点击“更新查询索引”取得维护者最新发布版本。\n'
                     '网络暂不可用时仍可搜索上次缓存，目录打开需要VDrive连接可用。')
        messagebox.showinfo('使用说明', common + role_help, parent=self)


def main(role='viewer'):
    from shared_library import LibrarySession
    session = None
    try:
        session = LibrarySession(role)
        App(session=session).mainloop()
    except Exception as error:
        root = tk.Tk()
        root.withdraw()
        messagebox.showerror('程序启动未完成', str(error), parent=root)
        root.destroy()
    finally:
        if session is not None:
            session.close()


if __name__ == '__main__':
    main()

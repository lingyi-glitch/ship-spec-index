# 船舶规格索引 Agent 开发指南

## 1. 目标与固定技术路线

版本2.0共享使用版，Windows 10/11 x64。使用Python 3.12、Tkinter/ttk、SQLite及PyInstaller单文件窗口程序。运行仅依赖标准库，使用者无需安装Python或使用命令行。

固定角色入口：`maintainer.py`生成`它船规格索引-维护端.exe`；`viewer.py`生成`它船规格索引-查询端.exe`。界面及原业务逻辑在`ship_index.py`，本机状态、共享发布、查询缓存及维护占用在`shared_library.py`。后续Agent先读现有实现和测试，再针对性修改。

系统采用一名维护人员发布、多用户各自本机查询。VDrive是实时映射盘，禁止各端通过SQLite直接连接网络数据库。网络文件系统的锁定、同步和可靠性限制见[SQLite官方说明](https://sqlite.org/useovernet.html)。共享盘只承担普通文件的发布与复制。

## 2. 业务边界

1. 一级船型动态发现，常用散货船、集装箱船、油轮、其它船，也支持汽车滚装船等新增类别；不能恢复固定四类白名单。
2. 二级规格、三级完整项目资料包，一条记录对应一个三级目录。三级以下全部保留，不重复建项。
3. 扫描不移动、重命名或删除原件。一级改名须用户明确发起，使用可恢复操作日志。
4. 四维为船型规格、船厂、设计单位、船东。规格初值可取二级目录，其余缺失留空。备注保存来源、页码、图号、别名及待核实事项。
5. “已填写”只表示字段非空，不能等同业务审核。关键词检索元数据，不解析原件内容。
6. 原目录或规格含义未经业务确认时保留原名，不擅自改写。
7. 回归测试使用隔离临时目录和虚构名称。公开仓库不分发示例数据或个人索引。

## 3. 文件与配置布局

```text
本机独立程序文件夹/
  它船规格索引-维护端.exe
  它船规格索引-查询端.exe
  修复程序启动.vbs

VDrive资料库/
  散货船/64000DWT级/某项目/原始文件...
  汽车滚装船/7000车位/某项目/原始文件...
  .索引发布/
    资料库标识.json       # format=1，library_id=UUID
    查询索引.zip          # index.sqlite + manifest.json
    维护占用.lock         # 进程持有首字节排他锁

%LOCALAPPDATA%/它船规格索引/
  设置-maintainer.json   # root绝对路径、library_id，仅当前用户
  设置-viewer.json
  维护工作区/<library_id>/它船规格索引.sqlite
  查询缓存/<library_id>/当前版本.json
  查询缓存/<library_id>/<revision>/它船规格索引.sqlite
  查询缓存/<library_id>/<revision>/manifest.json
```

图形选择并按Windows用户记住根目录。禁止从EXE目录、工作目录或`sys._MEIPASS`推断资料位置。个人设置可含本机绝对路径，可分发的项目记录仅保存三级相对路径。

生产使用`LibrarySession(role)`；测试传`state_directory`为工作区内隔离目录。UUID区分不同库，恢复设置时核对标识。不匹配必须重新选择；整库迁移保留标识并重新选位置，独立新库不能复用示例标识。

`.索引发布`因点前缀被扫描忽略。还排除隐藏/系统目录、`_MEI*`、`_internal`、`__pycache__`、符号链接及目录联接。

## 4. 角色、共享盘权限及维护占用

查询端无编辑、扫描、船型管理、重定位、删除和发布入口。所有修改方法先调用`LibrarySession.ensure_editor`，不得只隐藏按钮。查询SQLite使用URI `mode=ro`，不能调用会写Schema的核心`connect`。

角色分离不是账号认证。取得维护端的人可能尝试接管，真正限制发布人必须配置VDrive权限：指定维护账号可修改`.索引发布`，普通账号只读且不能创建、替换或删除其中内容；由管理员检查上级继承及删除子项权限。原件权限独立配置，查询端只读索引不代表打开的文档也强制只读。

维护端用`os.open`及`msvcrt.locking(...LK_NBLCK,1)`持有文件区间锁，另一进程应立即失败。句柄持有到退出或切库，进程崩溃系统释放；不能以锁文件存在判断占用，也不能让使用者删除锁文件强行解锁。每次修改和发布前用持有句柄写入并fsync检查连接，失败停止。真实VDrive跨机锁和断线恢复必须现场验证。

## 5. 本机维护与首次迁移

GUI经`LibrarySession`调用业务函数，`index_directory`必须传本机目录。核心函数默认根目录参数仅为旧版兼容及隔离测试保留，不能在共享GUI调用中遗漏。

首次绑定：取得维护锁，读取/创建库UUID。如有发布包，普通文件复制到本机校验并导入；否则如有旧版根目录SQLite，关闭旧程序后先普通文件复制到本机，校验再导入；都没有则本机创建新库。不能直接打开旧版网络索引做SQLite迁移。

相同资料库的本机工作区按UUID持久保存。切换程序位置不影响配置；换Windows用户或换电脑要首次选择。换维护电脑前先发布并关闭旧端，新电脑从发布版取得工作索引；未发布草稿不会随EXE移动。

## 6. 发布协议与崩溃恢复

发布文件格式1：ZIP内固定条目`index.sqlite`、`manifest.json`。清单包含format、library_id、revision UUID、published_at、categories、sha256。

发布步骤必须保持顺序：

1. 验证维护锁，恢复未完成的一级改名。
2. 普通文件下载当前发布包，对比本机`base_revision`。版本不同停止，保留草稿，禁止静默覆盖。
3. 生成新revision，先持久化本机`pending_revision`。
4. 本机SQLite backup API生成一致性快照，检查quick_check、Schema及相对路径。
5. 本机生成ZIP，普通文件流复制到发布目录唯一临时文件，flush/fsync。
6. 再检查锁，用`os.replace`替换正式ZIP。只对WinError32/33有限重试；不得先删除旧版再写新版。
7. 成功后设置base_revision为新版，dirty=0，pending_revision空。失败保留工作区与上一版正式发布包。

崩溃窗口：若正式替换成功、本机记账失败，下次连接或继续修改前，远端revision等于本机pending_revision时确认成功。远端是其它新版本、本机dirty=1时停止并保留草稿。不能删除本机库来“修复”冲突。

备份也先在本机通过SQLite backup创建快照，再普通文件复制、同目录临时文件替换到用户目的地。即使目的地是VDrive，也不能对网络目标建立SQLite连接。

## 7. 查询缓存与离线

将共享ZIP普通复制到本机临时目录，仅按固定条目名读取，禁止`extractall`。检查format、库UUID、revision UUID、SHA256、SQLite quick_check、user_version与三级路径。通过后安装到revision缓存目录，原子替换当前指针。

多名查询者分别读取本机快照，不写共享目录、不锁共享数据库。启动或点击“更新查询索引”取得版本；实时映射盘不等于GUI逐秒刷新。界面显示查询版发布时间。

断网、损坏或校验失败时继续使用经过校验的旧缓存，明确提示更新未完成。首次尚无发布包时显示未发布，不能生成网络SQLite。离线缓存只可查询索引，打开原件仍要网络及文件权限。

## 8. 数据模型与业务算法

业务Schema为2，以`PRAGMA user_version`管理。更高版本拒绝打开。保存用参数化SQL，连接finally关闭。

| 字段 | 语义 |
|---|---|
| id | 稳定UUID |
| relative_path | 三级相对路径，COLLATE NOCASE唯一 |
| category / raw_spec / folder_name | 原目录属性 |
| specification / yard / designer / owner | 四维人工字段 |
| notes | 来源、别名、待核实事项 |
| missing | 最近一次完整扫描的失效标志 |
| created_at / updated_at | 本地时间ISO字符串 |

`pending_category_rename`记录单个一级改名；`desktop_state`保存base_revision、dirty、pending_revision，查询端忽略。导入发布快照为新维护工作区时必须重置本机版本状态，不沿用发布者的dirty/pending。发布format与业务Schema分别管理。

扫描先恢复改名，然后用BEGIN IMMEDIATE覆盖目录枚举及索引更新。遇权限或读取错误，不得将整批目录误标失效。新项目只初始化规格，不覆盖已有人工信息，重复扫描不重复建项，缺失记录不自动删除。

一级改名先提交恢复记录，再移动目录并事务更新路径；失败回退目录，异常退出由下次扫描核对源/目标恢复。源与目标均存在或均缺失时停止核对。重定位只关联失效旧记录，纯扫描默认目标可吸收，已有人工填写则拒绝覆盖。编辑比较表单原字段，失效删除在事务内重查路径及原字段。

相对路径统一`/`；拒绝绝对路径、`..`、错误层数和非法一级目录名。打开前仍经`safe_path`解析并核对在所选根内，避免链接越界。

## 9. 界面与Explorer调用

关键词空格切词，每词都要匹配，可跨四维、目录名、原规格、备注和路径。分字段、船型、状态筛选共同生效。维护端双击数据行编辑，查询端双击打开，两端均有行内链接和底部打开按钮。

绑定、扫描、恢复设置、更新、发布及打开在后台线程执行，通过queue回Tk主线程。后台不操作控件；忙碌时禁用冲突按钮，完成前不退出；关闭前取消after回调并释放维护句柄。

保留`open_folder`：完整系统Explorer路径、目录独立参数、shell=False，冻结运行时暂清DLL搜索目录，finally恢复；Explorer退出1可能是复用窗口，不可直接判错。依据：[PyInstaller外部程序说明](https://pyinstaller.org/en/stable/common-issues-and-pitfalls.html#launching-external-programs-from-the-frozen-application)。

若工作目录继承Low Mandatory Level，EXE可能以低完整性运行。只对最终EXE用普通桌面会话执行`icacls <EXE> /setintegritylevel M`，不更改资料目录、系统策略或共享权限。低完整性程序不能靠自启动脚本给自己升级。UTF-16LE BOM的VBS只处理同目录两个新版固定EXE名，需用户从资源管理器双击。ZIP不保存该NTFS标签，解压副本后复核。脚本不负责授予VDrive访问权。

## 10. 构建与测试

命令仅供开发者：

```powershell
python -m pip install -r requirements-build.txt
python test_index.py
python test_categories.py
python test_shared.py
.\build.ps1 -Python python
```

使用带Tk的64位Windows Python及PyInstaller6.22.3。构建两个`--onefile --windowed`入口，默认在当前用户系统Temp解包。禁止`--runtime-tmpdir .`，避免只读安装目录和VDrive执行受影响。业务代码不得硬编码D盘业务根目录。

若构建Python本身带Low标签，它不能覆盖已设Medium的上一版EXE；改用普通桌面级Python完成发布，不能通过降低最终EXE标签或修改整树目录解决。

必要回归：

- `test_index.py`：重复扫描、跨字段与分字段搜索、编辑冲突、重定位、越界、备份和失效删除保护。
- `test_categories.py`：任意船型发现、改名保留ID与字段、重名保护、失败回退及中断恢复。
- `test_shared.py`：旧库导入、不同缓存与查询只读、另一进程维护锁、退出可接管、EXE无关的记忆位置、整库迁移、发布失败重试、替换后记账失败恢复、脏草稿冲突、损坏/离线缓存、无发布时空视图、权限拒绝提示。
- 跟踪`sqlite3.connect`验证任何连接都不指向模拟共享目录，包含保存到共享盘的备份。
- 最终EXE：独立目录启动并移动EXE，真实点击行内与底部按钮，确认Explorer打开唯一目标目录，不能用源码测试代替。
- 公司现场：两机查询、一机维护发布、普通账号无法接管、跨机文件锁、文件替换、断线恢复、应用策略与本机目录可写。无公司环境时必须标明待验证。

## 11. 交付与恢复

公开仓库分发源码、测试、构建脚本及通用文档。发布部署包只包含程序、说明与许可文件，不带业务资料、示例索引、个人设置、未发布草稿、构建环境或调试文件。已部署资料库的历史备份由使用单位自行保管，不能让旧程序与新版并行维护同一资料库。

恢复前关闭维护端，备份本机工作区和共享包。较早SQLite备份含历史base_revision/pending，不能直接覆盖工作区后强行发布。应在隔离profile导入，核对UUID和相对路径，由当前有效维护者审核合并后发布。查询端重取成功发布版即可。

本版不支持多维护人员随时同时写入。如后续需要，应另行设计集中服务及账号审计，不能移除维护锁冒充多人协作。模型提取只可作为带出处候选，由人员确认入库。

## 12. 公开仓库目录与发布约定

应用与测试脚本均位于仓库根目录。测试只写`.test-artifacts/`，构建中间文件在`build/`，部署输出在`dist/ship-spec-index/`；三者均已由Git忽略。`build.ps1`应从根目录运行，依赖为`requirements-build.txt`。构建默认使用用户系统Temp解包，不依赖开发者的盘符或用户名。

运行组件已封装在EXE中；重新构建后请保留LICENSE、THIRD_PARTY_NOTICES.md及licenses目录，并同步实际组件许可。发布到GitHub Releases的部署包只使用白名单文件，不把整个工作目录压缩上传。

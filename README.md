# 它船规格索引

Windows 桌面文件夹索引工具，适用于船舶规格资料库。支持四维检索、点击打开资料夹、人工维护与共享发布。

Ship Spec Index is a Windows desktop folder index with a maintainer application and a read-only search application. Built with Python, Tkinter and SQLite. Licensed under MIT.

## 下载与使用

普通使用人员请从 [Releases](https://github.com/lingyi-glitch/ship-spec-index/releases) 下载 Windows 部署包，完整解压后阅读 `README.txt`。程序免安装，无需另装 Python。

- **维护端**：扫描资料目录，补充登记信息，处理失效项，然后发布查询版。
- **查询端**：搜索、筛选和打开资料夹；启动或点击更新时取得最新发布版。

程序可以放在本机独立文件夹。首次选择资料库后，按当前 Windows 用户记住位置，移动 EXE 后继续沿用。资料库可放本机或支持所需文件操作的共享映射盘。

要求 Windows 10/11 x64；当前用户的本地应用数据目录和系统临时目录须可写。

## 资料目录

```text
资料库根目录/
  散货船/
    64000DWT级/
      某项目资料夹/
        原始文件...
  集装箱船/
    3000TEU/
      另一项目资料夹/
  油轮/
  汽车滚装船/
  .索引发布/              # 维护端自动管理
```

一级船型可按需增加或改名，二级为规格，三级为完整项目。项目内部目录与原件保留，一条索引对应一个三级资料夹。

## 功能

- 按船型规格、船厂、设计单位、船东检索，也可跨字段组合关键词。
- 点击结果直接在 Windows 资源管理器中打开目录。
- 增量扫描保留已有人工登记；缺失信息留空，路径失效单独提示。
- 管理一级船型、重新定位已移动项目、确认删除失效索引、备份登记信息。
- 本机维护、普通文件发布、每名查询者独立保存只读查询副本。
- 发布失败保留上一版；断网时可以搜索上次已缓存的索引。

不解析资料内部文档，不自动推断缺失的单位信息，也不提供多名维护人员同时编辑。

## 共享部署

所有获授权人员可以查询，由指定维护人员发布。公司管理员应将资料库内 `.索引发布` 设为维护账号可修改、查询账号只读，并检查继承的修改与删除权限。程序角色入口不能代替共享盘账号权限。

同一资料库同时只允许一份维护端占用。维护后点击“发布查询版”，其他人员点击“更新查询索引”即可取得新版本。实时映射盘不代表界面逐秒自动更新。

原件的编辑权限沿用公司设置。离线缓存只能搜索索引，打开共享原件仍需要网络及文件权限。真实服务器的跨机占用、文件替换和断线恢复需要现场验证。

详见 [部署与操作说明](docs/DEPLOYMENT.md)。

## 从源码运行

开发环境要求 64 位 Windows Python 3.12 或更新的兼容版本，且带 Tk 支持。建议使用 Python 3.12；应用运行不依赖第三方 Python 包。

```powershell
python maintainer.py
python viewer.py
```

启动后通过窗口选择资料库。仓库不含业务资料、示例索引或个人设置，测试会在临时目录生成少量虚构目录。

## 测试与构建

```powershell
python test_index.py
python test_categories.py
python test_shared.py
python -m pip install -r requirements-build.txt
.\build.ps1 -Python python
```

构建输出为 `dist/ship-spec-index/`，包含两个单文件 EXE、启动修复脚本、部署说明及许可文件。`build/`、`dist/` 和测试产物均不提交到 Git。

代码结构和修改约束见 [Agent 开发指南](docs/AGENT_GUIDE.md)，参与方式见 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 许可

项目源码与项目文档采用 [MIT License](LICENSE)。分发 EXE 时需同时保留 [第三方许可说明](THIRD_PARTY_NOTICES.md) 和 `licenses/`；Python、Tcl/Tk、打包运行组件等各自保留原许可。

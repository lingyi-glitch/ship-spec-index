# 第三方组件说明

本项目业务源码与项目文档采用根目录 `LICENSE` 中的 MIT License。该许可不替代打包程序中第三方组件各自的许可。

Windows 单文件程序包含 Python 标准运行组件、Tcl/Tk、SQLite、OpenSSL、libffi 以及 PyInstaller 启动器和运行钩子。所需运行组件已经随 EXE 打包，无需另外安装开发环境。

| 组件 | 许可资料 |
|---|---|
| Python 及随其发布的组件 | `licenses/Python.txt`，包含 Microsoft Distributable Code 与部分第三方组件说明 |
| Tcl | `licenses/Tcl.txt` |
| Tk | `licenses/Tk.txt` |
| SQLite | 公有领域，见 `licenses/SQLite.txt` |
| OpenSSL | `licenses/OpenSSL.txt` 及 `licenses/OpenSSL-NOTICE.txt` |
| libffi | `licenses/libffi.txt` |
| PyInstaller | `licenses/PyInstaller.txt`，包含启动器例外及运行钩子的 Apache 2.0 条款 |

分发编译程序时，请保留本文件、项目 `LICENSE` 和 `licenses/`。重新构建时如替换运行组件版本，应核对并同步对应许可文本。

PyInstaller 是构建工具，不需要安装到使用者电脑。Microsoft 运行组件遵循 Python 随附许可中的分发约束，其许可不因本项目采用 MIT 而改变。

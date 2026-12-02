# 参与开发

请在 Windows x64、Python 3.12 环境中修改与验证。应用运行仅使用标准库；构建依赖见 `requirements-build.txt`。

1. 新建分支，围绕一个具体问题修改。
2. 运行 `python test_index.py`、`python test_categories.py`、`python test_shared.py`。
3. 修改界面、路径跳转或打包逻辑时，额外构建 EXE 并通过实际窗口验证。
4. 提交 Pull Request，说明问题、行为变化和验证结果。

请保留人工登记信息，继续通过 `LibrarySession` 执行维护操作。不能以直接连接网络 SQLite、跳过维护占用或静默覆盖版本冲突的方式简化实现。

报告问题请提交 [Issue](https://github.com/lingyi-glitch/ship-spec-index/issues)，说明 Windows 版本、使用端、操作步骤与错误文字。请使用虚构目录复现，不上传真实索引、共享盘地址、公司资料或登录凭据。

本机测试产物在 `.test-artifacts/`，构建产物在 `build/` 和 `dist/`，均已忽略。贡献的代码与项目文档沿用 MIT License。

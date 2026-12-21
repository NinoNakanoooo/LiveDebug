.PHONY: install install-jlink native native-probe app desktop uninstall-desktop

# pip 安装（核心 / 带 J-Link / 带打包）
install:
	python -m pip install -e .

install-jlink:
	python -m pip install -e ".[jlink]"

# 可选 PyO3 扩展。常规安装不依赖 Rust。
native:
	python -m pip install ./native --config-settings="build-args=--locked"

native-probe:
	python -m pip install ./native --config-settings="build-args=--features=probe-rs --locked"

app: install-jlink
	python -m pip install -e ".[app]"
	pyinstaller packaging/live_debug.spec

# 安装到 Linux 应用菜单（启动器里能看到）
desktop:
	python install_desktop.py

uninstall-desktop:
	rm -f ~/.local/share/applications/live-debug.desktop
	rm -f ~/.local/share/icons/hicolor/256x256/apps/live-debug.png
	rm -f ~/.local/share/icons/hicolor/scalable/apps/live-debug.svg
	@echo "已从应用菜单移除。"

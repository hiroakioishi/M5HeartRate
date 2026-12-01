# PyInstaller ビルド設定。build.ps1 から実行する。
# 1 ファイルの exe（コンソールなし）を dist/M5HeartRate.exe に出力する。

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=[("assets/icon.png", "assets")],  # ウィンドウ・タスクバー用アイコン
    hiddenimports=[],
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "PyQt5", "PyQt6", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="M5HeartRate",
    debug=False,
    strip=False,
    upx=False,
    console=False,
    icon="assets/icon.ico",  # exe ファイル自体のアイコン（tools/make_icon.py で生成）
)

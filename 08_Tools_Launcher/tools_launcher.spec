# -*- mode: python ; coding: utf-8 -*-
a = Analysis(
    ['tools_launcher.py'],
    pathex=[],
    binaries=[],
    datas=[('launcher.ico', '.')],
    hiddenimports=['psutil', 'scada_lock'],
    excludes=['numpy', 'pandas', 'matplotlib', 'PIL', 'cv2', 'scipy'],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name='00 Mazara Tools Launcher',
    debug=False, strip=False, upx=False,
    console=False,
    icon='launcher.ico',
)

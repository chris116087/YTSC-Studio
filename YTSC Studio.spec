# -*- mode: python ; coding: utf-8 -*-
import os
from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs, collect_submodules

datas = [
    ('icon.ico', '.'),
    ('fonts', 'fonts'),
]
binaries = []
hiddenimports = [
    'onnxruntime',
    'faster_whisper',
    'ctranslate2',
    'tokenizers',
    'soundfile',
    'sounddevice',
    'yt_dlp',
    'karaoke_ai_vocal',
    'karaoke_ai_lrc',
    'karaoke_audio',
    'karaoke_db',
    'karaoke_overlays',
    'karaoke_panel',
    'karaoke_poster',
    'onboarding_dialog',
    'bgm_player',
    'checkin_system',
    'wheel_system',
    'stream_newspaper',
    'vibe_seismograph',
    'terrarium_wall',
    'raid_auction',
    'lightstick_sea',
    'time_capsule',
    'postcard_mailbox',
    'fortune_shrine',
    'auto_updater',
    'certifi',
]

# 收集離線 AI 去人聲 (onnxruntime-directml)、離線 AI 對拍 (faster-whisper + ctranslate2) 與音訊原生資產
# 注意：PyAV (av / av.libs, ~76MB) 已由 karaoke_ai_lrc.py 的 ffmpeg+soundfile 輕量解碼層取代，不再重複打包
datas += collect_data_files('faster_whisper')
datas += collect_data_files('_soundfile_data')
datas += collect_data_files('_sounddevice_data')
datas += collect_data_files('certifi')

binaries += collect_dynamic_libs('onnxruntime')
binaries += collect_dynamic_libs('ctranslate2')
binaries += collect_dynamic_libs('tokenizers')

hiddenimports += collect_submodules(
    'onnxruntime',
    filter=lambda name: not name.startswith((
        'onnxruntime.quantization',
        'onnxruntime.tools',
        'onnxruntime.transformers',
        'onnxruntime.training',
        'onnxruntime.backend',
        'onnxruntime.datasets',
        'onnxruntime.experimental',
    )),
)

a = Analysis(
    ['main.py'],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        # 重複或未使用的大型套件
        'av',
        'hf_xet',
        'PIL._avif',
        'PIL.AvifImagePlugin',
        'nvidia',
        'torch',
        'torchaudio',
        'torchvision',
        'tensorflow',
        'matplotlib',
        'scipy',
        'pytest',
        'tkinter',
        'unittest',
        'pydoc',
        'doctest',
        'onnxruntime.quantization',
        'onnxruntime.tools',
        'onnxruntime.transformers',
        'onnxruntime.training',
        'onnxruntime.backend',
        'onnxruntime.datasets',
        'onnxruntime.experimental',
        # 本軟體僅使用 QtCore / QtGui / QtWidgets，排除所有未使用的 PyQt5 子模組
        'PyQt5.QtNetwork',
        'PyQt5.QtQml',
        'PyQt5.QtQuick',
        'PyQt5.QtQuickWidgets',
        'PyQt5.QtQuick3D',
        'PyQt5.QtMultimedia',
        'PyQt5.QtMultimediaWidgets',
        'PyQt5.QtWebEngine',
        'PyQt5.QtWebEngineCore',
        'PyQt5.QtWebEngineWidgets',
        'PyQt5.QtWebChannel',
        'PyQt5.QtWebSockets',
        'PyQt5.QtSql',
        'PyQt5.QtSvg',
        'PyQt5.QtOpenGL',
        'PyQt5.QtPrintSupport',
        'PyQt5.QtDesigner',
        'PyQt5.QtHelp',
        'PyQt5.QtTest',
        'PyQt5.QtXml',
        'PyQt5.QtXmlPatterns',
        'PyQt5.QtBluetooth',
        'PyQt5.QtLocation',
        'PyQt5.QtPositioning',
        'PyQt5.QtNfc',
        'PyQt5.QtSensors',
        'PyQt5.QtSerialPort',
        'PyQt5.QtDBus',
        'PyQt5.QtRemoteObjects',
    ],
    noarchive=False,
    optimize=2,
)

# ==========================================
# 二進位與資產精準瘦身（零功能損失，移除重複 FFmpeg / 未使用 Qt5 OpenGL / QML / AVIF / hf_xet / 多餘語系）
# ==========================================
_DROP_QT_BINARIES = frozenset({
    # 舊版 VC++ DLL（避免與 onnxruntime 衝突）
    'msvcp140.dll', 'msvcp140_1.dll', 'vcruntime140.dll', 'vcruntime140_1.dll',
    # 本軟體純 2D QPainter 繪製，不需 20MB 軟體 OpenGL / ANGLE / D3D 著色器編譯器
    'opengl32sw.dll', 'd3dcompiler_47.dll', 'libglesv2.dll', 'libegl.dll',
    # 未使用的 Qt5 核心模組 DLL
    'qt5network.dll', 'qt5quick.dll', 'qt5qml.dll', 'qt5qmlmodels.dll',
    'qt5qmlworkerscript.dll', 'qt5quickwidgets.dll', 'qt5quickparticles.dll',
    'qt5quickshapes.dll', 'qt5quicktemplates2.dll', 'qt5quickcontrols2.dll',
    'qt5svg.dll', 'qt5websockets.dll', 'qt5multimedia.dll', 'qt5multimediawidgets.dll',
    'qt5sql.dll', 'qt5opengl.dll', 'qt5printsupport.dll', 'qt5designer.dll',
    'qt5dbus.dll', 'qt5help.dll', 'qt5test.dll', 'qt5xml.dll', 'qt5xmlpatterns.dll',
    'qt5pdf.dll', 'qt5bluetooth.dll', 'qt5positioning.dll', 'qt5sensors.dll',
})

_DROP_QT_PLUGIN_DIRS = (
    'pyqt5/qt5/plugins/bearer/',
    'pyqt5/qt5/plugins/qmltooling/',
    'pyqt5/qt5/plugins/scenegraph/',
    'pyqt5/qt5/plugins/sensorgestures/',
    'pyqt5/qt5/plugins/sensors/',
    'pyqt5/qt5/plugins/sqldrivers/',
    'pyqt5/qt5/plugins/mediaservice/',
    'pyqt5/qt5/plugins/audio/',
    'pyqt5/qt5/plugins/playlistformats/',
    'pyqt5/qt5/plugins/printsupport/',
    'pyqt5/qt5/plugins/position/',
    'pyqt5/qt5/plugins/geoservices/',
    'pyqt5/qt5/plugins/webview/',
    'pyqt5/qt5/plugins/iconengines/',
)

_DROP_QT_PLUGIN_FILES = frozenset({
    'qminimal.dll', 'qoffscreen.dll', 'qwebgl.dll', 'qdirect2d.dll',
    'qtiff.dll', 'qtga.dll', 'qwbmp.dll', 'qicns.dll', 'qsvg.dll',
})


def _keep_binary(entry) -> bool:
    dest = entry[0].replace('\\', '/').lower()
    base = os.path.basename(dest)
    # 1. 移除 PyAV / av.libs、hf_xet、PIL._avif
    if dest.startswith(('av/', 'av.libs/', 'hf_xet/')) or '/av.libs/' in dest or '/hf_xet/' in dest:
        return False
    if dest.startswith('pil/_avif') or base.startswith('_avif.'):
        return False
    # 2. 移除 PyQt5 未使用 DLL 與外掛
    if dest.startswith('pyqt5/qt5/bin/') and base in _DROP_QT_BINARIES:
        return False
    if any(dest.startswith(d) for d in _DROP_QT_PLUGIN_DIRS):
        return False
    if dest.startswith('pyqt5/qt5/plugins/') and base in _DROP_QT_PLUGIN_FILES:
        return False
    return True


def _keep_data(entry) -> bool:
    dest = entry[0].replace('\\', '/').lower()
    base = os.path.basename(dest)
    if dest.startswith(('av/', 'av.libs/', 'hf_xet/')):
        return False
    if any(dest.startswith(d) for d in _DROP_QT_PLUGIN_DIRS):
        return False
    # Qt5 翻譯檔僅保留繁體中文與英文，移除其餘 35 國語系
    if dest.startswith('pyqt5/qt5/translations/'):
        return base.endswith(('_zh_tw.qm', '_en.qm'))
    return True


a.binaries = [b for b in a.binaries if _keep_binary(b)]
a.datas = [d for d in a.datas if _keep_data(d)]

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='YTSC Studio',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['icon.ico'],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='YTSC Studio',
)

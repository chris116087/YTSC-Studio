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
    'av',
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
    'auto_updater',
    'certifi',
]

# 收集離線 AI 去人聲 (onnxruntime-directml)、離線 AI 對拍 (faster-whisper + ctranslate2 + PyAV) 與音訊原生 DLL／模型資產
datas += collect_data_files('faster_whisper')
datas += collect_data_files('_soundfile_data')
datas += collect_data_files('_sounddevice_data')
datas += collect_data_files('certifi')

binaries += collect_dynamic_libs('onnxruntime')
binaries += collect_dynamic_libs('ctranslate2')
binaries += collect_dynamic_libs('av')
binaries += collect_dynamic_libs('tokenizers')

hiddenimports += collect_submodules(
    'onnxruntime',
    filter=lambda name: not name.startswith(('onnxruntime.quantization', 'onnxruntime.tools', 'onnxruntime.transformers')),
)
hiddenimports += collect_submodules('av')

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
        'nvidia',
        'torch',
        'torchaudio',
        'torchvision',
        'tensorflow',
        'matplotlib',
        'scipy',
        'pytest',
        'tkinter',
        'onnxruntime.quantization',
        'onnxruntime.tools',
        'onnxruntime.transformers',
    ],
    noarchive=False,
    optimize=0,
)

# 移除 PyQt5 內附較舊版的 MSVCP140/VCRUNTIME140，統一使用新版系統 VC++ 執行階段，徹底杜絕與 onnxruntime 衝突
a.binaries = [
    b for b in a.binaries
    if not (
        b[0].replace('/', '\\').lower().startswith('pyqt5\\qt5\\bin\\')
        and os.path.basename(b[0]).lower() in ('msvcp140.dll', 'msvcp140_1.dll', 'vcruntime140.dll', 'vcruntime140_1.dll')
    )
]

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

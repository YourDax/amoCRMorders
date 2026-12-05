# -*- mode: python ; coding: utf-8 -*-
# Сборка программы папкой: dist/SdelkiAmoCRM/ (SdelkiAmoCRM.exe + _internal).
# Из папки Inno Setup делает один установщик (installer.iss).
#
# Почему не один exe (onefile): такой exe при запуске распаковывает себя во временную
# папку и запускает оттуда — Защитник Windows принимает это за вирус (Wacatac.B!ml).
import re
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.win32.versioninfo import (FixedFileInfo, StringFileInfo, StringStruct,
                                                 StringTable, VarFileInfo, VarStruct, VSVersionInfo)

VERSION = re.search(r'VERSION = "(.+?)"', Path("paths.py").read_text(encoding="utf-8")).group(1)
nums = tuple(int(x) for x in VERSION.split(".")) + (0,) * (4 - len(VERSION.split(".")))

# сведения о программе в свойствах exe — антивирусы доверяют таким файлам больше
version_info = VSVersionInfo(
    ffi=FixedFileInfo(filevers=nums, prodvers=nums),
    kids=[
        StringFileInfo([StringTable("041904B0", [
            StringStruct("CompanyName", "YourDax"),
            StringStruct("FileDescription", "Сделки amoCRM — создание сделок из отчёта"),
            StringStruct("FileVersion", VERSION),
            StringStruct("InternalName", "SdelkiAmoCRM"),
            StringStruct("OriginalFilename", "SdelkiAmoCRM.exe"),
            StringStruct("ProductName", "Сделки amoCRM"),
            StringStruct("ProductVersion", VERSION),
            StringStruct("LegalCopyright", "YourDax"),
        ])]),
        VarFileInfo([VarStruct("Translation", [0x0419, 1200])]),
    ],
)

datas = [("static", "static"), ("config.json", ".")]
# драйвер Playwright (node.exe + js) — без него бот не сможет управлять браузером
datas += collect_data_files("playwright")
chromium = Path("build/chromium-browsers")
for browser in chromium.glob("chromium-*"):
    datas.append((str(browser), f"chromium-browsers/{browser.name}"))

a = Analysis(
    ["app.py"],
    datas=datas,
    excludes=["tkinter", "PIL", "numpy"],
)
splash = Splash(
    "assets/holiday-startup.png",
    binaries=a.binaries,
    datas=a.datas,
    text_pos=(106, 101),
    text_size=-15,
    text_font="{Segoe UI}",  # PyInstaller подставляет имя шрифта в Tcl без экранирования.
    text_color="#e5d7b9",
    text_default="Запускаю программу…",
    center="active",
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, splash, [],
    exclude_binaries=True,
    name="SdelkiAmoCRM",
    icon="assets/holiday.ico",
    console=False,        # без чёрного окна; программа сама закрывается, когда закрыто её окно
    upx=False,
    version=version_info,
)
coll = COLLECT(exe, splash.binaries, a.binaries, a.datas, name="SdelkiAmoCRM", upx=False)

# PyInstaller: python -m PyInstaller engine.spec --noconfirm  ->  dist/engine/engine.exe
# console=True: the ready line is written to stdout; Electron starts the process with windowsHide, so no window shows.
a = Analysis(
    ["tools/start.py"],
    pathex=["."],
    datas=[("img2agent/data", "img2agent/data"), ("img2agent/locales", "img2agent/locales"), ("../agent", "img2agent/data/agent")],
    hiddenimports=["img2agent.cli", "img2agent.mcp_server", "uvicorn.protocols.http.h11_impl", "uvicorn.protocols.websockets.websockets_sansio_impl", "uvicorn.loops.asyncio"],
    excludes=["tkinter", "numpy", "pytest", "httpx", "PIL.ImageQt", "PIL.ImageTk"],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="engine", console=True, upx=False)
COLLECT(exe, a.binaries, a.datas, name="engine", upx=False)

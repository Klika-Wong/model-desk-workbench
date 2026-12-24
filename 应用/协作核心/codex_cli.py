"""Resolve the CLI even when Explorer has no Codex entry in PATH."""
import os
from pathlib import Path
import shutil


def executable():
    binary = shutil.which("codex.cmd") or shutil.which("codex")
    if binary or os.name != "nt":
        return binary
    # Windows returns only registered packages for this user. Do not scan WindowsApps.
    import ctypes as ct
    try:
        api = ct.WinDLL("kernel32")
        family = "OpenAI.Codex_2p2nqsd0c76g0"
        count, size = ct.c_ulong(), ct.c_ulong()
        packages = api.GetPackagesByPackageFamily
        if packages(family, ct.byref(count), None, ct.byref(size), None) != 122:
            return None
        names = (ct.c_wchar_p * count.value)()
        buffer = ct.create_unicode_buffer(size.value)
        if packages(family, ct.byref(count), names, ct.byref(size), buffer):
            return None
        for name in names[:count.value]:
            length = ct.c_ulong()
            if api.GetPackagePathByFullName(name, ct.byref(length), None) != 122:
                continue
            root = ct.create_unicode_buffer(length.value)
            if api.GetPackagePathByFullName(name, ct.byref(length), root) == 0:
                path = Path(root.value) / "app/resources/codex.exe"
                if path.is_file():
                    return str(path)
    except (AttributeError, OSError):
        return None
    return None


def stream_launch(binary, env):
    """Bypass only the audited npm shim. Unknown builds keep their own launcher."""
    if os.name != "nt" or not binary or os.environ.get("WORKBENCH_CODEX_NATIVE", "1") != "1":
        return binary, env
    import hashlib
    import json
    import platform
    shim = Path(binary)
    if (shim.name.lower() != "codex.cmd" or not shim.is_absolute()
            or platform.machine().lower() not in ("amd64", "x86_64")
            or any(x in (env.get("npm_config_user_agent","")+env.get("npm_execpath","")).lower()
                   for x in ("bun", "pnpm", "vite-plus"))):
        return binary, env
    root = shim.parent / "node_modules/@openai/codex"
    package = root / "node_modules/@openai/codex-win32-x64"
    exe = package / "vendor/x86_64-pc-windows-msvc/bin/codex.exe"
    try:
        if (not exe.is_file() or shim.resolve() != shim or exe.resolve() != exe
                or (shim.parent / "node.exe").exists() or shim.stat().st_size > 4096):
            return binary, env
        # A customized launcher may supply extra policy, credentials or options.
        if hashlib.sha256(shim.read_bytes()).hexdigest() != "c54db6755e710c39703f7c37512f9e35ed41042d8080558d2b84b8d2694323c3":
            return binary, env
        script = root / "bin/codex.js"
        if script.stat().st_size > 65536 or hashlib.sha256(script.read_bytes()).hexdigest() != "61b0194f3bb6534439c8d26a3ed57d0805f84b884588b761795323eeb92fcf70":
            return binary, env
        for folder, version in [(root, "0.154.0"), (package, "0.154.0-win32-x64")]:
            info = json.loads((folder / "package.json").read_text(encoding="utf8"))
            if not isinstance(info, dict) or info.get("name") != "@openai/codex" or info.get("version") != version:
                return binary, env
    except (ValueError, OSError, RuntimeError):
        return binary, env
    child = env.copy()
    for name in ("BUN", "VITE_PLUS", "PNPM"):
        child.pop("CODEX_MANAGED_BY_" + name, None)
    child.update(CODEX_MANAGED_BY_NPM="1", CODEX_MANAGED_PACKAGE_ROOT=str(root))
    return str(exe), child

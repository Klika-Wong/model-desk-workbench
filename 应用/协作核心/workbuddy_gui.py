"""Read and select WorkBuddy models using Windows MSAA controls on the actual GUI."""
import argparse
import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import subprocess
import sys
import time
from uuid import UUID

import pythoncom
import pywintypes
import win32api
import win32com.client
import win32gui
import win32process

ROLE_MENU, ROLE_LIST_ITEM, ROLE_BUTTON = 11, 34, 43
ACC_NAME, ACC_ROLE, ACC_STATE, ACC_ACTION = -5003, -5006, -5007, -5018
MODEL_PREFIX = "Select model: "


def window(home):
    found = []
    def match(hwnd, _):
        if not win32gui.IsWindowVisible(hwnd) or win32gui.GetWindowText(hwnd) != "WorkBuddy":
            return
        pid = win32process.GetWindowThreadProcessId(hwnd)[1]
        try:
            handle = win32api.OpenProcess(0x1000, False, pid)
            try:
                buf = ctypes.create_unicode_buffer(32768)
                size = wintypes.DWORD(len(buf))
                if not ctypes.windll.kernel32.QueryFullProcessImageNameW(
                        wintypes.HANDLE(int(handle)), 0, buf, ctypes.byref(size)):
                    return
                image = Path(buf.value).resolve()
                if image.name.lower() in {"workbuddy.exe", "workbuddy-app.exe"} and image.is_relative_to(home):
                    found.append(hwnd)
            finally:
                handle.Close()
        except pywintypes.error:
            return
    win32gui.EnumWindows(match, None)
    if len(found) > 1:
        raise ValueError("请保留一个 WorkBuddy 主窗口再读取型号")
    return found[0] if found else None


def root_node(hwnd):
    guid = (ctypes.c_byte * 16).from_buffer_copy(UUID("618736e0-3c3d-11cf-810c-00aa00389b71").bytes_le)
    ptr = ctypes.c_void_p()
    ctypes.OleDLL("oleacc").AccessibleObjectFromWindow(
        wintypes.HWND(hwnd), wintypes.DWORD(0xfffffffc), ctypes.byref(guid), ctypes.byref(ptr))
    if not ptr.value:
        raise ValueError("WorkBuddy 窗口尚未提供辅助功能控件")
    try:
        return win32com.client.Dispatch(pythoncom.ObjectFromAddress(ptr.value, pythoncom.IID_IDispatch))
    finally:
        vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])(ptr)


def prop(node, field):
    try:
        return node._oleobj_.Invoke(field, 0, pythoncom.DISPATCH_PROPERTYGET, True, 0)
    except pywintypes.com_error:
        return None


def children(node):
    for index in range(1, node.accChildCount + 1):
        child = node.accChild(index)
        if hasattr(child, "_oleobj_"):
            yield child


def descendants(node, depth=0):
    yield node
    if depth < 55:
        for child in children(node):
            yield from descendants(child, depth + 1)


def picker(hwnd):
    button = menu = None
    for node in descendants(root_node(hwnd)):
        role = prop(node, ACC_ROLE)
        if role in (ROLE_BUTTON, ROLE_MENU) and str(prop(node, ACC_NAME)).startswith(MODEL_PREFIX):
            if role == ROLE_BUTTON:
                if button is not None:
                    raise ValueError("当前窗口有多个型号选择器")
                button = node
            else:
                menu = node
    return button, menu


def invoke(node):
    if (prop(node, ACC_STATE) or 0) & 1:
        raise ValueError("当前控件已禁用")
    node._oleobj_.Invoke(ACC_ACTION, 0, pythoncom.DISPATCH_METHOD, False, 0)


def interact(home, action, choice=None):
    hwnd = window(home)
    if not hwnd and action == "open":
        from workbuddy_executor import installation_layout
        exe = installation_layout(home).executable
        if not exe.is_file():
            raise ValueError("配置的 WorkBuddy 安装目录缺少启动程序")
        subprocess.Popen([str(exe), "--force-renderer-accessibility"], cwd=home)
        return {"opening": True}
    if not hwnd:
        raise ValueError("WorkBuddy 主窗口未打开")
    if action == "open":
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, 9)
        win32gui.SetForegroundWindow(hwnd)
        return {"opened": True}
    button, menu = picker(hwnd)
    if button is None:
        raise ValueError("未找到型号按钮，请打开新任务界面；普通启动仅有窗口外壳时，用辅助功能参数重开")
    current = prop(button, ACC_NAME)[len(MODEL_PREFIX):]
    if action == "status":
        return {"current": current}
    if menu is None:
        invoke(button)
        for _ in range(12):
            time.sleep(.1)
            _, menu = picker(hwnd)
            if menu is not None:
                break
    if menu is None:
        raise ValueError("WorkBuddy 没有展开型号菜单")
    options = {}
    for row in descendants(menu):
        if prop(row, ACC_ROLE) != ROLE_LIST_ITEM:
            continue
        label = prop(row, ACC_NAME)
        names = [prop(n, ACC_NAME) for n in descendants(row) if prop(n, ACC_ROLE) == 41]
        if label and names and names[0]:
            if label in options:
                raise ValueError("菜单中有重复的型号条目")
            options[label] = (names[0], row)
    if action == "list":
        selected = next((label for label, (name, _) in options.items() if name == current), None)
        return {"current": current, "options": list(options), "selected": selected}
    if choice not in options:
        raise ValueError("所选条目已变化，请重新读取型号菜单")
    expected, row = options[choice]
    if expected == current:
        return {"current": current, "verified": True, "changed": False}
    invoke(row)
    for _ in range(12):
        time.sleep(.12)
        button, menu = picker(hwnd)
        if button is not None and prop(button, ACC_NAME) == MODEL_PREFIX + expected:
            return {"current": expected, "verified": True}
    raise ValueError("已操作型号选项，未能从按钮回读确认；请查看 WorkBuddy 当前型号")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("open", "status", "list", "select"))
    parser.add_argument("--choice")
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        config = Path(__file__).resolve().parents[2] / ".workbench/workbuddy.json"
        from workbuddy_executor import installation_layout
        configured = json.loads(config.read_bytes()).get("home") if config.is_file() else None
        home = installation_layout(configured).home
        result = interact(home, args.action, args.choice)
        print(json.dumps(result, ensure_ascii=False))
    except (ValueError, KeyError, OSError, AttributeError, pywintypes.error) as error:
        message = str(error) if type(error) is ValueError else "WorkBuddy 窗口或控件暂不可用"
        print(json.dumps({"error": message}, ensure_ascii=False))
        sys.exit(1)

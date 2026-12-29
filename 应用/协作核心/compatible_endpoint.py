"""User-selected loopback Messages service. Credentials stay bound to the saved port."""
import base64
import json
import os
from first_use import settings_dir, write_json, network

def _dpapi():
    if os.name != "nt":
        raise ValueError("本机兼容端点的加密凭据仅支持 Windows。")
    import win32crypt
    return win32crypt

def stored():
    path=settings_dir()/"compatible-endpoint.json"
    try:
        return json.loads(path.read_text(encoding="utf8"))
    except FileNotFoundError:
        return dict(kind="magpie",port=3425)

def state():
    config=stored()
    return dict(kind=config["kind"],port=config["port"],authenticated=bool(config.get("auth")))

def save(kind,port,key=None):
    if os.name != "nt":
        raise ValueError("本机兼容端点设置仅支持 Windows。")
    if kind not in ("magpie","local") or type(port) is not int or not 0<port<65536:
        raise ValueError("请选择本机兼容端点及有效端口")
    if key is not None and (not isinstance(key,str) or len(key)>4096 or (key and not key.isascii()) or "\r" in key or "\n" in key):
        raise ValueError("接口凭据格式无效")
    if kind=="magpie":
        config=dict(kind=kind,port=3425)
    else:
        if port in (18779,3425) or (network()["mode"]=="local" and port==network()["port"]):
            raise ValueError("请输入模型服务端口，网络代理与工作台保留端口不能用作上游")
        old=stored()
        config=dict(kind=kind,port=port)
        if key is None and old.get("kind")==kind and old.get("port")==port and old.get("auth"):
            config["auth"]=old["auth"]
        elif key:
            blob=_dpapi().CryptProtectData(key.encode(),None,None,None,None,1)
            config["auth"]=base64.b64encode(blob).decode("ascii")
    write_json(settings_dir()/"compatible-endpoint.json",config)
    return state()

def local_key(port):
    config=stored()
    if config.get("kind")!="local" or config.get("port")!=port:
        raise ValueError("端点已变更，请重试")
    if config.get("auth"):
        return _dpapi().CryptUnprotectData(base64.b64decode(config["auth"]),None,None,None,1)[1].decode()
    return None

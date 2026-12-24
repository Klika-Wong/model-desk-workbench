"""Offline model adapter. Only immutable runtime files and a verified GGUF enter the container."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sys

BIN = Path(__file__).resolve().parents[2] / ".runtime" / "gguf-b13358"
RUNTIME = {
    "ggml-base.dll": "d0ce1f8844f2ac8b4e648648cac5861d3bc4e3d5e59d2e29e2e99a382aad9ead",
    "ggml-cpu-alderlake.dll": "26c9ae89278148024777233e92c6ad183927b38be2fd043e23ef531612c295dd",
    "ggml-cpu-cannonlake.dll": "85f66ec68b02d701bc82c90c844a725dfdf69c1e37cd0de261e6cb9851d6bc9e",
    "ggml-cpu-cascadelake.dll": "42bb45ff5f74c28d4a172ebcdaa63a3235c7516bf1c49ffb0b23fc0b90f0a2ee",
    "ggml-cpu-cooperlake.dll": "1cf9a532ab2bcbbf79b2895f60052280867b29a28b0cb63d178478745be8a5cf",
    "ggml-cpu-haswell.dll": "52a569382b54f65ee5a66fe8fa532cf0e4c7387496cfeb20077b955678a4838f",
    "ggml-cpu-icelake.dll": "210415b5d5a23bf1774b5873958c8598e4923bf56d20337d99e2aa2d2205c29f",
    "ggml-cpu-ivybridge.dll": "3cfeb91df3e00e0053ccb833d632af2936469d78fd06ecd94fbd2085ab97ad82",
    "ggml-cpu-piledriver.dll": "8fa9fe42916e2709bc398f46a8c766b01325d0e0de037f896cb118f6502ba922",
    "ggml-cpu-sandybridge.dll": "6b44ebc62095c441520be0c7f109cf7c58c8a3c50eebf672e3596e6e083be30a",
    "ggml-cpu-sapphirerapids.dll": "7fc401843c32bc8661a86997367ed9bc330c4ce40057d582a71909f85f5505af",
    "ggml-cpu-skylakex.dll": "dfc20e12d75eb0813fc3989c1de245a25e727c97c934bcffdd480f3d9e15bcfd",
    "ggml-cpu-sse42.dll": "d99a3f6f63677d48c56fea37d936ae434755fc904017ad58e860ef8d3f35713e",
    "ggml-cpu-x64.dll": "bf445eb6e9b66a65fc68ac602748e8567718520907fc943400062c5288154e17",
    "ggml-cpu-zen4.dll": "e9c15c8105a8b8e511692ca62870993e171f1b7f5d4057a24a38f72d903493d5",
    "ggml.dll": "f6d05d9140036d910ed13532c73c183f644c72231d37ddfcfe77ba02852aec71",
    "libomp.dll": "1e4222f195d84e7355109d778e751dfe3c085e42c947f7fe3d7853181329dd40",
    "llama-common.dll": "2b51f806d0b23aa51c8049b2b02522cef8cff126506e23de5ef5f2265378c89f",
    "llama-completion-impl.dll": "c79185a927d6aa5b6f5a679baa24202355a3602bab21996a54c07ebb56fd50a7",
    "llama-completion.exe": "9b3ffd93a604f76dc6b72481f2ca3ed91fab98010ebdfc4a4a38fd05bb9e4d5a",
    "llama.dll": "02c228b1820742bd1f89f2d3ce3672eab282b2db92e69177451f945706414291",
    "mtmd.dll": "3fc2526bbfea228c9f7774273ba5b1e5271cb21006dbaceb466dca1bcfcf87b1"
}
ID = re.compile(r"gguf/([a-zA-Z0-9][a-zA-Z0-9._-]{0,79}):([a-zA-Z0-9][a-zA-Z0-9._-]{0,79})")
MAX_MODEL = 8 * 1024**3


def is_offline(host, model):
    return host == "local" and str(model).lower().startswith("gguf/")


def root():
    return Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models").resolve()


def regular(base, file):
    if file.resolve(strict=True) != file or not file.is_relative_to(base) or not file.is_file() or file.stat().st_nlink != 1:
        raise ValueError("模型资料必须是普通文件")
    return file


def weights(model):
    match = ID.fullmatch(model)
    if not match or any(p.endswith(".") for p in match.groups()):
        raise ValueError("仅支持本机 gguf/模型:标签")
    base = root()
    manifest = regular(base, base / "manifests/registry.ollama.ai/library" / match[1] / match[2])
    if manifest.stat().st_size > 128 * 1024:
        raise ValueError("模型清单过大")
    layers = json.loads(manifest.read_bytes())["layers"]
    layer, = (x for x in layers if x["mediaType"] == "application/vnd.ollama.image.model")
    digest = layer["digest"]
    if not re.fullmatch("sha256:[a-f0-9]{64}", digest):
        raise ValueError("模型校验标识无效")
    src = regular(base, base / "blobs" / digest.replace(":", "-"))
    size = src.stat().st_size
    if size != layer["size"] or not 4 < size <= MAX_MODEL:
        raise ValueError("权重缺失或超过 8 GiB")
    with src.open("rb") as fh:
        if fh.read(4) != b"GGUF":
            raise ValueError("权重格式不是 GGUF")
    return src, digest[7:]


def available(model):
    if os.name != "nt" or getattr(sys, "frozen", False) or not (BIN / "llama-completion.exe").is_file():
        return False
    try:
        weights(model)
        return True
    except (ValueError, OSError, TypeError, KeyError, AttributeError, RecursionError):
        return False


def catalog():
    base = root() / "manifests/registry.ollama.ai/library"
    if os.name != "nt" or not (BIN / "llama-completion.exe").is_file() or not base.is_dir():
        return []
    names = []
    try:
        for p in base.glob("*/*"):
            name = f"gguf/{p.parent.name}:{p.name}"
            if available(name):
                names.append(name)
    except OSError:
        pass
    return sorted(names)


def verified_copy(src, dest, expected):
    sha = hashlib.sha256()
    with src.open("rb") as inp, dest.open("xb") as out:
        while block := inp.read(1024 * 1024):
            sha.update(block)
            out.write(block)
    if sha.hexdigest() != expected:
        raise ValueError("离线组件或权重校验失败")


def prepare(folder, model):
    src, digest = weights(model)
    if shutil.disk_usage(folder).free < src.stat().st_size + 1024**3:
        raise ValueError("临时目录空间不足")
    for name, checksum in RUNTIME.items():
        verified_copy(regular(BIN, BIN / name), folder / name, checksum)
    verified_copy(src, folder / "model.gguf", digest)
    # No shell, no user-provided flags, no credential or service configuration.
    return [str(folder / "llama-completion.exe"), "-m", "model.gguf", "-f", "input.txt",
            "--offline", "--no-escape", "--no-display-prompt", "--no-warmup", "--no-perf",
            "--simple-io", "--single-turn", "--conversation",
            "-t", "3", "-c", "4096", "-b", "128", "-n", "512", "--temp", "0"]

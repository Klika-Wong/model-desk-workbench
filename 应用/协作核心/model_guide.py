"""List the model handbook or read one short topic."""
import argparse
from pathlib import Path
import re


SCRIPT = Path(__file__).resolve()
BOOK = SCRIPT.with_name("模型手册.md")
LIMIT = 600


def topics():
    parts = re.split(r"^## (.+)$", BOOK.read_text(encoding="utf-8-sig"), flags=re.M)
    result = {}
    for name, body in zip(parts[1::2], parts[2::2]):
        body = body.strip()
        if not re.fullmatch(r"\w{1,16}", name) or name in result or name == "目录":
            raise ValueError(f"章节名称重复或格式错误：{name}")
        if not 0 < len(body) <= LIMIT:
            raise ValueError(f"{name} 正文应为 1 至 {LIMIT} 字符")
        result[name] = body
    if not result:
        raise ValueError("手册缺少章节")
    return result


def entry(book, name):
    return "脚本用 Python 运行；V6 路径相对于已认证的 /api/v6/。\n" + book[name]


def main():
    parser = argparse.ArgumentParser(description="不带参数列目录，传章节名只读该节。")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("topic", nargs="?")
    group.add_argument("--check", action="store_true", help="校验章节名和篇幅")
    args = parser.parse_args()
    try:
        book = topics()
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if args.check:
        print(f"{len(book)} 节通过，最长正文 {max(map(len, book.values()))} 字符")
    elif args.topic in (None, "目录"):
        print("、".join(book))
    elif args.topic in book:
        print(entry(book, args.topic))
    else:
        parser.error("可选章节：" + "、".join(book))


if __name__ == "__main__":
    main()

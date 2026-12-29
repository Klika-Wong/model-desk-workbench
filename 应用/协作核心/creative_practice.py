"""Interactive offline exercise. No project, path or recipient arguments."""
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from creative_marks import OwnerMarks
from creative_sample_files import populate
from knowledge_library import KnowledgeLibrary
from v6_store import V6Store
from workspace_catalog import files


def practice(root):
    populate(root)
    store = V6Store(root, hosts_override={})
    library = KnowledgeLibrary(root)
    marks = OwnerMarks(root, store, library)
    query, offset = "", 0
    print("虚构项目 · 仅临时保存标记，退出后不保留。只核对手选图片。")
    while True:
        result = files(root, store, library, dict(source="project", q=query, offset=offset))
        rows = result["rows"]
        for i, row in enumerate(rows, 1):
            print(f"{i:2}. {row['name']}")
        print(f"第 {offset//50+1} 页 · 共 {result['total']} 项")
        cmd = input("n 下一页 / p 上一页 / ?关键词 搜索 / ? 重置 / q 退出 / 输入本页编号核对 > ").strip()
        if cmd == "q":
            return
        if cmd.startswith("?"):
            query, offset = cmd[1:], 0
        elif cmd == "n" and offset + 50 < result["total"]:
            offset += 50
        elif cmd == "p":
            offset = max(0, offset - 50)
        elif cmd.isdecimal() and 1 <= int(cmd) <= len(rows):
            row = rows[int(cmd)-1]
            role = input("用途（服装 / 场景）> ").strip()
            try:
                review = marks.review(row["source"], row["relative"], role)
                print(row["name"], review.state, "标记修订", review.revision, "摘要", review.image.sha256[:12])
                state = input("已采用 / 备选 / 废弃 / 未标记，回车取消 > ").strip()
                if not state:
                    continue
                replace = state == "已采用" and review.replaces
                if replace and input("替换此用途的原定稿并将原定稿转为备选？键入「替换」确认 > ") != "替换":
                    continue
                print("已保存，标记修订", marks.save(review, state, replace=replace))
            except ValueError as error:
                print(error)


if __name__ == "__main__":
    if sys.platform != "darwin" or len(sys.argv) != 1:
        raise SystemExit("仅提供 macOS 虚构练习，不接受项目路径参数")
    with TemporaryDirectory(prefix="creative-") as directory:
        try:
            practice(Path(directory).resolve())
        except (EOFError, KeyboardInterrupt):
            print("已退出")

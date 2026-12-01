"""比较项目原件与 docs 副本，并报告两份文档的 Git 状态。"""
import argparse
import subprocess
import sys
from pathlib import Path


REPO = Path(__file__).resolve().parent
DOCUMENTS = (Path("开发进度.html"), Path("软件框架设计") / "导航车系统架构与功能树.html")


def git(*args):
    result = subprocess.run(["git", "-C", str(REPO), *args], capture_output=True)
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace").strip())
    return result.stdout


def content(data):
    # Git 在 Windows 检出时可能转换换行；BOM 也不影响页面内容。
    return data.decode("utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")


def check(relative, source_root):
    doc = "docs/" + relative.name
    status = git("status", "--porcelain=v1", "-z", "--", doc)[:2]
    if status == b"??":
        state = "未跟踪"
    else:
        changes = []
        if status[:1].strip():
            changes.append("有已暂存修改")
        if status[1:2].strip():
            changes.append("有未暂存修改")
        state = "、".join(changes) or "工作区干净"

    original = content((source_root / relative).read_bytes())
    working = content((REPO / doc).read_bytes())
    if original == working:
        comparison = "内容一致"
    elif git("ls-tree", "-z", "HEAD", "--", doc):
        committed = content(git("show", "HEAD:" + doc))
        if working == committed:
            comparison = "仅项目原件与 HEAD 不同"
        elif original == committed:
            comparison = "仅 docs 副本与 HEAD 不同"
        else:
            comparison = "两份内容不同，且都与 HEAD 不同，请分别核对"
    else:
        comparison = "两份内容不同，HEAD 中还没有这份文档"
    print(f"{relative.name}：{comparison}；Git：{state}")
    return int(original != working or bool(status))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=REPO.parent,
                        help="存放开发进度.html 和软件框架设计目录的项目路径（默认仓库上一级）")
    args = parser.parse_args()
    code = 0
    for relative in DOCUMENTS:
        try:
            code = max(code, check(relative, args.source_root))
        except (OSError, UnicodeError, RuntimeError) as exc:
            print(f"{relative.name}：检查失败：{exc}", file=sys.stderr)
            code = 2
    return code


if __name__ == "__main__":
    sys.exit(main())
